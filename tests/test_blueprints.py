"""Blueprinty (D170): každý se načte jako automatizace a spínač podle levné elektřiny přepíná."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import pytest
from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component

BLUEPRINTS = Path(__file__).resolve().parents[1] / "blueprints" / "automation" / "spotovy_radar"
CHEAP = "binary_sensor.spotovy_radar_levna_elektrina_ted"
INPUTS: dict[str, dict[str, Any]] = {
    "spotrebic_do_terminu.yaml": {"target": "input_boolean.mycka"},
    "nabit_do_terminu.yaml": {"target": "input_boolean.wallbox", "fallback_on": True},
    "kolik_stoji_zitrek.yaml": {"notify_action": "notify.notify"},
    "levna_elektrina_spinac.yaml": {"cheap_sensor": CHEAP, "target": "input_boolean.zasuvka"},
}


def _install(hass: HomeAssistant) -> None:
    target = Path(hass.config.path("blueprints", "automation", "spotovy_radar"))
    target.mkdir(parents=True, exist_ok=True)
    for path in BLUEPRINTS.glob("*.yaml"):
        shutil.copy(path, target / path.name)


async def _automation(hass: HomeAssistant, name: str, inputs: dict[str, Any]) -> None:
    assert await async_setup_component(hass, "homeassistant", {})  # homeassistant.turn_on
    await async_setup_component(
        hass, "input_boolean", {"input_boolean": {"mycka": {}, "wallbox": {}, "zasuvka": {}}}
    )
    assert await async_setup_component(
        hass,
        "automation",
        {
            "automation": {
                "id": "test",
                "alias": "test",
                "use_blueprint": {"path": f"spotovy_radar/{name}", "input": inputs},
            }
        },
    )
    await hass.async_block_till_done()


def test_every_blueprint_is_listed() -> None:
    assert sorted(p.name for p in BLUEPRINTS.glob("*.yaml")) == sorted(INPUTS)


# Časový spouštěč nechá v HA naplánovaný časovač (další 21:00), to je v pořádku.
@pytest.mark.parametrize("expected_lingering_timers", [True])
@pytest.mark.parametrize("name", sorted(INPUTS))
async def test_blueprint_loads_as_automation(hass: HomeAssistant, name: str) -> None:
    _install(hass)
    await _automation(hass, name, INPUTS[name])
    state = hass.states.get("automation.test")
    assert state is not None
    assert state.state == STATE_ON  # neplatná konfigurace by automatizaci vypnula


async def test_cheap_switch_follows_sensor_and_turns_off_on_outage(hass: HomeAssistant) -> None:
    _install(hass)
    hass.states.async_set(CHEAP, STATE_OFF)
    await _automation(hass, "levna_elektrina_spinac.yaml", INPUTS["levna_elektrina_spinac.yaml"])
    hass.states.async_set(CHEAP, STATE_ON)
    await hass.async_block_till_done()
    assert hass.states.get("input_boolean.zasuvka").state == STATE_ON  # type: ignore[union-attr]
    hass.states.async_set(CHEAP, STATE_UNAVAILABLE)
    await hass.async_block_till_done()
    assert hass.states.get("input_boolean.zasuvka").state == STATE_OFF  # type: ignore[union-attr]
