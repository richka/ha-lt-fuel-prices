"""Async client for the public LEA (ENA) fuel price API.

The API is the same one used by the official map at https://degalukainos.ena.lt/.
Since December 2026 it is public: no bearer token is required. The endpoint
returns every station with its fuel prices and the time each price was reported.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any

from aiohttp import ClientError, ClientSession, ClientTimeout

from .const import API_BASE_URL, REQUEST_TIMEOUT
from .snapshot import parse_updated_at

_LOGGER = logging.getLogger(__name__)

_TIMEOUT = ClientTimeout(total=REQUEST_TIMEOUT)
PRICES_URL = f"{API_BASE_URL}/public/prices/latest"


class EnaApiError(Exception):
    """Base error for the LEA API."""


class EnaApiConnectionError(EnaApiError):
    """The API could not be reached or returned an unexpected payload."""


class EnaApiRateLimitError(EnaApiError):
    """The API rate limit was exceeded (HTTP 429)."""

    def __init__(self, message: str, retry_after: int | None = None) -> None:
        """Initialize the error with an optional retry delay in seconds."""
        super().__init__(message)
        self.retry_after = retry_after


@dataclass(frozen=True, slots=True)
class PricesResponse:
    """Parsed response of the prices endpoint."""

    rows: list[dict[str, Any]]
    updated_at: str | None


def _station_rows(
    station: dict[str, Any], municipality: str
) -> list[dict[str, Any]]:
    """Flatten one station object into the per-fuel rows used internally."""
    name = station.get("gas_station_name")
    address = station.get("address")
    prices = station.get("prices")
    if not isinstance(prices, dict):
        return []

    rows: list[dict[str, Any]] = []
    for fuel, record in prices.items():
        if not isinstance(record, dict):
            continue
        rows.append(
            {
                "gas_station_name": name,
                "address": address,
                "fuel_type": fuel,
                "price": record.get("price"),
                "municipality": municipality,
                "_submitted_at": record.get("submitted_at"),
            }
        )
    return rows


def _latest_timestamp(rows: list[dict[str, Any]]) -> str | None:
    """Return the newest ``submitted_at`` among the flattened rows."""
    latest: datetime | None = None
    for row in rows:
        parsed = parse_updated_at(row.pop("_submitted_at", None))
        if parsed is not None and (latest is None or parsed > latest):
            latest = parsed
    return latest.isoformat() if latest is not None else None


async def async_get_prices(
    session: ClientSession, municipality: str
) -> PricesResponse:
    """Return the latest price rows for one municipality."""
    payload = await _async_get_json(session, PRICES_URL)
    data = payload.get("data")
    if not isinstance(data, list):
        raise EnaApiConnectionError("Unexpected payload: 'data' is not a list")

    rows: list[dict[str, Any]] = []
    for station in data:
        if not isinstance(station, dict):
            continue
        if station.get("municipality") != municipality:
            continue
        rows.extend(_station_rows(station, municipality))

    updated_at = _latest_timestamp(rows)
    return PricesResponse(rows=rows, updated_at=updated_at)


async def async_get_municipalities(session: ClientSession) -> list[str]:
    """Return all municipalities known to the API."""
    payload = await _async_get_json(session, PRICES_URL)
    data = payload.get("data")
    if not isinstance(data, list):
        raise EnaApiConnectionError("Unexpected payload: 'data' is not a list")
    return sorted(
        {
            str(station["municipality"])
            for station in data
            if isinstance(station, dict) and station.get("municipality")
        }
    )


async def _async_get_json(session: ClientSession, url: str) -> dict[str, Any]:
    headers = {"Accept": "application/json"}
    try:
        async with session.get(url, headers=headers, timeout=_TIMEOUT) as response:
            if response.status == 429:
                raise EnaApiRateLimitError(
                    "LEA API rate limit reached (HTTP 429)",
                    retry_after=_parse_retry_after(response.headers.get("Retry-After")),
                )
            response.raise_for_status()
            payload = await response.json(content_type=None)
    except EnaApiError:
        raise
    except (ClientError, TimeoutError) as err:
        raise EnaApiConnectionError(str(err)) from err
    except ValueError as err:
        raise EnaApiConnectionError(f"Invalid JSON response: {err}") from err

    if not isinstance(payload, dict):
        raise EnaApiConnectionError("Unexpected payload: not a JSON object")
    return payload


def _parse_retry_after(value: str | None) -> int | None:
    """Parse a Retry-After header given in seconds or as an HTTP date."""
    if not value:
        return None
    value = value.strip()
    try:
        seconds = int(value)
    except ValueError:
        try:
            when = parsedate_to_datetime(value)
        except (TypeError, ValueError):
            return None
        if when.tzinfo is None:
            when = when.replace(tzinfo=UTC)
        seconds = int((when - datetime.now(UTC)).total_seconds())
    return seconds if seconds > 0 else None
