"""Ladeplanens hjerne: holder tilstand, planlægger og styrer laderen."""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_ON, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import Event, HomeAssistant, State, callback
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import (
    async_track_state_change_event,
    async_track_time_interval,
)
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import (
    COMMAND_COOLDOWN_S,
    CONFIRM_TIMEOUT_S,
    FAIL_COOLDOWN_S,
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
    LIVE_THROTTLE_S,
    PHASE_ACTIVE_W,
    CONF_SOC_SENSOR,
    SOC_FRESH_HOURS,
    DEFAULT_CAPACITY,
    DEFAULT_EFFICIENCY,
    DEFAULT_POWER,
    MODE_NOW,
    MODE_OFF,
    MODE_SMART,
    MODES,
    SIGNAL_UPDATE,
    ST_CANNOT,
    ST_NORULE,
    DAYS,
    ST_CHARGING,
    ST_FULL,
    ST_NOW,
    ST_OFF,
    ST_PLANNED,
    ST_UNPLUGGED,
    ST_WAITING,
    STATUS_LABELS,
    STORAGE_KEY,
    STORAGE_VERSION,
)
from .planner import Plan, Slot, build_plan, next_deadline

_LOGGER = logging.getLogger(__name__)

DEFAULT_STATE: dict[str, Any] = {
    "mode": MODE_SMART,
    "soc": 50.0,  # aktuelt estimat i %
    "soc_base": 50.0,  # sidst indtastet / startpunkt for estimat
    "meter_base": None,  # energimåler (kWh) da soc_base blev sat
    "soc_set_at": None,
    "soc_source": "manuel",  # "manuel" (skyder) eller "bil" (sensor)
    "needs_soc": False,  # bilen er sat i, men batteri % er ikke angivet endnu
    "rules": {
        day: {"active": True, "time": "07:00" if i < 5 else "10:00", "target": 80}
        for i, day in enumerate(DAYS)
    },
    "once": {"active": False, "time": "06:00", "target": 100, "at": None},
}


