"""Sensorer for Ladeplan."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.const import PERCENTAGE, UnitOfPower
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import STATUS_LABELS
from .entity import LadeplanEntity


async def async_setup_entry(hass: HomeAssistant, entry, async_add_entities: AddEntitiesCallback) -> None:
    ctrl = entry.runtime_data
    async_add_entities(
        [
            StatusSensor(ctrl),
            BatterySensor(ctrl),
            StartSensor(ctrl),
            DeadlineSensor(ctrl),
            CostSensor(ctrl),
        ]
    )
    if ctrl.cfg.get("power_sensors"):
        async_add_entities([PowerSensor(ctrl)])


class StatusSensor(LadeplanEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = list(STATUS_LABELS)
    _attr_icon = "mdi:ev-station"

    def __init__(self, ctrl) -> None:
        super().__init__(ctrl, "status", "Status")

    @property
    def native_value(self) -> str:
        return self.ctrl.status

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        d = self.ctrl.as_dict()
        plan = d["plan"] or {}
        return {
            "tekst": d["status_label"],
            "tilstand": d["mode"],
            "segmenter": plan.get("segments", []),
            "maal": plan.get("target"),
            "regel": plan.get("source"),
            "energi_kwh": plan.get("energy"),
            "besparelse": plan.get("savings"),
            "foreloebig": plan.get("preliminary"),
        }


class BatterySensor(LadeplanEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.BATTERY
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, ctrl) -> None:
        super().__init__(ctrl, "battery", "Batteri (anslået)")

    @property
    def native_value(self) -> float:
        return round(self.ctrl.car["soc"])

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"bil": self.ctrl.car["name"], "kilde": self.ctrl.car.get("soc_source")}


class StartSensor(LadeplanEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_icon = "mdi:clock-start"

    def __init__(self, ctrl) -> None:
        super().__init__(ctrl, "next_start", "Næste start")

    @property
    def native_value(self) -> datetime | None:
        return self.ctrl.plan.start if self.ctrl.plan else None


class DeadlineSensor(LadeplanEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_icon = "mdi:flag-checkered"

    def __init__(self, ctrl) -> None:
        super().__init__(ctrl, "deadline", "Klar kl.")

    @property
    def native_value(self) -> datetime | None:
        return self.ctrl.plan.deadline if self.ctrl.plan else None


class CostSensor(LadeplanEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_native_unit_of_measurement = "DKK"
    _attr_icon = "mdi:cash"

    def __init__(self, ctrl) -> None:
        super().__init__(ctrl, "cost", "Forventet pris")

    @property
    def native_value(self) -> float | None:
        return round(self.ctrl.plan.cost, 2) if self.ctrl.plan else None


class PowerSensor(LadeplanEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.POWER
    _attr_native_unit_of_measurement = UnitOfPower.KILO_WATT
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 1

    def __init__(self, ctrl) -> None:
        super().__init__(ctrl, "power", "Ladeeffekt")

    @property
    def native_value(self) -> float | None:
        live = self.ctrl.live()
        return live["kw"] if live else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        live = self.ctrl.live() or {}
        attrs: dict[str, Any] = {"faser": live.get("active_phases")}
        for p in live.get("phases", []):
            attrs[p["name"].lower()] = p["kw"]
        return attrs
