"""Tests for the config and options flows."""

from __future__ import annotations

from typing import Any
from unittest.mock import patch

from homeassistant.config_entries import SOURCE_RECONFIGURE, SOURCE_USER
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.lt_fuel_prices.api import PricesResponse
from custom_components.lt_fuel_prices.const import (
    CONF_CITY_PREFIX,
    CONF_CONFIRM,
    CONF_MUNICIPALITY,
    CONF_STATIONS,
    CONF_STATIONS_MODE,
    DOMAIN,
    STATIONS_MODE_ALL,
    STATIONS_MODE_NONE,
    STATIONS_MODE_SELECTED,
)
from tests.helpers import (
    MUNICIPALITY,
    ROWS,
    entry_data,
    entry_options,
    prices_payload,
    prices_url,
    row,
)


async def _start_user_flow(hass):
    return await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )


async def test_user_flow_creates_entry(hass, aioclient_mock):
    """The public data source needs no token; the entry gets a city filter."""
    aioclient_mock.get(prices_url(), json=prices_payload())

    result = await _start_user_flow(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "municipality"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_MUNICIPALITY: MUNICIPALITY}
    )
    assert result["step_id"] == "city"
    placeholders = result["description_placeholders"]
    assert placeholders["stations"] == "5"
    assert placeholders["prefix"] == "Marijampolė"
    assert placeholders["matching"] == "4"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_CITY_PREFIX: "Marijampolė"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Marijampolė"
    assert result["data"] == {CONF_MUNICIPALITY: MUNICIPALITY}
    assert result["options"] == {
        CONF_CITY_PREFIX: "Marijampolė",
        CONF_STATIONS_MODE: STATIONS_MODE_NONE,
        CONF_STATIONS: [],
    }


async def test_user_flow_connection_error(hass, aioclient_mock):
    """A failed municipality list keeps the flow open with an error."""
    aioclient_mock.get(prices_url(), status=500)

    result = await _start_user_flow(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    assert result["errors"] == {"base": "cannot_connect"}


async def test_user_flow_rate_limited(hass, aioclient_mock):
    """A 429 during municipality discovery shows a clear error."""
    aioclient_mock.get(prices_url(), status=429)

    result = await _start_user_flow(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    assert result["errors"] == {"base": "rate_limited"}


async def test_municipality_already_configured(hass, aioclient_mock):
    """The same municipality cannot be added twice."""
    MockConfigEntry(
        domain=DOMAIN,
        title="Marijampolė",
        unique_id=MUNICIPALITY.lower(),
        data=entry_data(),
        options=entry_options(),
    ).add_to_hass(hass)

    aioclient_mock.get(prices_url(), json=prices_payload())

    result = await _start_user_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_MUNICIPALITY: MUNICIPALITY}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_city_filter_without_matches(hass, aioclient_mock):
    """A filter that matches nothing is rejected."""
    aioclient_mock.get(prices_url(), json=prices_payload())

    result = await _start_user_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_MUNICIPALITY: MUNICIPALITY}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_CITY_PREFIX: "Niekur"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "no_stations"}


async def _setup_entry(hass, aioclient_mock, options: dict[str, Any]):
    aioclient_mock.get(prices_url(), json=prices_payload())
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Marijampolė",
        unique_id=MUNICIPALITY.lower(),
        data=entry_data(),
        options=options,
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def test_options_all_stations_below_threshold(hass, aioclient_mock):
    """Selecting all stations saves without a confirmation step."""
    entry = await _setup_entry(hass, aioclient_mock, entry_options())

    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["step_id"] == "init"

    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {CONF_CITY_PREFIX: "Marijampolė", CONF_STATIONS_MODE: STATIONS_MODE_ALL},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_STATIONS_MODE] == STATIONS_MODE_ALL

    await hass.async_block_till_done()
    assert hass.states.get("sensor.marijampole_degalines") is not None


async def test_options_all_stations_requires_confirmation(hass, aioclient_mock):
    """More than 40 stations require an explicit confirmation."""
    rows = [
        row(
            "Tinklas",
            f"Marijampolė, Gatvė {index} g. 1, 68100",
            "benzinas_95",
            "1.799",
        )
        for index in range(45)
    ]
    aioclient_mock.get(prices_url(), json=prices_payload(rows=rows))
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Marijampolė",
        unique_id=MUNICIPALITY.lower(),
        data=entry_data(),
        options=entry_options(prefix="Marijampolė"),
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.marijampole_degalines").state == "45"

    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {CONF_CITY_PREFIX: "Marijampolė", CONF_STATIONS_MODE: STATIONS_MODE_ALL},
    )
    assert result["step_id"] == "confirm_all"
    assert result["description_placeholders"]["count"] == "45"

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_CONFIRM: False}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "confirm_required"}

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_CONFIRM: True}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_STATIONS_MODE] == STATIONS_MODE_ALL


