"""Tests for coordinator error handling and diagnostics."""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import patch

from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.lt_fuel_prices.api import (
    EnaApiConnectionError,
    EnaApiRateLimitError,
    PricesResponse,
)
from custom_components.lt_fuel_prices.const import (
    CONF_TOKEN,
    DOMAIN,
    STATIONS_MODE_ALL,
    UPDATE_INTERVAL,
)
from custom_components.lt_fuel_prices.diagnostics import (
    REDACTED,
    async_get_config_entry_diagnostics,
)
from tests.helpers import (
    MUNICIPALITY,
    ROWS,
    UPDATED_AT,
    entry_data,
    entry_options,
    prices_payload,
    prices_url,
)


async def _setup_entry(hass, aioclient_mock) -> MockConfigEntry:
    aioclient_mock.get(prices_url(), json=prices_payload())
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Marijampolė",
        unique_id=MUNICIPALITY.lower(),
        data=entry_data(),
        options=entry_options(),
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def test_first_refresh_rate_limit_loads_without_data(
    hass, aioclient_mock
) -> None:
    """A 429 on the very first fetch must not start a setup retry loop."""
    aioclient_mock.get(prices_url(), status=429)

    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Marijampolė",
        unique_id=MUNICIPALITY.lower(),
        data=entry_data(),
        options=entry_options(),
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED
    assert hass.states.get("sensor.marijampole_degalines").state == "0"
    assert hass.states.get("binary_sensor.marijampole_duomenys_pasene").state == "on"


async def test_first_refresh_falls_back_to_cached_prices(
    hass, aioclient_mock, freezer
) -> None:
    """After a restart with the API down, cached prices keep the sensors alive."""
    freezer.move_to("2026-12-09T12:00:00+00:00")
    entry = await _setup_entry(hass, aioclient_mock)

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()

    with patch(
        "custom_components.lt_fuel_prices.coordinator.async_get_prices",
        side_effect=EnaApiRateLimitError("rate limited", retry_after=3600),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED
    assert hass.states.get("sensor.marijampole_vidutine_95").state == "1.794"
    assert hass.states.get("sensor.marijampole_degalines").state == "3"
    assert hass.states.get("binary_sensor.marijampole_duomenys_pasene").state == "off"


async def test_cached_fallback_keeps_station_entities(
    hass, aioclient_mock, freezer
) -> None:
    """A cached snapshot must not delete station entities without a price."""
    freezer.move_to("2026-12-09T12:00:00+00:00")
    aioclient_mock.get(prices_url(), json=prices_payload())
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Marijampolė",
        unique_id=MUNICIPALITY.lower(),
        data=entry_data(),
        options=entry_options(mode=STATIONS_MODE_ALL),
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    registry = er.async_get(hass)
    prefix = f"{entry.entry_id}_station_"

    def station_ids() -> list[str]:
        return sorted(
            item.entity_id
            for item in er.async_entries_for_config_entry(registry, entry.entry_id)
            if item.unique_id.startswith(prefix)
        )

    before = station_ids()
    assert len(before) == 4

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()

    with patch(
        "custom_components.lt_fuel_prices.coordinator.async_get_prices",
        side_effect=EnaApiRateLimitError("rate limited"),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    assert station_ids() == before


async def test_transient_error_keeps_last_prices(
    hass, aioclient_mock, freezer
) -> None:
    """A temporary API error must not blank the dashboard."""
    freezer.move_to("2026-12-09T12:00:00+00:00")
    entry = await _setup_entry(hass, aioclient_mock)
    coordinator = entry.runtime_data
    previous = coordinator.data

    with patch(
        "custom_components.lt_fuel_prices.coordinator.async_get_prices",
        side_effect=EnaApiConnectionError("connection reset"),
    ):
        await coordinator.async_refresh()
        await hass.async_block_till_done()

    assert coordinator.last_update_success is True
    assert coordinator.data is previous
    assert hass.states.get("sensor.marijampole_vidutine_95").state == "1.794"
    assert hass.states.get("binary_sensor.marijampole_duomenys_pasene").state == "off"


async def test_rate_limit_keeps_last_prices_and_backs_off(hass, aioclient_mock) -> None:
    """A 429 keeps the last prices and honors Retry-After."""
    entry = await _setup_entry(hass, aioclient_mock)
    coordinator = entry.runtime_data

    with patch(
        "custom_components.lt_fuel_prices.coordinator.async_get_prices",
        side_effect=EnaApiRateLimitError("rate limited", retry_after=3600),
    ):
        await coordinator.async_refresh()
        await hass.async_block_till_done()

    assert coordinator.last_update_success is True
    assert coordinator.update_interval == timedelta(seconds=3600)
    assert hass.states.get("sensor.marijampole_vidutine_95").state == "1.794"

    async def fake_prices(session, municipality):
        return PricesResponse(rows=list(ROWS), updated_at=UPDATED_AT)

    with patch(
        "custom_components.lt_fuel_prices.coordinator.async_get_prices",
        side_effect=fake_prices,
    ):
        await coordinator.async_refresh()
        await hass.async_block_till_done()

    assert coordinator.update_interval == UPDATE_INTERVAL


async def test_diagnostics_redacts_legacy_token(hass, aioclient_mock) -> None:
    """Diagnostics redact a token left over from the old authenticated API."""
    aioclient_mock.get(prices_url(), json=prices_payload())
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Marijampolė",
        unique_id=MUNICIPALITY.lower(),
        data=entry_data(**{CONF_TOKEN: "1|LEGACY"}),
        options=entry_options(),
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    assert diagnostics["entry"]["data"][CONF_TOKEN] == REDACTED
    assert diagnostics["coordinator"]["station_count"] == 4
    assert len(diagnostics["coordinator"]["stations"]) == 4
