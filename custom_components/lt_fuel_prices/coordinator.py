"""Data update coordinator for the ENA fuel prices integration."""

from __future__ import annotations

import logging
from datetime import UTC, timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util

from .api import (
    EnaApiConnectionError,
    EnaApiError,
    EnaApiRateLimitError,
    async_get_prices,
)
from .const import (
    CONF_CITY_PREFIX,
    CONF_MUNICIPALITY,
    DOMAIN,
    UPDATE_INTERVAL,
)
from .snapshot import PriceCache, Snapshot, build_snapshot

_LOGGER = logging.getLogger(__name__)

STORAGE_VERSION = 1
STORAGE_KEY = f"{DOMAIN}.{{entry_id}}_prices"


def storage_key(entry_id: str) -> str:
    """Return the storage key of the price cache for an entry."""
    return STORAGE_KEY.format(entry_id=entry_id)


class EnaFuelPricesCoordinator(DataUpdateCoordinator[Snapshot]):
    """Fetch and transform fuel prices for a single municipality."""

    config_entry: ConfigEntry

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} {entry.title}",
            update_interval=UPDATE_INTERVAL,
        )
        self._session = async_get_clientsession(hass)
        self._store: Store[dict[str, object]] = Store(
            hass, STORAGE_VERSION, storage_key(entry.entry_id)
        )
        self._cache = PriceCache()
        self._cache_loaded = False
        # False while the data comes from the cache or from a failed refresh.
        self.last_snapshot_fresh = False
        # Snapshot used by the config-entry update listener. Only a change of
        # the municipality or of the options requires a reload.
        self.config_snapshot = self._current_config_snapshot()

    def _current_config_snapshot(self) -> tuple[dict[str, object], str | None]:
        """Return the configuration values that require a reload."""
        return (
            dict(self.config_entry.options),
            self.config_entry.data.get(CONF_MUNICIPALITY),
        )

    async def _async_update_data(self) -> Snapshot:
        """Fetch the latest prices from the LEA API."""
        entry = self.config_entry
        municipality: str = entry.data[CONF_MUNICIPALITY]
        city_prefix: str = entry.options.get(CONF_CITY_PREFIX, "")

        if not self._cache_loaded:
            await self._async_load_cache()

        try:
            response = await async_get_prices(self._session, municipality)
        except EnaApiRateLimitError as err:
            return self._fallback_snapshot(
                err, municipality, city_prefix, err.retry_after
            )
        except EnaApiConnectionError as err:
            return self._fallback_snapshot(err, municipality, city_prefix)
        except EnaApiError as err:
            return self._fallback_snapshot(err, municipality, city_prefix)

        self.update_interval = UPDATE_INTERVAL

        snapshot = build_snapshot(
            response.rows,
            municipality=municipality,
            city_prefix=city_prefix,
            updated_at=response.updated_at,
        )
        effective = self._cache.apply(snapshot, dt_util.now(UTC))
        await self._async_save_cache()
        self.last_snapshot_fresh = True
        return effective

    def _fallback_snapshot(
        self,
        err: Exception,
        municipality: str,
        city_prefix: str,
        retry_after: int | None = None,
    ) -> Snapshot:
        """Keep the dashboard populated when a refresh fails.

        A temporary API error (rate limit, timeout, 5xx) must not blank every
        dashboard or trigger a setup retry loop. The last good snapshot is
        served, or the persisted price cache after a restart; the stale sensor
        still reports when the data gets too old.
        """
        if retry_after:
            self.update_interval = max(
                UPDATE_INTERVAL, timedelta(seconds=retry_after)
            )

        self.last_snapshot_fresh = False
        snapshot = self.data
        if snapshot is None:
            snapshot = self._cache.snapshot(
                municipality=municipality,
                city_prefix=city_prefix,
                now=dt_util.now(UTC),
            )
        if snapshot is None:
            snapshot = Snapshot(
                municipality=municipality,
                updated_at=None,
                stations=(),
            )
            _LOGGER.warning(
                "Could not fetch LEA data (%s); no cached prices available yet",
                err,
            )
        elif isinstance(err, EnaApiRateLimitError):
            _LOGGER.warning(
                "LEA API rate limit reached; keeping the last known prices "
                "(next attempt in %s)",
                self.update_interval,
            )
        else:
            _LOGGER.warning(
                "Could not refresh LEA data (%s); keeping the last known prices",
                err,
            )
        return snapshot

    async def _async_load_cache(self) -> None:
        """Restore the last known prices from storage."""
        try:
            data = await self._store.async_load()
        except (OSError, ValueError) as err:
            _LOGGER.debug("Could not load the price cache: %s", err)
            data = None
        if data:
            self._cache = PriceCache.from_dict(data)
        self._cache_loaded = True

    async def _async_save_cache(self) -> None:
        """Persist the last known prices."""
        try:
            await self._store.async_save(self._cache.as_dict())
        except (OSError, ValueError) as err:  # pragma: no cover - disk issues
            _LOGGER.warning("Could not save the price cache: %s", err)