async def test_options_selected_stations(hass, aioclient_mock):
    """Only the selected stations get their own sensors."""
    entry = await _setup_entry(hass, aioclient_mock, entry_options())

    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            CONF_CITY_PREFIX: "Marijampolė",
            CONF_STATIONS_MODE: STATIONS_MODE_SELECTED,
        },
    )
    assert result["step_id"] == "stations"
    assert result["description_placeholders"]["count"] == "4"

    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {CONF_STATIONS: ["Neste - Marijampolė, Vilkaviškio g. 61D, 68153"]},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_STATIONS] == [
        "Neste - Marijampolė, Vilkaviškio g. 61D, 68153"
    ]

    await hass.async_block_till_done()
    assert (
        hass.states.get("sensor.marijampole_neste_vilkaviskio_g_61d") is not None
    )


async def test_reconfigure_resets_city_and_stations(hass, aioclient_mock):
    """Reconfigure changes the municipality and clears the dependent options."""
    new_municipality = "Vilniaus m. sav."
    new_rows = [
        row(
            "Neste",
            "Vilnius, Gedimino g. 1, 01103",
            "benzinas_95",
            "1.850",
            municipality=new_municipality,
        )
    ]
    aioclient_mock.get(prices_url(), json=prices_payload(rows=ROWS + new_rows))

    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Marijampolė",
        unique_id=MUNICIPALITY.lower(),
        data=entry_data(),
        options=entry_options(
            mode=STATIONS_MODE_SELECTED,
            stations=["Neste - Marijampolė, Vilkaviškio g. 61D, 68153"],
        ),
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_RECONFIGURE, "entry_id": entry.entry_id},
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reconfigure"
    assert result["description_placeholders"]["current"] == MUNICIPALITY
    selector = next(iter(result["data_schema"].schema.values()))
    assert {option["value"] for option in selector.config["options"]} == {
        MUNICIPALITY,
        new_municipality,
    }

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_MUNICIPALITY: new_municipality}
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert entry.data[CONF_MUNICIPALITY] == new_municipality
    assert entry.title == new_municipality
    assert entry.unique_id == new_municipality.lower()
    assert entry.options == {
        CONF_CITY_PREFIX: "",
        CONF_STATIONS_MODE: STATIONS_MODE_NONE,
        CONF_STATIONS: [],
    }
    # The reload fetched the new municipality; the existing entity ids are kept.
    assert hass.states.get("sensor.marijampole_degalines").state == "1"
    assert hass.states.get("sensor.marijampole_neste_vilkaviskio_g_61d") is None


async def test_reconfigure_rejects_configured_municipality(hass, aioclient_mock):
    """A municipality that already has an entry cannot be picked again."""
    new_municipality = "Vilniaus m. sav."
    aioclient_mock.get(
        prices_url(),
        json=prices_payload(
            rows=[
                *ROWS,
                row(
                    "Neste",
                    "Vilnius, Gedimino g. 1, 01103",
                    "benzinas_95",
                    "1.850",
                    municipality=new_municipality,
                ),
            ]
        ),
    )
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

    MockConfigEntry(
        domain=DOMAIN,
        title="Vilnius",
        unique_id=new_municipality.lower(),
        data=entry_data(**{CONF_MUNICIPALITY: new_municipality}),
        options=entry_options(prefix=""),
    ).add_to_hass(hass)

    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_RECONFIGURE, "entry_id": entry.entry_id},
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_MUNICIPALITY: new_municipality}
    )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert entry.data[CONF_MUNICIPALITY] == MUNICIPALITY


async def test_reconfigure_aborts_without_data(hass, aioclient_mock):
    """A municipality without published prices is rejected."""
    new_municipality = "Vilniaus m. sav."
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

    async def fake_municipalities(session):
        return [MUNICIPALITY, new_municipality]

    async def fake_prices(session, municipality):
        return PricesResponse(rows=[], updated_at=None)

    with (
        patch(
            "custom_components.lt_fuel_prices.config_flow.async_get_municipalities",
            side_effect=fake_municipalities,
        ),
        patch(
            "custom_components.lt_fuel_prices.config_flow.async_get_prices",
            side_effect=fake_prices,
        ),
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": SOURCE_RECONFIGURE, "entry_id": entry.entry_id},
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_MUNICIPALITY: new_municipality}
        )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "no_data"
    assert entry.data[CONF_MUNICIPALITY] == MUNICIPALITY
