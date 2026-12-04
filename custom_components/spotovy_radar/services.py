"""Akce pro automatizace a blueprinty (D170): počítají z výhledu, který integrace už má,
žádný dotaz na API navíc.

- `spotovy_radar.find_window`: nejlevnější souvislé okno do termínu (myčka, pračka).
- `spotovy_radar.plan`: nejlevnější čtvrthodiny do termínu jako intervaly (auto, bojler).
- `spotovy_radar.days`: souhrn dnů výhledu (průměr, nejlevnější a nejdražší okno).

Bez dat (výpadek API, neplatný klíč) akce skončí chybou: automatizace se zastaví a nic
nezapne, pokud v ní není výslovně záložní větev.
"""

from __future__ import annotations

from datetime import datetime, time, timedelta
from typing import TYPE_CHECKING, Any

import voluptuous as vol
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.util import dt as dt_util

from .const import DOMAIN, HORIZON_HOURS
from .forecast import (
    Forecast,
    cheapest_slots,
    day_summaries,
    merge_slots,
    slots_for,
    window_before,
)

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .coordinator import SpotovyRadarCoordinator

ATTR_ENTRY = "config_entry_id"
ATTR_HOURS = "hours"
ATTR_UNTIL = "until"
ATTR_AFTER = "after"
ATTR_KWH = "kwh"
ATTR_POWER = "power_kw"
ATTR_EFFICIENCY = "efficiency"
ATTR_WINDOW = "window_hours"

_HOURS = vol.All(vol.Coerce(float), vol.Range(min=0.25, max=24))
_MOMENT = vol.Any(cv.time, cv.datetime)
_BASE = {vol.Optional(ATTR_ENTRY): cv.string}

FIND_WINDOW_SCHEMA = vol.Schema(
    {
        **_BASE,
        vol.Required(ATTR_HOURS): _HOURS,
        vol.Optional(ATTR_UNTIL): _MOMENT,
        vol.Optional(ATTR_AFTER): _MOMENT,
    }
)
PLAN_SCHEMA = vol.Schema(
    {
        **_BASE,
        vol.Exclusive(ATTR_HOURS, "amount"): vol.All(
            vol.Coerce(float), vol.Range(min=0.25, max=72)
        ),
        vol.Exclusive(ATTR_KWH, "amount"): vol.All(vol.Coerce(float), vol.Range(min=0.1, max=500)),
        vol.Optional(ATTR_POWER): vol.All(vol.Coerce(float), vol.Range(min=0.1, max=50)),
        vol.Optional(ATTR_EFFICIENCY, default=0.9): vol.All(
            vol.Coerce(float), vol.Range(min=0.5, max=1)
        ),
        vol.Optional(ATTR_UNTIL): _MOMENT,
        vol.Optional(ATTR_AFTER): _MOMENT,
    }
)
DAYS_SCHEMA = vol.Schema({**_BASE, vol.Optional(ATTR_WINDOW, default=3): _HOURS})


def _coordinator(hass: HomeAssistant, call: ServiceCall) -> SpotovyRadarCoordinator:
    """Načtená položka integrace: zadaná, nebo jediná (s víc klíči je potřeba vybrat)."""
    entries = [
        e
        for e in hass.config_entries.async_entries(DOMAIN)
        if e.state is ConfigEntryState.LOADED
        and (ATTR_ENTRY not in call.data or e.entry_id == call.data[ATTR_ENTRY])
    ]
    if not entries:
        raise ServiceValidationError("Integrace Spotový Radar není načtená")
    if len(entries) > 1:
        raise ServiceValidationError("Je nastaveno víc klíčů, zadejte config_entry_id")
    coordinator: SpotovyRadarCoordinator = entries[0].runtime_data
    if coordinator.data is None or not coordinator.last_update_success:
        raise HomeAssistantError("Výhled Spotového Radaru je nedostupný")
    return coordinator


def _moment(value: time | datetime | None, now: datetime, *, default: datetime) -> datetime:
    """Čas dne → nejbližší takový okamžik od teď (místní čas HA), datum a čas → UTC."""
    if value is None:
        return default
    if isinstance(value, datetime):
        local = value if value.tzinfo else value.replace(tzinfo=dt_util.get_default_time_zone())
        return dt_util.as_utc(local)
    local_now = dt_util.as_local(now)
    candidate = local_now.replace(hour=value.hour, minute=value.minute, second=0, microsecond=0)
    if candidate <= local_now:
        candidate += timedelta(days=1)
    return dt_util.as_utc(candidate)


