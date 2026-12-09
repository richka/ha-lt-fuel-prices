"""Tests for the config entry update listener.

The listener exists to reload the entry when the *configuration* changes. It is
registered with ``entry.add_update_listener``, and Home Assistant calls update
listeners after any ``async_update_entry``.

The listener must ignore data-only updates and reload only when the
municipality or the options change. Config flows that update the entry
themselves keep the listener quiet and schedule exactly one reload.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

from homeassistant.config_entries import (
    SOURCE_RECONFIGURE,
    ConfigEntries,
    ConfigEntryState,
)
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.lt_fuel_prices.api import PricesResponse
from custom_components.lt_fuel_prices.const import (
    CONF_CITY_PREFIX,
    CONF_MUNICIPALITY,
    CONF_STATIONS,
    CONF_STATIONS_MODE,
    DOMAIN,
    STATIONS_MODE_NONE,
)
from tests.helpers import (
    MUNICIPALITY,
    ROWS,
    UPDATED_AT,
    entry_data,
    entry_options,
)

NEW_MUNICIPALITY = "Vilniaus m. sav."


def response() -> PricesResponse:
    """Return a valid prices response."""
    return PricesResponse(rows=list(ROWS), updated_at=UPDATED_AT)


async def setup_entry(hass) -> MockConfigEntry:
    """Set up a loaded entry with a patched API."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title=MUNICIPALITY,
        unique_id=MUNICIPALITY.lower(),
        data=entry_data(),
        options=entry_options(),
    )
    entry.add_to_hass(hass)

    async def fake_get_prices(session, municipality):
        return response()

    with patch(
        "custom_components.lt_fuel_prices.coordinator.async_get_prices",
        side_effect=fake_get_prices,
    ):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED
    return entry


async def test_options_change_reloads_once(hass) -> None:
    """The listener must keep working for the case it was written for."""
    entry = await setup_entry(hass)

    reload_mock = AsyncMock(return_value=True)
    with patch.object(ConfigEntries, "async_reload", reload_mock):
        hass.config_entries.async_update_entry(
            entry,
            options={**entry.options, CONF_CITY_PREFIX: "Vilnius"},
        )
        await hass.async_block_till_done()

    assert reload_mock.await_count == 1


async def test_reconfigure_municipality_reloads_once(hass) -> None:
    """Changing the municipality resets the filters and reloads exactly once."""
    entry = await setup_entry(hass)

    async def fake_municipalities(session):
        return [MUNICIPALITY, NEW_MUNICIPALITY]

    async def fake_prices(session, municipality):
        return response()

    reload_mock = AsyncMock(return_value=True)
    with (
        patch(
            "custom_components.lt_fuel_prices.config_flow.async_get_municipalities",
            side_effect=fake_municipalities,
        ),
        patch(
            "custom_components.lt_fuel_prices.config_flow.async_get_prices",
            side_effect=fake_prices,
        ),
        patch.object(ConfigEntries, "async_reload", reload_mock),
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": SOURCE_RECONFIGURE, "entry_id": entry.entry_id},
        )
        assert result["type"] is FlowResultType.FORM
        assert result["step_id"] == "reconfigure"

        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_MUNICIPALITY: NEW_MUNICIPALITY}
        )
        await hass.async_block_till_done()

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert entry.data[CONF_MUNICIPALITY] == NEW_MUNICIPALITY
    assert entry.unique_id == NEW_MUNICIPALITY.lower()
    assert entry.title == NEW_MUNICIPALITY
    assert entry.options == {
        CONF_CITY_PREFIX: "",
        CONF_STATIONS_MODE: STATIONS_MODE_NONE,
        CONF_STATIONS: [],
    }
    assert entry.state is ConfigEntryState.LOADED
    assert reload_mock.await_count == 1, "reconfigure must reload exactly once"
