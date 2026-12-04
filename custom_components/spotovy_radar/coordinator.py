"""Stahování výhledu každých 5 minut, jeden dotaz pro všechny entity. Intenzita CO₂
u účtů CZ jednou za hodinu, její výpadek ceny neshodí."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from typing import TYPE_CHECKING

from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import AuthError, RateLimitError, SpotovyRadarClient, SpotovyRadarError, SubscriptionError
from .const import CO2_INTERVAL, DOMAIN, LOGGER, UPDATE_INTERVAL
from .forecast import CO2_UNIT, Co2Point, Forecast

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant


class SpotovyRadarCoordinator(DataUpdateCoordinator[Forecast]):
    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, client: SpotovyRadarClient) -> None:
        super().__init__(
            hass, LOGGER, name=DOMAIN, config_entry=entry, update_interval=UPDATE_INTERVAL
        )
        self.client = client
        self._co2: tuple[Co2Point, ...] = ()
        self._co2_at: datetime | None = None

    async def _async_update_data(self) -> Forecast:
        try:
            forecast = await self.client.forecast()
        except AuthError as err:
            raise ConfigEntryAuthFailed("API klíč neplatí nebo byl zrušen") from err
        except SubscriptionError as err:
            raise UpdateFailed("API je součástí tarifu Smart Home") from err
        except RateLimitError as err:
            raise UpdateFailed("Překročený limit dotazů na API") from err
        except SpotovyRadarError as err:
            raise UpdateFailed(f"Spotový Radar je nedostupný: {err}") from err
        return await self._with_co2(forecast)

    async def _with_co2(self, forecast: Forecast) -> Forecast:
        if forecast.unit != CO2_UNIT:
            return forecast
        now = dt_util.utcnow()
        if self._co2_at is None or now - self._co2_at >= CO2_INTERVAL:
            try:
                self._co2 = await self.client.co2()
                self._co2_at = now
            except SpotovyRadarError as err:
                # Bez CO₂ ceny běží dál, další pokus při příštím dotazu.
                LOGGER.debug("Intenzita CO₂ nedostupná: %s", err)
        return replace(forecast, co2=self._co2)
