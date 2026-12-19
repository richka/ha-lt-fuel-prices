"""Tests for coordinator error handling and diagnostics."""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import patch

from homeassistant.config_entries import ConfigEntryState
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.lt_fuel_prices.api import (
    EnaApiConnectionError,
    EnaApiRateLimitError,
    PricesResponse,
)
from custom_components.lt_fuel_prices.const import (
    CONF_TOKEN,
    DOMAIN,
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


async def test_server_error_retries(hass, aioclient_mock) -> None:
    """A server error during the first fetch schedules a retry."""
    aioclient_mock.get(prices_url(), status=500)

    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Marijampolė",
        unique_id=MUNICIPALITY.lower(),
        data=entry_data(),
        options=entry_options(),
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.SETUP_RETRY


async def test_rate_limit_during_setup_retries(hass, aioclient_mock) -> None:
    """A 429 during the first fetch schedules a retry instead of failing."""
    aioclient_mock.get(prices_url(), status=429)

    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Marijampolė",
        unique_id=MUNICIPALITY.lower(),
        data=entry_data(),
        options=entry_options(),
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.SETUP_RETRY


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
