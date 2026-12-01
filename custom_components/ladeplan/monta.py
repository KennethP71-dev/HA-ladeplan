"""Minimal adgang til Montas public API – kun det Ladeplan skal bruge til at genkende bilen."""
from __future__ import annotations

from datetime import datetime, timedelta
import logging
from typing import Any

import aiohttp

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.util import dt as dt_util

_LOGGER = logging.getLogger(__name__)

API = "https://public-api.monta.com/api/v1"
MONTA_DOMAIN = "monta"


class MontaError(Exception):
    """Fejl fra Monta."""


def find_credentials(hass: HomeAssistant, charger_entity: str | None) -> tuple[str, str] | None:
    """Brug klient-ID og hemmelighed fra Monta-integrationen, så de ikke skal tastes igen."""
    entries = hass.config_entries.async_entries(MONTA_DOMAIN)
    if charger_entity:
        reg = er.async_get(hass).async_get(charger_entity)
        if reg and reg.config_entry_id:
            entries = sorted(entries, key=lambda e: e.entry_id != reg.config_entry_id)
    for entry in entries:
        data = {**entry.data, **entry.options}
        cid = data.get("client_id") or next((v for k, v in data.items() if "client" in k and "id" in k), None)
        sec = data.get("client_secret") or next((v for k, v in data.items() if "secret" in k), None)
        if cid and sec:
            return str(cid), str(sec)
    return None


def find_charge_point_id(hass: HomeAssistant, charger_entity: str | None) -> int | None:
    """Ladepunktets id fra en af Monta-entiteterne på samme enhed (attributten chargePointId)."""
    if not charger_entity:
        return None
    ent_reg = er.async_get(hass)
    reg = ent_reg.async_get(charger_entity)
    if not reg or not reg.device_id:
        return None
    for entry in er.async_entries_for_device(ent_reg, reg.device_id):
        state = hass.states.get(entry.entity_id)
        if state and state.attributes.get("chargePointId"):
            try:
                return int(state.attributes["chargePointId"])
            except (TypeError, ValueError):
                continue
    device = dr.async_get(hass).async_get(reg.device_id)
    if device:
        for domain, ident in device.identifiers:
            if domain == MONTA_DOMAIN and str(ident).isdigit():
                return int(ident)
    return None


class MontaClient:
    def __init__(self, hass: HomeAssistant, client_id: str, secret: str) -> None:
        self._session = async_get_clientsession(hass)
        self._id = client_id
        self._secret = secret
        self._token: str | None = None
        self._expires: datetime | None = None

    async def _auth(self) -> str:
        if self._token and self._expires and dt_util.utcnow() < self._expires:
            return self._token
        async with self._session.post(
            f"{API}/auth/token",
            json={"clientId": self._id, "clientSecret": self._secret},
            timeout=aiohttp.ClientTimeout(total=15),
        ) as resp:
            if resp.status != 200:
                raise MontaError(f"login {resp.status}")
            body = await resp.json()
        self._token = body.get("accessToken")
        exp = dt_util.parse_datetime(body.get("accessTokenExpirationDate") or "")
        self._expires = (exp - timedelta(minutes=2)) if exp else dt_util.utcnow() + timedelta(minutes=30)
        if not self._token:
            raise MontaError("intet token")
        return self._token

    async def _get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        token = await self._auth()
        async with self._session.get(
            f"{API}{path}",
            params=params,
            headers={"Authorization": f"Bearer {token}"},
            timeout=aiohttp.ClientTimeout(total=15),
        ) as resp:
            if resp.status == 401:
                self._token = None
            if resp.status != 200:
                raise MontaError(f"{path} {resp.status}")
            return await resp.json()

    async def first_charge_point(self) -> int | None:
        body = await self._get("/charge-points", {"perPage": 5})
        items = body.get("data") if isinstance(body, dict) else body
        return int(items[0]["id"]) if items else None

    async def latest_charge(self, charge_point_id: int) -> dict[str, Any] | None:
        body = await self._get("/charges", {"chargePointId": charge_point_id, "perPage": 10})
        items = body.get("data") if isinstance(body, dict) else body
        if not items:
            return None
        return max(items, key=lambda c: c.get("createdAt") or "")


def describe_charge(charge: dict[str, Any]) -> dict[str, Any]:
    """Hvordan ladningen blev godkendt (og evt. bilens batteriniveau)."""
    auth = charge.get("chargeAuth") or {}
    a_type = auth.get("type")
    a_id = auth.get("id")
    vehicle = charge.get("vehicleId")
    if not a_type and vehicle:
        a_type, a_id = "vehicleId", vehicle
    soc = charge.get("soc")
    if isinstance(soc, dict):
        soc = soc.get("percentage", soc.get("value", soc.get("soc")))
    try:
        soc = float(soc) if soc is not None else None
    except (TypeError, ValueError):
        soc = None
    key = f"{a_type}:{a_id}" if a_type in ("vehicleId", "rfid") and a_id else None
    if not key and vehicle:
        key = f"vehicleId:{vehicle}"
    return {
        "type": a_type,
        "id": str(a_id) if a_id is not None else None,
        "vehicle_id": str(vehicle) if vehicle is not None else None,
        "key": key,
        "soc": soc,
        "created": charge.get("createdAt"),
        "charge_id": charge.get("id"),
    }