def _parse_dt(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return dt_util.as_local(value)
    if isinstance(value, str):
        parsed = dt_util.parse_datetime(value)
        return dt_util.as_local(parsed) if parsed else None
    return None


def _num(state: State | None) -> float | None:
    if state is None or state.state in (STATE_UNKNOWN, STATE_UNAVAILABLE, ""):
        return None
    try:
        return float(state.state)
    except ValueError:
        return None


class LadeplanController:
    """Én bil, én lader."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self.store: Store = Store(hass, STORAGE_VERSION, STORAGE_KEY)
        self.state: dict[str, Any] = deepcopy(DEFAULT_STATE)
        self.plan: Plan | None = None
        self.status: str = ST_UNPLUGGED
        self._slots: list[Slot] = []
        self._unsubs: list = []
        self._last_command: tuple[bool, datetime] | None = None
        self._last_live_push: datetime | None = None
        # Seneste kommando til laderen og hvor langt den er nået (vises i panelet)
        self.command: dict[str, Any] | None = None
        self._fail_until: datetime | None = None

    # ---------- konfiguration ----------
    @property
    def cfg(self) -> dict[str, Any]:
        return {**self.entry.data, **self.entry.options}

    @property
    def capacity(self) -> float:
        return float(self.cfg.get(CONF_CAPACITY, DEFAULT_CAPACITY))

    @property
    def power(self) -> float:
        return float(self.cfg.get(CONF_POWER, DEFAULT_POWER))

    @property
    def efficiency(self) -> float:
        return float(self.cfg.get(CONF_EFFICIENCY, DEFAULT_EFFICIENCY))

    # ---------- livscyklus ----------
    async def async_start(self) -> None:
        stored = await self.store.async_load()
        if stored:
            merged = deepcopy(DEFAULT_STATE)
            merged.update(stored)
            merged["rules"] = _migrate_rules(stored.get("rules", {}))
            merged["once"] = {**DEFAULT_STATE["once"], **stored.get("once", {})}
            self.state = merged

        cfg = self.cfg
        watch = list(cfg.get(CONF_PRICE_ENTITIES, []))
        if cfg.get(CONF_FORECAST_ENTITY):
            watch.append(cfg[CONF_FORECAST_ENTITY])
        if watch:
            self._unsubs.append(
                async_track_state_change_event(self.hass, watch, self._on_prices)
            )
        if cfg.get(CONF_CHARGER_SWITCH):
            self._unsubs.append(
                async_track_state_change_event(
                    self.hass, [cfg[CONF_CHARGER_SWITCH]], self._on_charger
                )
            )
        if cfg.get(CONF_PLUGGED_SENSOR):
            self._unsubs.append(
                async_track_state_change_event(
                    self.hass, [cfg[CONF_PLUGGED_SENSOR]], self._on_plugged
                )
            )
        if cfg.get(CONF_ENERGY_SENSOR):
            self._unsubs.append(
                async_track_state_change_event(
                    self.hass, [cfg[CONF_ENERGY_SENSOR]], self._on_energy
                )
            )
        if cfg.get(CONF_POWER_SENSORS):
            self._unsubs.append(
                async_track_state_change_event(
                    self.hass, list(cfg[CONF_POWER_SENSORS]), self._on_power
                )
            )
        if cfg.get(CONF_SOC_SENSOR):
            self._unsubs.append(
                async_track_state_change_event(
                    self.hass, [cfg[CONF_SOC_SENSOR]], self._on_car_soc
                )
            )
            self._apply_car_soc(self.hass.states.get(cfg[CONF_SOC_SENSOR]))
        self._unsubs.append(
            async_track_time_interval(self.hass, self._on_tick, timedelta(minutes=1))
        )
        self._load_prices()
        await self.async_refresh()

    async def async_stop(self) -> None:
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        await self.store.async_save(self.state)

    # ---------- hændelser ----------
    @callback
    def _on_prices(self, _event: Event) -> None:
        self._load_prices()
        self.hass.async_create_task(self.async_refresh())

    @callback
    def _on_charger(self, event: Event) -> None:
        """Startes ladningen udefra (fx swipe i Monta-appen), respekteres det som 'Lad nu'."""
        new = event.data.get("new_state")
        old = event.data.get("old_state")
        if (
            new is not None and old is not None
            and old.state == STATE_ON and new.state != STATE_ON
            and self._cancel_pending_start("Monta stoppede, fordi der ikke blev tilsluttet en bil.")
        ):
            self.hass.async_create_task(self.async_refresh(save=True))
            return
        self._check_command()
        if new is None or old is None or new.state != STATE_ON or old.state == STATE_ON:
            return
        if old.state in (STATE_UNKNOWN, STATE_UNAVAILABLE):
            return  # genstart eller forbindelse tilbage – ikke en manuel start
        if self._last_command:
            last_on, at = self._last_command
            if last_on and (dt_util.now() - at).total_seconds() < 900:
                return  # det var Ladeplan selv
        if self.state["mode"] == MODE_SMART:
            _LOGGER.info("Ladeplan: ladning startet udefra – skifter til Lad nu")
            self.state["mode"] = MODE_NOW
            self.state["manual_start"] = dt_util.now().isoformat()
            self.hass.async_create_task(self.async_refresh(save=True))

    @callback
    def _on_plugged(self, event: Event) -> None:
        new = event.data.get("new_state")
        old = event.data.get("old_state")
        plugged_now = new is not None and new.state == STATE_ON
        was_plugged = old is not None and old.state == STATE_ON
        if plugged_now and not was_plugged:
            soc_state = self.hass.states.get(self.cfg.get(CONF_SOC_SENSOR) or "")
            self._apply_car_soc(soc_state)
            self.state["needs_soc"] = not self._car_soc_fresh()
            if self.state["needs_soc"]:
                self.hass.async_create_task(self._notify_plugged())
        elif was_plugged and not plugged_now:
            self.state["needs_soc"] = False
            self._cancel_pending_start("Kablet blev taget ud.")
            if self.state["mode"] == MODE_NOW:
                self.state["mode"] = MODE_SMART
            self.state["manual_start"] = None
        self.hass.async_create_task(self.async_refresh(save=True))

    @callback
    def _on_energy(self, _event: Event) -> None:
        if self._update_soc_estimate():
            self.hass.async_create_task(self.async_refresh())

    @callback
    def _on_power(self, _event: Event) -> None:
        now = dt_util.now()
        if self._last_live_push and (now - self._last_live_push).total_seconds() < LIVE_THROTTLE_S:
            return
        self._last_live_push = now
        self._check_command()
        async_dispatcher_send(self.hass, SIGNAL_UPDATE)

    def live(self) -> dict[str, Any] | None:
        """Aktuel effekt i alt og pr. fase ud fra effekt-sensorerne."""
        entities = self.cfg.get(CONF_POWER_SENSORS) or []
        if not entities:
            return None
        phases = []
        for i, entity in enumerate(entities):
            state = self.hass.states.get(entity)
            value = _num(state)
            if value is None:
                phases.append({"name": f"L{i + 1}", "kw": None})
                continue
            unit = (state.attributes.get("unit_of_measurement") or "W").lower()
            watt = value * 1000 if unit == "kw" else value
            phases.append({"name": f"L{i + 1}", "kw": round(max(0.0, watt) / 1000, 2)})
        known = [p["kw"] for p in phases if p["kw"] is not None]
        if not known:
            return None
        total = sum(known)
        active = sum(1 for kw in known if kw * 1000 >= PHASE_ACTIVE_W)
        return {
            "kw": round(total, 2),
            "phases": phases if len(entities) > 1 else [],
            "active_phases": active if len(entities) > 1 else None,
            "charging": total * 1000 >= PHASE_ACTIVE_W,
        }

    @callback
    def _on_car_soc(self, event: Event) -> None:
        if self._apply_car_soc(event.data.get("new_state")):
            self.hass.async_create_task(self.async_refresh(save=True))

    def _apply_car_soc(self, state: State | None) -> bool:
        """Brug bilens batteriniveau, hvis det er nyere end det sidst angivne."""
        value = _num(state)
        if value is None or state is None:
            return False
        reported = dt_util.as_local(state.last_updated)
        if (dt_util.now() - reported).total_seconds() > SOC_FRESH_HOURS * 3600:
            return False
        manual = _parse_dt(self.state.get("soc_set_at"))
        if self.state.get("soc_source") == "manuel" and manual and manual > reported:
            return False  # skyderen er sat efter bilens seneste melding
        self.state.update(
            soc=round(max(0.0, min(100.0, value)), 1),
            soc_base=max(0.0, min(100.0, value)),
            meter_base=self._meter(),
            soc_set_at=reported.isoformat(),
            soc_source="bil",
            needs_soc=False,
        )
        return True

    def _car_soc_fresh(self) -> bool:
        entity = self.cfg.get(CONF_SOC_SENSOR)
        state = self.hass.states.get(entity) if entity else None
        if _num(state) is None:
            return False
        age = (dt_util.now() - state.last_updated).total_seconds()
        return age <= SOC_FRESH_HOURS * 3600

    def _car_limit(self) -> float | None:
        entity = self.cfg.get(CONF_LIMIT_SENSOR)
        return _num(self.hass.states.get(entity)) if entity else None

    async def _on_tick(self, _now: datetime) -> None:
        self._update_soc_estimate()
        self._check_command()
        await self.async_refresh()

    # ---------- data ----------
    def _read_slots(self, entity_id: str, forecast: bool) -> list[Slot]:
        state = self.hass.states.get(entity_id)
        if state is None:
            return []
        attrs = state.attributes
        out: list[Slot] = []
        # Strømligning og lignende: prices = [{start, end, price}]
        for key in ("prices", "raw_today", "raw_tomorrow", "forecast"):
            for item in attrs.get(key) or []:
                if not isinstance(item, dict):
                    continue
                start = _parse_dt(item.get("start") or item.get("hour"))
                price = item.get("price", item.get("value"))
                if start is None or price is None:
                    continue
                end = _parse_dt(item.get("end")) or start + timedelta(hours=1)
                out.append(Slot(start, end, float(price), forecast))
        return out

    def _load_prices(self) -> None:
        cfg = self.cfg
        slots: dict[datetime, Slot] = {}
        if cfg.get(CONF_FORECAST_ENTITY):
            for s in self._read_slots(cfg[CONF_FORECAST_ENTITY], True):
                slots[s.start] = s
        for entity_id in cfg.get(CONF_PRICE_ENTITIES, []):
            for s in self._read_slots(entity_id, False):
                slots[s.start] = s  # rigtige priser overskriver prognoser
        self._slots = sorted(slots.values(), key=lambda s: s.start)

    def _meter(self) -> float | None:
        entity = self.cfg.get(CONF_ENERGY_SENSOR)
        return _num(self.hass.states.get(entity)) if entity else None

    def _update_soc_estimate(self) -> bool:
        meter = self._meter()
        if meter is None:
            return False
        base = self.state.get("meter_base")
        if base is None or meter < base:  # første gang eller måleren er nulstillet
            self.state["meter_base"] = meter
            self.state["soc_base"] = self.state["soc"]
            return False
        added = (meter - base) * self.efficiency / 100 / self.capacity * 100
        new_soc = min(100.0, self.state["soc_base"] + added)
        if abs(new_soc - self.state["soc"]) >= 0.1:
            self.state["soc"] = round(new_soc, 1)
            return True
        return False

    @property
    def plugged(self) -> bool:
        entity = self.cfg.get(CONF_PLUGGED_SENSOR)
        if not entity:
            return True
        state = self.hass.states.get(entity)
        return state is not None and state.state == STATE_ON

    # ---------- planlægning og styring ----------
    async def async_refresh(self, save: bool = False) -> None:
        now = dt_util.now()
        once = self.state["once"]
        if once["active"]:
            at = _parse_dt(once.get("at"))
            if at is None:
                found = next_deadline(now, self.state["rules"], once)
                if found:
                    once["at"] = found[0].isoformat()
                    save = True
            elif at <= now:
                # Engangsladningen er overstået – tilbage til de faste regler
                once["active"] = False
                once["at"] = None
                save = True
        found = next_deadline(now, self.state["rules"], once)
        if found is None:
            self.plan = None
            mode = self.state["mode"]
            if mode == MODE_NOW:
                self.status, want = ST_NOW, (True if self.plugged else None)
            elif mode == MODE_OFF:
                self.status, want = ST_OFF, (False if self.plugged else None)
            elif not self.plugged:
                self.status, want = ST_UNPLUGGED, None
            else:
                self.status, want = ST_NORULE, False
            if want is not None:
                await self._command(want)
            if save:
                await self.store.async_save(self.state)
            async_dispatcher_send(self.hass, SIGNAL_UPDATE)
            return
        deadline, target, source = found
        continuing = self.status == ST_CHARGING and self._charger_on()
        self.plan = build_plan(
            now,
            self._slots,
            self.state["soc"],
            target,
            deadline,
            source,
            self.capacity,
            self.power,
            self.efficiency,
            continuing=continuing,
        )

        mode = self.state["mode"]
        want: bool | None
        if mode == MODE_OFF:
            self.status, want = ST_OFF, (False if self.plugged else None)
        elif mode == MODE_NOW:
            self.status, want = ST_NOW, (True if self.plugged else None)
        elif not self.plugged:
            self.status, want = ST_UNPLUGGED, None
        elif self.plan.full:
            self.status, want = ST_FULL, False
        elif self.plan.charging_at(now):
            self.status, want = ST_CHARGING, True
        elif self.plan.waiting:
            self.status, want = ST_WAITING, False
        else:
            self.status = ST_CANNOT if self.plan.cannot_reach else ST_PLANNED
            want = False

        if want is not None:
            await self._command(want)
        if save:
            await self.store.async_save(self.state)
        async_dispatcher_send(self.hass, SIGNAL_UPDATE)

    def _charger_on(self) -> bool:
        state = self.hass.states.get(self.cfg.get(CONF_CHARGER_SWITCH) or "")
        return state is not None and state.state == STATE_ON

    def _set_command(self, phase: str, error: str | None = None) -> None:
        if self.command is None:
            return
        self.command.update(phase=phase, error=error, updated=dt_util.now().isoformat())
        async_dispatcher_send(self.hass, SIGNAL_UPDATE)

    async def _command(self, on: bool, force: bool = False, by_user: bool = False) -> None:
        """Send start/stop til laderen og følg med i, om den bliver udført.

        force: send selv om laderen ser ud til allerede at være i den tilstand
        eller Montas kabel-sensor ikke melder bilen (brugerens eget valg).
        """
        entity = self.cfg.get(CONF_CHARGER_SWITCH)
        if not entity:
            return
        state = self.hass.states.get(entity)
        if state is None or state.state == STATE_UNAVAILABLE:
            return
        is_on = state.state == STATE_ON
        now = dt_util.now()
        if not force:
            if is_on == on:
                return
            if self._fail_until and now < self._fail_until:
                return  # laderen afviste for nylig – vent før næste automatiske forsøg
            if self._last_command:
                last_on, at = self._last_command
                if last_on == on and (now - at).total_seconds() < COMMAND_COOLDOWN_S:
                    return  # venter på at laderen melder tilbage
        elif is_on == on and on:
            # Lader allerede – intet at sende, men vis det som bekræftet
            self.command = {
                "action": "start", "phase": "confirmed", "error": None, "by_user": by_user,
                "at": now.isoformat(), "updated": now.isoformat(),
            }
            async_dispatcher_send(self.hass, SIGNAL_UPDATE)
            return

        self._last_command = (on, now)
        self.command = {
            "action": "start" if on else "stop",
            "phase": "sending",
            "error": None,
            "by_user": by_user,
            "at": now.isoformat(),
            "updated": now.isoformat(),
        }
        async_dispatcher_send(self.hass, SIGNAL_UPDATE)
        _LOGGER.info("Ladeplan: %s lader (%s)", "starter" if on else "stopper", entity)
        try:
            await self.hass.services.async_call(
                "switch", "turn_on" if on else "turn_off", {"entity_id": entity}, blocking=True
            )
        except Exception as err:  # noqa: BLE001 – vi vil vise alle fejl i panelet
            self._fail_until = now + timedelta(seconds=FAIL_COOLDOWN_S)
            text = _explain_error(err, on)
            _LOGGER.warning("Ladeplan: laderen afviste %s: %s", "start" if on else "stop", text)
            self._set_command("failed", text)
            return
        self._fail_until = None
        self._set_command("sent")
        self._check_command()

    def _cancel_pending_start(self, reason: str) -> bool:
        """Afslut en ventende start, fx når kablet tages ud eller Monta giver op."""
        cmd = self.command
        if not cmd or cmd["action"] != "start" or cmd["phase"] not in ("sending", "sent"):
            return False
        if self.state["mode"] == MODE_NOW:
            self.state["mode"] = MODE_SMART
            self.state["manual_start"] = None
            reason += " Tilbage til Smart."
        self._set_command("cancelled", reason)
        return True

    def _check_command(self) -> None:
        """Bekræft eller giv op på en afsendt kommando."""
        cmd = self.command
        if not cmd or cmd["phase"] not in ("sending", "sent"):
            return
        if cmd["phase"] == "sending":
            return
        on = cmd["action"] == "start"
        live = self.live()
        if on:
            # Monta melder "on", allerede mens den venter på en bil – med
            # effektmåling regnes en start først som bekræftet, når der løber strøm.
            confirmed = live["charging"] if live else self._charger_on()
        else:
            confirmed = not self._charger_on() or (live is not None and not live["charging"])
        if confirmed:
            self._set_command("confirmed")
            return
        sent = _parse_dt(cmd["at"])
        if not sent or (dt_util.now() - sent).total_seconds() <= CONFIRM_TIMEOUT_S:
            return
        if on and self._cancel_pending_start("Ingen bil blev tilsluttet inden for 5 minutter."):
            # Tilbage til planen, så næste bil ikke starter med det samme.
            self.hass.async_create_task(self.async_refresh(save=True))
            return
        self._set_command(
            "timeout",
            "Laderen har ikke bekræftet efter 5 minutter. Tjek Monta-appen.",
        )

    async def _notify_plugged(self) -> None:
        service = (self.cfg.get(CONF_NOTIFY) or "").strip()
        if not service:
            return
        domain, _, name = service.partition(".")
        if not name:
            domain, name = "notify", domain
        try:
            await self.hass.services.async_call(
                domain,
                name,
                {
                    "title": "Bilen er sat i",
                    "message": f"Hvor meget strøm er der på? Sidst kendt: {round(self.state['soc'])} %.",
                    "data": {"url": "/ladeplan", "clickAction": "/ladeplan"},
                },
                blocking=False,
            )
        except Exception:  # noqa: BLE001
            _LOGGER.warning("Kunne ikke sende besked via %s", service)

    # ---------- opdateringer fra panelet ----------
    async def async_update(self, data: dict[str, Any]) -> None:
        mode_changed = False
        if "mode" in data and data["mode"] in MODES:
            mode_changed = data["mode"] != self.state["mode"]
            self.state["mode"] = data["mode"]
            self.state["manual_start"] = None
        if "soc" in data:
            soc = max(0.0, min(100.0, float(data["soc"])))
            self.state.update(
                soc=soc,
                soc_base=soc,
                meter_base=self._meter(),
                soc_set_at=dt_util.now().isoformat(),
                soc_source="manuel",
                needs_soc=False,
            )
        for key in DAYS:
            if key in data.get("rules", {}):
                self.state["rules"][key].update(_clean_rule(data["rules"][key]))
        if "once" in data:
            once = data["once"]
            if "active" in once:
                self.state["once"]["active"] = bool(once["active"])
            self.state["once"].update(_clean_rule(once))
            self.state["once"]["at"] = None  # beregnes forfra ved næste refresh

        # Brugerens eget valg udføres med det samme – også selv om Monta endnu
        # ikke melder kablet (fx en bil, der venter på godkendelse).
        mode = self.state["mode"]
        if data.get("retry") and self.command:
            await self._command(self.command["action"] == "start", force=True, by_user=True)
        elif mode_changed and mode == MODE_NOW:
            await self._command(True, force=True, by_user=True)
        elif mode_changed and mode == MODE_OFF and self._charger_on():
            await self._command(False, force=True, by_user=True)
        await self.async_refresh(save=True)

    # ---------- til panel og entiteter ----------
    def as_dict(self) -> dict[str, Any]:
        plan = self.plan
        now = dt_util.now()
        horizon_end = (plan.deadline if plan else now) + timedelta(hours=2)
        prices = [
            {"s": s.start.isoformat(), "p": round(s.price, 3), "f": s.forecast}
            for s in self._slots
            if s.end > now - timedelta(hours=1) and s.start < horizon_end
        ]
        charger = self.hass.states.get(self.cfg.get(CONF_CHARGER_SWITCH) or "")
        return {
            "status": self.status,
            "status_label": STATUS_LABELS.get(self.status, self.status),
            "plugged": self.plugged,
            "charger_on": charger is not None and charger.state == STATE_ON,
            "mode": self.state["mode"],
            "soc": self.state["soc"],
            "soc_set_at": self.state["soc_set_at"],
            "soc_source": self.state.get("soc_source", "manuel"),
            "manual_start": self.state.get("manual_start"),
            "has_soc_sensor": bool(self.cfg.get(CONF_SOC_SENSOR)),
            "car_limit": self._car_limit(),
            "live": self.live(),
            "command": self.command,
            "needs_soc": self.state["needs_soc"],
            "rules": self.state["rules"],
            "once": self.state["once"],
            "capacity": self.capacity,
            "power": self.power,
            "plan": None
            if plan is None
            else {
                "deadline": plan.deadline.isoformat(),
                "target": plan.target,
                "source": plan.source,
                "energy": round(plan.energy_kwh, 1),
                "hours": round(plan.hours, 2),
                "cost": round(plan.cost, 1),
                "savings": round(plan.savings, 1),
                "full": plan.full,
                "waiting": plan.waiting,
                "preliminary": plan.preliminary,
                "cannot_reach": plan.cannot_reach,
                "segments": [[a.isoformat(), b.isoformat()] for a, b in plan.segments],
            },
            "prices": prices,
            "now": now.isoformat(),
        }


def _migrate_rules(stored: dict[str, Any]) -> dict[str, Any]:
    """Byg en regel pr. ugedag – også fra den gamle hverdag/weekend-opdeling."""
    rules = deepcopy(DEFAULT_STATE["rules"])
    for i, day in enumerate(DAYS):
        old = stored.get("weekend" if i >= 5 else "hverdag")
        if old:
            rules[day].update(_clean_rule(old))
        if day in stored:
            rules[day].update(_clean_rule(stored[day]))
    return rules


def _clean_rule(rule: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if "active" in rule:
        out["active"] = bool(rule["active"])
    if "time" in rule:
        hh, mm = str(rule["time"]).split(":")[:2]
        out["time"] = f"{int(hh) % 24:02d}:{int(mm) % 60:02d}"
    if "target" in rule:
        out["target"] = max(10, min(100, int(rule["target"])))
    return out


def _explain_error(err: BaseException, on: bool) -> str:
    """Gør laderens fejl forståelig."""
    chain, seen = [], err
    while seen is not None and len(chain) < 6:
        chain.append(str(seen))
        seen = seen.__cause__ or seen.__context__
    text = " ".join(chain)
    if "412" in text:
        if on:
            return (
                "Monta afviste start (412). Laderen lader måske allerede, "
                "eller sessionen er afsluttet. Tag kablet ud og sæt det i igen, "
                "eller start i Monta-appen."
            )
        return "Monta afviste stop (412). Ladningen er måske allerede stoppet."
    if "401" in text or "403" in text:
        return "Monta afviste adgangen. Tjek klient-ID og hemmelighed i Monta-integrationen."
    if "timeout" in text.lower() or "TimeoutError" in text:
        return "Monta svarede ikke i tide. Prøv igen om lidt."
    return f"Laderen svarede med en fejl: {chain[-1] if chain else err}"