def _iso(moment: datetime) -> str:
    return dt_util.as_local(moment).isoformat()


def _minutes(moment: datetime, now: datetime) -> int:
    return max(0, round((moment - now).total_seconds() / 60))


def _limits(call: ServiceCall, now: datetime) -> tuple[datetime, datetime | None]:
    horizon = now + timedelta(hours=HORIZON_HOURS)
    until = _moment(call.data.get(ATTR_UNTIL), now, default=horizon)
    after = call.data.get(ATTR_AFTER)
    start = _moment(after, now, default=now) if after is not None else None
    if start is not None and until <= start:
        raise ServiceValidationError("Termín musí být po začátku")
    return until, start


def find_window(forecast: Forecast, call: ServiceCall, now: datetime) -> dict[str, Any]:
    hours = call.data[ATTR_HOURS]
    until, after = _limits(call, now)
    window = window_before(forecast.points, now, hours=hours, until=until, after=after)
    if window is None:
        return {"found": False, "until": _iso(until), "unit": forecast.unit}
    slots = round(hours * 4)
    chosen = [p for p in forecast.points if p.start >= window.start][:slots]
    end = chosen[-1].end
    return {
        "found": True,
        "start": _iso(window.start),
        "end": _iso(end),
        "minutes_until_start": _minutes(window.start, now),
        "average_price": round(sum(p.price for p in chosen) / len(chosen), 4),
        "forecast": any(not p.official for p in chosen),
        "until": _iso(until),
        "unit": forecast.unit,
    }


def plan(forecast: Forecast, call: ServiceCall, now: datetime) -> dict[str, Any]:
    try:
        count = slots_for(
            hours=call.data.get(ATTR_HOURS),
            kwh=call.data.get(ATTR_KWH),
            power_kw=call.data.get(ATTR_POWER, 0.0),
            efficiency=call.data[ATTR_EFFICIENCY],
        )
    except ValueError as err:
        raise ServiceValidationError("Zadejte hours, nebo kwh s power_kw") from err
    until, after = _limits(call, now)
    slots = cheapest_slots(forecast.points, now, count=count, until=until, after=after)
    intervals = merge_slots(slots)
    return {
        "feasible": len(slots) == count,
        "slots_needed": count,
        "slots": len(slots),
        "intervals": [{"start": _iso(a), "end": _iso(b)} for a, b in intervals],
        "active_now": any(a <= now < b for a, b in intervals),
        "average_price": round(sum(p.price for p in slots) / len(slots), 4) if slots else None,
        "forecast": any(not p.official for p in slots),
        "until": _iso(until),
        "unit": forecast.unit,
    }


def days(forecast: Forecast, call: ServiceCall, now: datetime) -> dict[str, Any]:
    hours = call.data[ATTR_WINDOW]
    size = timedelta(hours=hours)
    return {
        "unit": forecast.unit,
        "window_hours": hours,
        "days": [
            {
                "date": d.day.isoformat(),
                "average_price": round(d.average, 4),
                "cheapest_start": _iso(d.cheapest.start),
                "cheapest_end": _iso(d.cheapest.start + size),
                "cheapest_price": round(d.cheapest_price, 4),
                "peak_start": _iso(d.peak.start),
                "peak_end": _iso(d.peak.start + size),
                "peak_price": round(d.peak_price, 4),
                "forecast": d.forecast,
                "complete": d.complete,
            }
            for d in day_summaries(forecast.points, now, hours=hours)
        ],
    }


def async_setup_services(hass: HomeAssistant) -> None:
    for name, handler, schema in (
        ("find_window", find_window, FIND_WINDOW_SCHEMA),
        ("plan", plan, PLAN_SCHEMA),
        ("days", days, DAYS_SCHEMA),
    ):

        async def respond(call: ServiceCall, handler: Any = handler) -> ServiceResponse:
            forecast = _coordinator(hass, call).data
            response: ServiceResponse = handler(forecast, call, dt_util.utcnow())
            return response

        hass.services.async_register(
            DOMAIN, name, respond, schema=schema, supports_response=SupportsResponse.ONLY
        )
