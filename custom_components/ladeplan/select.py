"""Tilstandsvælger: Smart / Lad nu / Fra."""
from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import MODE_LABELS, MODES
from .entity import LadeplanEntity

LABEL_TO_MODE = {v: k for k, v in MODE_LABELS.items()}


async def async_setup_entry(hass: HomeAssistant, entry, async_add_entities: AddEntitiesCallback) -> None:
    async_add_entities([ModeSelect(entry.runtime_data)])


class ModeSelect(LadeplanEntity, SelectEntity):
    _attr_icon = "mdi:tune-variant"
    _attr_options = [MODE_LABELS[m] for m in MODES]

    def __init__(self, ctrl) -> None:
        super().__init__(ctrl, "mode", "Tilstand")

    @property
    def current_option(self) -> str:
        return MODE_LABELS[self.ctrl.state["mode"]]

    async def async_select_option(self, option: str) -> None:
        await self.ctrl.async_update({"mode": LABEL_TO_MODE[option]})
