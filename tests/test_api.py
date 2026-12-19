"""Tests for the LEA public API client."""

from __future__ import annotations

import pytest
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from custom_components.lt_fuel_prices.api import (
    EnaApiConnectionError,
    EnaApiRateLimitError,
    async_get_municipalities,
    async_get_prices,
)
from tests.helpers import (
    MUNICIPALITY,
    ROWS,
    UPDATED_AT,
    prices_payload,
    prices_url,
    row,
)


async def test_get_prices(hass, aioclient_mock):
    """Price rows and the latest submission time are returned."""
    aioclient_mock.get(prices_url(), json=prices_payload())
    session = async_get_clientsession(hass)

    response = await async_get_prices(session, MUNICIPALITY)

    assert response.rows == ROWS
    assert response.updated_at == "2026-12-09T10:00:00+02:00"


async def test_get_prices_filters_municipality(hass, aioclient_mock):
    """Only the requested municipality's stations are returned."""
    rows = [
        row(
            "Neste",
            "Vilnius, A. g. 1",
            "benzinas_95",
            "1.800",
            municipality="Vilniaus m. sav.",
        ),
        row("Neste", "Marijampolė, B. g. 2", "benzinas_95", "1.700"),
    ]
    aioclient_mock.get(prices_url(), json=prices_payload(rows=rows))
    session = async_get_clientsession(hass)

    response = await async_get_prices(session, MUNICIPALITY)

    assert [api_row["address"] for api_row in response.rows] == [
        "Marijampolė, B. g. 2"
    ]


async def test_get_prices_uses_latest_submitted_at(hass, aioclient_mock):
    """The update timestamp is the newest price submission."""
    payload = {
        "data": [
            {
                "gas_station_name": "Neste",
                "municipality": MUNICIPALITY,
                "address": "Marijampolė, A. g. 1",
                "prices": {
                    "benzinas_95": {
                        "price": 1.8,
                        "submitted_at": UPDATED_AT,
                    }
                },
            },
            {
                "gas_station_name": "Alauša",
                "municipality": MUNICIPALITY,
                "address": "Marijampolė, B. g. 2",
                "prices": {
                    "dyzelinas": {
                        "price": 2.0,
                        "submitted_at": "2026-12-09 16:59:36",
                    }
                },
            },
        ]
    }
    aioclient_mock.get(prices_url(), json=payload)
    session = async_get_clientsession(hass)

    response = await async_get_prices(session, MUNICIPALITY)

    assert response.updated_at == "2026-12-09T16:59:36+02:00"


async def test_get_prices_server_error(hass, aioclient_mock):
    """Server errors turn into a connection error."""
    aioclient_mock.get(prices_url(), status=500)
    session = async_get_clientsession(hass)

    with pytest.raises(EnaApiConnectionError):
        await async_get_prices(session, MUNICIPALITY)


async def test_get_prices_rate_limited(hass, aioclient_mock):
    """A 429 response carries the Retry-After delay."""
    aioclient_mock.get(prices_url(), status=429, headers={"Retry-After": "120"})
    session = async_get_clientsession(hass)

    with pytest.raises(EnaApiRateLimitError) as exc_info:
        await async_get_prices(session, MUNICIPALITY)

    assert exc_info.value.retry_after == 120


async def test_get_prices_rate_limited_without_retry_after(hass, aioclient_mock):
    """A 429 without Retry-After still raises the rate limit error."""
    aioclient_mock.get(prices_url(), status=429)
    session = async_get_clientsession(hass)

    with pytest.raises(EnaApiRateLimitError) as exc_info:
        await async_get_prices(session, MUNICIPALITY)

    assert exc_info.value.retry_after is None


async def test_get_prices_invalid_payload(hass, aioclient_mock):
    """A payload without a data list is rejected."""
    aioclient_mock.get(prices_url(), json={"unexpected": True})
    session = async_get_clientsession(hass)

    with pytest.raises(EnaApiConnectionError):
        await async_get_prices(session, MUNICIPALITY)


async def test_get_municipalities(hass, aioclient_mock):
    """Municipalities are de-duplicated and sorted."""
    rows = [
        row(
            "Neste",
            "Vilnius, A. g. 1",
            "dyzelinas",
            "2.1",
            municipality="Vilniaus m. sav.",
        ),
        row(
            "Neste",
            "Kaunas, B. g. 1",
            "dyzelinas",
            "2.1",
            municipality="Kauno m. sav.",
        ),
        row(
            "Neste",
            "Vilnius, C. g. 1",
            "benzinas_95",
            "1.8",
            municipality="Vilniaus m. sav.",
        ),
        row("Neste", "x", "dyzelinas", "1.0", municipality=None),
    ]
    aioclient_mock.get(prices_url(), json=prices_payload(rows=rows))
    session = async_get_clientsession(hass)

    assert await async_get_municipalities(session) == [
        "Kauno m. sav.",
        "Vilniaus m. sav.",
    ]
