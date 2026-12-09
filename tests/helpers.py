"""Shared helpers for the ENA fuel prices test suite."""

from __future__ import annotations

from typing import Any

from custom_components.lt_fuel_prices.const import (
    API_BASE_URL,
    CONF_CITY_PREFIX,
    CONF_MUNICIPALITY,
    CONF_STATIONS,
    CONF_STATIONS_MODE,
    STATIONS_MODE_NONE,
)

MUNICIPALITY = "Marijampolės sav."
UPDATED_AT = "2026-12-09 10:00:00"


def row(
    name: str,
    address: str,
    fuel: str,
    price: str | None,
    municipality: str = MUNICIPALITY,
) -> dict[str, Any]:
    """Build one API price row."""
    return {
        "gas_station_name": name,
        "address": address,
        "fuel_type": fuel,
        "price": price,
        "municipality": municipality,
    }


ROWS: list[dict[str, Any]] = [
    row(
        "Neste Tarpučiai",
        "Marijampolė, Vilkaviškio g. 61D, 68153",
        "benzinas_95",
        "1.794",
    ),
    row(
        "Neste Tarpučiai",
        "Marijampolė, Vilkaviškio g. 61D, 68153",
        "dyzelinas",
        "2.194",
    ),
    row(
        "Baltic Petroleum",
        "Marijampolė,\u00a0Vasaros g. 15, 68266",
        "benzinas_95",
        "1.789",
    ),
    row(
        "Baltic Petroleum",
        "Marijampolė,\u00a0Vasaros g. 15, 68266",
        "dyzelinas",
        "2.179",
    ),
    row("Alauša", "Marijampolė, Stoties g. 49, 68261", "benzinas_95", "1.799"),
    row("Alauša", "Marijampolė, Stoties g. 49, 68261", "dyzelinas", "2.189"),
    row("Alauša", "Marijampolė, Stoties g. 49, 68261", "snd", "0.989"),
    row("Saurida", "Marijampolė, Statybininkų g. 8, 68108", "benzinas_95", None),
    row("Saurida", "Marijampolė, Statybininkų g. 8, 68108", "dyzelinas", None),
    row("Valdegra", "Igliauka, Prienų g. 7, 69117", "benzinas_95", "1.700"),
]


def prices_payload(
    rows: list[dict[str, Any]] | None = None,
    updated_at: str | None = UPDATED_AT,
) -> dict[str, Any]:
    """Build a prices API payload in the public endpoint's shape."""
    data = ROWS if rows is None else rows
    stations: dict[str, dict[str, Any]] = {}
    for api_row in data:
        address = api_row.get("address")
        if not address:
            continue
        station = stations.setdefault(
            address,
            {
                "gas_station_name": api_row.get("gas_station_name"),
                "municipality": api_row.get("municipality", MUNICIPALITY),
                "address": address,
                "fuel_types": [],
                "prices": {},
            },
        )
        fuel = api_row.get("fuel_type")
        if fuel:
            if fuel not in station["fuel_types"]:
                station["fuel_types"].append(fuel)
            station["prices"][fuel] = {
                "price": api_row.get("price"),
                "submitted_at": updated_at,
            }
    return {"data": list(stations.values())}


def prices_url(municipality: str = MUNICIPALITY) -> str:
    """Return the public prices URL used by the integration."""
    return f"{API_BASE_URL}/public/prices/latest"


def entry_data(**overrides: Any) -> dict[str, Any]:
    """Build config entry data."""
    data = {CONF_MUNICIPALITY: MUNICIPALITY}
    data.update(overrides)
    return data


def entry_options(
    prefix: str = "Marijampolė",
    mode: str = STATIONS_MODE_NONE,
    stations: list[str] | None = None,
) -> dict[str, Any]:
    """Build config entry options."""
    return {
        CONF_CITY_PREFIX: prefix,
        CONF_STATIONS_MODE: mode,
        CONF_STATIONS: stations or [],
    }
