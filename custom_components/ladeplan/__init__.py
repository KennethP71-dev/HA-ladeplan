"""Ladeplan – enkel smart-ladning af én elbil på én lader."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import voluptuous as vol

from homeassistant.components import frontend, panel_custom, websocket_api
from homeassistant.components.http import StaticPathConfig
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect

from .const import DOMAIN, PANEL_URL, SIGNAL_UPDATE, STATIC_URL, VERSION
from .controller import LadeplanController

PLATFORMS = [Platform.SENSOR, Platform.BINARY_SENSOR, Platform.SELECT]

type LadeplanEntry = ConfigEntry[LadeplanController]


async def async_setup_entry(hass: HomeAssistant, entry: LadeplanEntry) -> bool:
    controller = LadeplanController(hass, entry)
    entry.runtime_data = controller
    hass.data[DOMAIN] = controller

    await _async_register_frontend(hass)
    _register_websocket(hass)

    await controller.async_start()
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: LadeplanEntry) -> bool:
    ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if ok:
        await entry.runtime_data.async_stop()
        frontend.async_remove_panel(hass, PANEL_URL)
        hass.data.pop(DOMAIN, None)
    return ok


async def _async_reload(hass: HomeAssistant, entry: LadeplanEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def _async_register_frontend(hass: HomeAssistant) -> None:
    flag = f"{DOMAIN}_static"
    if not hass.data.get(flag):
        await hass.http.async_register_static_paths(
            [StaticPathConfig(STATIC_URL, str(Path(__file__).parent / "frontend"), False)]
        )
        hass.data[flag] = True
    await panel_custom.async_register_panel(
        hass,
        frontend_url_path=PANEL_URL,
        webcomponent_name="ladeplan-panel",
        sidebar_title="Ladeplan",
        sidebar_icon="mdi:ev-station",
        module_url=f"{STATIC_URL}/ladeplan-panel.js?v={VERSION}",
        require_admin=False,
        config={},
    )


def _controller(hass: HomeAssistant) -> LadeplanController | None:
    return hass.data.get(DOMAIN)


@callback
def _register_websocket(hass: HomeAssistant) -> None:
    flag = f"{DOMAIN}_ws"
    if hass.data.get(flag):
        return
    hass.data[flag] = True
    websocket_api.async_register_command(hass, ws_state)
    websocket_api.async_register_command(hass, ws_subscribe)
    websocket_api.async_register_command(hass, ws_update)
    websocket_api.async_register_command(hass, ws_history)
    websocket_api.async_register_command(hass, ws_history_edit)
    websocket_api.async_register_command(hass, ws_csv)
    websocket_api.async_register_command(hass, ws_prices)


@websocket_api.websocket_command({vol.Required("type"): "ladeplan/state"})
@callback
def ws_state(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    ctrl = _controller(hass)
    if ctrl is None:
        connection.send_error(msg["id"], "not_loaded", "Ladeplan er ikke sat op")
        return
    connection.send_result(msg["id"], ctrl.as_dict())


@websocket_api.websocket_command({vol.Required("type"): "ladeplan/subscribe"})
@callback
def ws_subscribe(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    ctrl = _controller(hass)
    if ctrl is None:
        connection.send_error(msg["id"], "not_loaded", "Ladeplan er ikke sat op")
        return

    @callback
    def forward() -> None:
        current = _controller(hass)
        if current is not None:
            connection.send_message(websocket_api.event_message(msg["id"], current.as_dict()))

    connection.subscriptions[msg["id"]] = async_dispatcher_connect(hass, SIGNAL_UPDATE, forward)
    connection.send_result(msg["id"])
    forward()


@websocket_api.websocket_command(
    {
        vol.Required("type"): "ladeplan/update",
        vol.Optional("mode"): str,
        vol.Optional("soc"): vol.Coerce(float),
        vol.Optional("rules"): dict,
        vol.Optional("once"): dict,
        vol.Optional("retry"): bool,
        vol.Optional("car"): str,
        vol.Optional("select_car"): str,
        vol.Optional("default_car"): str,
        vol.Optional("delete_car"): str,
        vol.Optional("car_settings"): dict,
        vol.Optional("add_car"): dict,
        vol.Optional("forget_auth"): str,
    }
)
@websocket_api.async_response
async def ws_update(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    ctrl = _controller(hass)
    if ctrl is None:
        connection.send_error(msg["id"], "not_loaded", "Ladeplan er ikke sat op")
        return
    data: dict[str, Any] = {k: v for k, v in msg.items() if k not in ("id", "type")}
    try:
        await ctrl.async_update(data)
    except (ValueError, TypeError, KeyError) as err:
        connection.send_error(msg["id"], "invalid", str(err))
        return
    connection.send_result(msg["id"], ctrl.as_dict())


@websocket_api.websocket_command({vol.Required("type"): "ladeplan/history", vol.Required("car"): str})
@callback
def ws_history(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    ctrl = _controller(hass)
    if ctrl is None:
        connection.send_error(msg["id"], "not_loaded", "Ladeplan er ikke sat op")
        return
    try:
        connection.send_result(msg["id"], ctrl.history_for(msg["car"]))
    except ValueError as err:
        connection.send_error(msg["id"], "invalid", str(err))


@websocket_api.websocket_command(
    {
        vol.Required("type"): "ladeplan/history_edit",
        vol.Required("session"): str,
        vol.Optional("car"): str,
        vol.Optional("delete", default=False): bool,
    }
)
@websocket_api.async_response
async def ws_history_edit(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    ctrl = _controller(hass)
    if ctrl is None:
        connection.send_error(msg["id"], "not_loaded", "Ladeplan er ikke sat op")
        return
    try:
        await ctrl.async_history_edit(msg["session"], msg.get("car"), msg["delete"])
    except ValueError as err:
        connection.send_error(msg["id"], "invalid", str(err))
        return
    connection.send_result(msg["id"])


@websocket_api.websocket_command({vol.Required("type"): "ladeplan/csv", vol.Optional("car"): str})
@callback
def ws_csv(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    ctrl = _controller(hass)
    if ctrl is None:
        connection.send_error(msg["id"], "not_loaded", "Ladeplan er ikke sat op")
        return
    connection.send_result(msg["id"], {"csv": ctrl.history_csv(msg.get("car"))})


@websocket_api.websocket_command({vol.Required("type"): "ladeplan/prices"})
@callback
def ws_prices(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    ctrl = _controller(hass)
    if ctrl is None:
        connection.send_error(msg["id"], "not_loaded", "Ladeplan er ikke sat op")
        return
    connection.send_result(msg["id"], ctrl.day_prices())
