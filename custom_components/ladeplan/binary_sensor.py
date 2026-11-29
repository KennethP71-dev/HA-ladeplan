"""Binær sensor: skal der lades lige nu ifølge planen."""
from __future__ import annotations

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from .entity import LadeplanEntity


async def async_setup_entry(hass: HomeAssistant, entry, async_add_entities: AddEntitiesCallback) -> None:
    async_add_entities([ChargeWindowSensor(entry.runtime_data)])


class ChargeWindowSensor(LadeplanEntity, BinarySensorEntity):
    _attr_icon = "mdi:battery-charging"

    def __init__(self, ctrl) -> None:
        super().__init__(ctrl, "charge_window", "Ladevindue")

    @property
    def is_on(self) -> bool:
        plan = self.ctrl.plan
        return bool(plan and plan.charging_at(dt_util.now()))
