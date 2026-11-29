"""Opsætning af Ladeplan."""
from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import selector

from .const import (
    CONF_CAPACITY,
    CONF_CHARGER_SWITCH,
    CONF_EFFICIENCY,
    CONF_ENERGY_SENSOR,
    CONF_FORECAST_ENTITY,
    CONF_NOTIFY,
    CONF_PLUGGED_SENSOR,
    CONF_POWER,
    CONF_PRICE_ENTITIES,
    CONF_LIMIT_SENSOR,
    CONF_POWER_SENSORS,
    CONF_SOC_SENSOR,
    DEFAULT_CAPACITY,
    DEFAULT_EFFICIENCY,
    DEFAULT_POWER,
    DOMAIN,
)


def _guess(hass: HomeAssistant, domain: str, *parts: str) -> str | None:
    for state in hass.states.async_all(domain):
        if all(p in state.entity_id for p in parts):
            return state.entity_id
    return None


def _suggestions(hass: HomeAssistant) -> dict[str, Any]:
    prices = [
        e
        for e in (
            _guess(hass, "sensor", "stromligning", "current_price_vat"),
            _guess(hass, "binary_sensor", "stromligning", "tomorrow_available_vat"),
        )
        if e
    ]
    return {
        CONF_PRICE_ENTITIES: prices,
        CONF_FORECAST_ENTITY: _guess(hass, "sensor", "stromligning", "forecasts_vat"),
        CONF_CHARGER_SWITCH: _guess(hass, "switch", "monta", "start_stop"),
        CONF_PLUGGED_SENSOR: _guess(hass, "binary_sensor", "monta", "cable_plugged_in"),
        CONF_ENERGY_SENSOR: None,
        CONF_SOC_SENSOR: None,
        CONF_POWER_SENSORS: [],
        CONF_LIMIT_SENSOR: None,
        CONF_CAPACITY: DEFAULT_CAPACITY,
        CONF_POWER: DEFAULT_POWER,
        CONF_EFFICIENCY: DEFAULT_EFFICIENCY,
        CONF_NOTIFY: "",
    }


def _schema(values: dict[str, Any]) -> vol.Schema:
    def opt(key: str) -> dict[str, Any]:
        v = values.get(key)
        return {"description": {"suggested_value": v}} if v not in (None, "", []) else {}

    return vol.Schema(
        {
            vol.Required(CONF_PRICE_ENTITIES, **opt(CONF_PRICE_ENTITIES)): selector.EntitySelector(
                selector.EntitySelectorConfig(domain=["sensor", "binary_sensor"], multiple=True)
            ),
            vol.Optional(CONF_FORECAST_ENTITY, **opt(CONF_FORECAST_ENTITY)): selector.EntitySelector(
                selector.EntitySelectorConfig(domain="sensor")
            ),
            vol.Required(CONF_CHARGER_SWITCH, **opt(CONF_CHARGER_SWITCH)): selector.EntitySelector(
                selector.EntitySelectorConfig(domain="switch")
            ),
            vol.Required(CONF_PLUGGED_SENSOR, **opt(CONF_PLUGGED_SENSOR)): selector.EntitySelector(
                selector.EntitySelectorConfig(domain="binary_sensor")
            ),
            vol.Optional(CONF_ENERGY_SENSOR, **opt(CONF_ENERGY_SENSOR)): selector.EntitySelector(
                selector.EntitySelectorConfig(domain="sensor", device_class="energy")
            ),
            vol.Optional(CONF_POWER_SENSORS, **opt(CONF_POWER_SENSORS)): selector.EntitySelector(
                selector.EntitySelectorConfig(domain="sensor", device_class="power", multiple=True)
            ),
            vol.Optional(CONF_SOC_SENSOR, **opt(CONF_SOC_SENSOR)): selector.EntitySelector(
                selector.EntitySelectorConfig(domain=["sensor", "number"])
            ),
            vol.Optional(CONF_LIMIT_SENSOR, **opt(CONF_LIMIT_SENSOR)): selector.EntitySelector(
                selector.EntitySelectorConfig(domain=["sensor", "number"])
            ),
            vol.Required(CONF_CAPACITY, default=values.get(CONF_CAPACITY, DEFAULT_CAPACITY)): selector.NumberSelector(
                selector.NumberSelectorConfig(min=10, max=150, step=0.5, unit_of_measurement="kWh", mode="box")
            ),
            vol.Required(CONF_POWER, default=values.get(CONF_POWER, DEFAULT_POWER)): selector.NumberSelector(
                selector.NumberSelectorConfig(min=1.4, max=22, step=0.1, unit_of_measurement="kW", mode="box")
            ),
            vol.Required(CONF_EFFICIENCY, default=values.get(CONF_EFFICIENCY, DEFAULT_EFFICIENCY)): selector.NumberSelector(
                selector.NumberSelectorConfig(min=70, max=100, step=1, unit_of_measurement="%", mode="box")
            ),
            vol.Optional(CONF_NOTIFY, **opt(CONF_NOTIFY)): selector.TextSelector(),
        }
    )


class LadeplanConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(title="Ladeplan", data=user_input)
        return self.async_show_form(step_id="user", data_schema=_schema(_suggestions(self.hass)))

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return LadeplanOptionsFlow()


class LadeplanOptionsFlow(OptionsFlow):
    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        current = {**self.config_entry.data, **self.config_entry.options}
        return self.async_show_form(step_id="init", data_schema=_schema(current))
