"""Spotový Radar: ceny elektřiny v ČR a predikce na 72 hodin po čtvrthodinách."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_API_KEY, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.typing import ConfigType

from .api import SpotovyRadarClient
from .const import DOMAIN
from .coordinator import SpotovyRadarCoordinator
from .services import async_setup_services

PLATFORMS = [Platform.BINARY_SENSOR, Platform.SENSOR]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

type SpotovyRadarConfigEntry = ConfigEntry[SpotovyRadarCoordinator]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Akce pro automatizace a blueprinty (D170) jednou pro celou integraci."""
    async_setup_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: SpotovyRadarConfigEntry) -> bool:
    client = SpotovyRadarClient(async_get_clientsession(hass), entry.data[CONF_API_KEY])
    coordinator = SpotovyRadarCoordinator(hass, entry, client)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: SpotovyRadarConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
