"""Akce pro automatizace a blueprinty (D170): okno do termínu, plán čtvrthodin, souhrn dnů."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from custom_components.spotovy_radar.const import DOMAIN
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from .conftest import API_URL, NOW, forecast_body

MIDNIGHT = "2026-10-25T00:00:00+00:00"


@pytest.fixture(autouse=True)
def _frozen_time(freezer: FrozenDateTimeFactory) -> None:
    freezer.move_to(NOW)


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def _call(hass: HomeAssistant, action: str, data: dict[str, Any]) -> dict[str, Any]:
    response = await hass.services.async_call(
        DOMAIN, action, data, blocking=True, return_response=True
    )
    assert isinstance(response, dict)
    return response


def _utc(value: str) -> datetime:
    moment = dt_util.parse_datetime(value)
    assert moment is not None
    return dt_util.as_utc(moment)


async def test_find_window_before_deadline(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_entry: MockConfigEntry
) -> None:
    aioclient_mock.get(API_URL, json=forecast_body())
    await _setup(hass, mock_entry)
    # 18:00–21:00 UTC je nejlevnější blok (0,40 + 2,84 Kč/kWh).
    window = await _call(hass, "find_window", {"hours": 2, "until": MIDNIGHT})
    assert window["found"] is True
    assert _utc(window["start"]) == datetime(2026, 10, 24, 18, tzinfo=UTC)
    assert _utc(window["end"]) == datetime(2026, 10, 24, 20, tzinfo=UTC)
    assert window["average_price"] == pytest.approx(3.24)
    assert window["forecast"] is True
    assert window["unit"] == "CZK/kWh"
    assert window["minutes_until_start"] == 353
    # Do 17:00 UTC se blok nevejde: okno se zápornou čtvrthodinou ve 12:15.
    early = await _call(hass, "find_window", {"hours": 0.25, "until": "2026-10-24T17:00:00+00:00"})
    assert _utc(early["start"]) == datetime(2026, 10, 24, 12, 15, tzinfo=UTC)
    missing = await _call(hass, "find_window", {"hours": 8, "until": "2026-10-24T15:00:00+00:00"})
    assert missing["found"] is False


async def test_plan_cheapest_quarters_as_intervals(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_entry: MockConfigEntry
) -> None:
    aioclient_mock.get(API_URL, json=forecast_body())
    await _setup(hass, mock_entry)
    plan = await _call(hass, "plan", {"hours": 1, "until": MIDNIGHT})
    assert plan["feasible"] is True
    assert plan["slots"] == plan["slots_needed"] == 4
    intervals = [(_utc(i["start"]), _utc(i["end"])) for i in plan["intervals"]]
    assert intervals == [
        (datetime(2026, 10, 24, 12, 15, tzinfo=UTC), datetime(2026, 10, 24, 12, 30, tzinfo=UTC)),
        (datetime(2026, 10, 24, 18, tzinfo=UTC), datetime(2026, 10, 24, 18, 45, tzinfo=UTC)),
    ]
    assert plan["active_now"] is False
    energy = await _call(hass, "plan", {"kwh": 36, "power_kw": 11, "until": MIDNIGHT})
    assert energy["slots_needed"] == 15  # 40 kWh ze sítě po 2,75 kWh za čtvrthodinu
    short = await _call(hass, "plan", {"hours": 4, "until": "2026-10-24T13:00:00+00:00"})
    assert short["feasible"] is False
    with pytest.raises(ServiceValidationError):
        await _call(hass, "plan", {"until": MIDNIGHT})
    with pytest.raises(ServiceValidationError):
        await _call(hass, "plan", {"hours": 1, "after": MIDNIGHT, "until": MIDNIGHT})


async def test_time_of_day_deadline_in_local_time(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_entry: MockConfigEntry
) -> None:
    await hass.config.async_set_time_zone("Europe/Prague")
    aioclient_mock.get(API_URL, json=forecast_body())
    await _setup(hass, mock_entry)
    # Teď je 14:07 v Praze: 20:00 = dnes 18:00 UTC, blok 18:00–21:00 UTC se nevejde.
    plan = await _call(hass, "plan", {"hours": 1, "until": "20:00"})
    assert _utc(plan["until"]) == datetime(2026, 10, 24, 18, tzinfo=UTC)
    assert all(_utc(i["end"]) <= datetime(2026, 10, 24, 18, tzinfo=UTC) for i in plan["intervals"])
    # 07:00 už dnes bylo: zítra 07:00 (letní čas končí 25. 10. ve 3:00, tedy 06:00 UTC).
    window = await _call(hass, "find_window", {"hours": 2, "until": "07:00"})
    assert _utc(window["until"]) == datetime(2026, 10, 25, 6, tzinfo=UTC)


async def test_days_summary(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_entry: MockConfigEntry
) -> None:
    aioclient_mock.get(API_URL, json=forecast_body())
    await _setup(hass, mock_entry)
    summary = await _call(hass, "days", {})
    assert summary["unit"] == "CZK/kWh"
    days = summary["days"]
    assert [d["date"] for d in days][:2] == ["2026-10-24", "2026-10-25"]
    today = days[0]
    assert today["complete"] is False  # dnešek jen od teď
    assert _utc(today["cheapest_start"]) == datetime(2026, 10, 24, 18, tzinfo=UTC)
    assert today["cheapest_price"] == pytest.approx(3.24)


async def test_actions_without_data_fail(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_entry: MockConfigEntry
) -> None:
    with pytest.raises(ServiceValidationError):
        await _call(hass, "days", {})  # integrace ještě není načtená
    aioclient_mock.get(API_URL, json=forecast_body())
    await _setup(hass, mock_entry)
    mock_entry.runtime_data.last_update_success = False
    with pytest.raises(HomeAssistantError):
        await _call(hass, "find_window", {"hours": 1})
