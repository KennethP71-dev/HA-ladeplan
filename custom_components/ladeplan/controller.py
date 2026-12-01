"""Ladeplanens hjerne: holder tilstand, planlægger og styrer laderen."""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta
import logging
import secrets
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
    CONF_NET_ENTITY,
    CONF_VIEW_ENERGY,
    CONF_VIEW_NAME,
    CONF_VIEW_POWER,
    CHOOSE_CAR_MINUTES,
    NOTIFY_ACTION_PREFIX,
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
    VERSION,
    LOAD_BANDS,
    LOAD_LABELS,
    N1_TARIFF,
    WINTER_MONTHS,
)
from .planner import Plan, Slot, build_plan, next_deadline
from .stats import car_stats, csv_rows, immediate_cost, today_key
from .monta import MontaClient, MontaError, describe_charge, find_charge_point_id, find_credentials

# Forsøg på at læse ladningen hos Monta efter tilslutning (sekunder efter kablet)
IDENTIFY_DELAYS = (8, 20, 40)

HISTORY_KEY = "ladeplan.history"
HISTORY_DAYS = 730  # opladninger gemmes i 2 år
RESUME_MINUTES = 15  # sættes kablet i igen inden for så lang tid, fortsætter opladningen

_LOGGER = logging.getLogger(__name__)

DEFAULT_RULES: dict[str, Any] = {
    day: {"active": True, "time": "07:00" if i < 5 else "10:00", "target": 80}
    for i, day in enumerate(DAYS)
}
DEFAULT_ONCE: dict[str, Any] = {"active": False, "time": "06:00", "target": 100, "at": None}


def new_car(name: str, capacity: float = DEFAULT_CAPACITY, power: float = DEFAULT_POWER) -> dict[str, Any]:
    """En bilprofil: batteri, ladeeffekt, batteriniveau og egen ugeplan."""
    return {
        "name": name,
        "capacity": float(capacity),
        "power": float(power),
        "soc": 50.0,  # aktuelt estimat i %
        "soc_base": 50.0,  # sidst indtastet / startpunkt for estimat
        "meter_base": None,  # energimåler (kWh) da soc_base blev sat
        "soc_set_at": None,
        "soc_source": "manuel",  # "manuel" (skyder) eller "bil" (sensor)
        "soc_sensor": None,
        "limit_sensor": None,
        "odometer_sensor": None,
        "stats": True,  # med i statistikken
        "rules": deepcopy(DEFAULT_RULES),
        "once": deepcopy(DEFAULT_ONCE),
    }


DEFAULT_STATE: dict[str, Any] = {
    "mode": MODE_SMART,
    "manual_start": None,
    "cars": {},
    "default_car": None,
    "active_car": None,  # bilen ved laderen (eller sidst sat i)
    "car_confirmed": False,  # er det bekræftet, hvilken bil der er sat i
    "choose_until": None,  # standardbilen vælges automatisk herefter
    "needs_soc": False,  # bilen er sat i, men batteri % er ikke angivet endnu
    "view_day": None,  # {"date", "start"} til dagens kWh på visningsladeren
    "session": None,  # opladningen i gang (fra kablet sættes i, til det tages ud)
    "auth_map": {},  # Montas godkendelse (bil-id / RFID) -> bil, lært af brugerens valg
    "monta_last": None,  # hvordan Monta godkendte seneste ladning
    "recognized": None,  # nøglen, hvis bilen blev genkendt automatisk ved tilslutning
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
    """Én styret lader, flere biler – og evt. en lader, der kun vises."""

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
        self._car_unsub = None
        self.history_store: Store = Store(hass, 1, HISTORY_KEY)
        self.history: dict[str, Any] = {"sessions": [], "odo": {}, "rev": 0}
        self._monta: MontaClient | None = None
        self._monta_cp: int | None = None
        self._identify_task = None

    # ---------- konfiguration ----------
    @property
    def cfg(self) -> dict[str, Any]:
        return {**self.entry.data, **self.entry.options}

    @property
    def car_id(self) -> str:
        cars = self.state["cars"]
        cid = self.state.get("active_car")
        if cid in cars:
            return cid
        cid = self.state.get("default_car")
        return cid if cid in cars else next(iter(cars))

    @property
    def car(self) -> dict[str, Any]:
        """Bilen ved laderen – den der planlægges for."""
        return self.state["cars"][self.car_id]

    def _car(self, cid: str | None) -> dict[str, Any]:
        return self.state["cars"].get(cid or "", self.car)

    @property
    def capacity(self) -> float:
        return float(self.car["capacity"])

    @property
    def power(self) -> float:
        return float(self.car["power"])

    @property
    def efficiency(self) -> float:
        return float(self.cfg.get(CONF_EFFICIENCY, DEFAULT_EFFICIENCY))

    # ---------- livscyklus ----------
    async def async_start(self) -> None:
        stored = await self.store.async_load()
        self.state = _migrate_state(stored or {}, self.cfg)
        hist = await self.history_store.async_load()
        if hist:
            self.history.update(hist)

        cfg = self.cfg
        watch = list(cfg.get(CONF_PRICE_ENTITIES, []))
        if cfg.get(CONF_FORECAST_ENTITY):
            watch.append(cfg[CONF_FORECAST_ENTITY])
        if self._net_entity():
            watch.append(self._net_entity())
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
        power_watch = list(cfg.get(CONF_POWER_SENSORS) or []) + list(cfg.get(CONF_VIEW_POWER) or [])
        if power_watch:
            self._unsubs.append(
                async_track_state_change_event(self.hass, power_watch, self._on_power)
            )
        self._watch_car_sensors()
        for cid in self.state["cars"]:
            self._apply_car_soc(cid)
        self._unsubs.append(
            self.hass.bus.async_listen("mobile_app_notification_action", self._on_notify_action)
        )
        self._unsubs.append(
            async_track_time_interval(self.hass, self._on_tick, timedelta(minutes=1))
        )
        self._load_prices()
        await self.async_refresh()

    async def async_stop(self) -> None:
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        if self._car_unsub:
            self._car_unsub()
            self._car_unsub = None
        await self.store.async_save(self.state)
        await self.history_store.async_save(self.history)

    def _watch_car_sensors(self) -> None:
        """Lyt på bilernes batteri-sensorer (kan ændres fra panelet)."""
        if self._car_unsub:
            self._car_unsub()
            self._car_unsub = None
        entities = {c["soc_sensor"] for c in self.state["cars"].values() if c.get("soc_sensor")}
        if entities:
            self._car_unsub = async_track_state_change_event(
                self.hass, list(entities), self._on_car_soc
            )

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
            # Indtil andet er valgt, antages det at være standardbilen
            self.state["active_car"] = self.state["default_car"]
            single = len(self.state["cars"]) == 1
            self.state["car_confirmed"] = single
            self.state["choose_until"] = (
                None if single
                else (dt_util.now() + timedelta(minutes=CHOOSE_CAR_MINUTES)).isoformat()
            )
            self._start_session(self.car_id)
            self._session_begin()
            self.state["recognized"] = None
            if self._monta_client() and len(self.state["cars"]) > 1:
                if self._identify_task:
                    self._identify_task.cancel()
                self._identify_task = self.hass.async_create_task(self._identify(dt_util.now()))
            else:
                self.hass.async_create_task(self._notify_plugged())
        elif was_plugged and not plugged_now:
            if self._identify_task:
                self._identify_task.cancel()
                self._identify_task = None
            self._session_finish()
            self.state["needs_soc"] = False
            self.state["car_confirmed"] = False
            self.state["choose_until"] = None
            self._cancel_pending_start("Kablet blev taget ud.")
            if self.state["mode"] == MODE_NOW:
                self.state["mode"] = MODE_SMART
            self.state["manual_start"] = None
        self.hass.async_create_task(self.async_refresh(save=True))

    @callback
    def _on_energy(self, _event: Event) -> None:
        self._session_meter()
        if self._update_soc_estimate():
            self.hass.async_create_task(self.async_refresh())

    @callback
    def _on_power(self, _event: Event) -> None:
        now = dt_util.now()
        if self._last_live_push and (now - self._last_live_push).total_seconds() < LIVE_THROTTLE_S:
            return
        self._last_live_push = now
        sess = self.state.get("session")
        live = self.live()
        if sess and live and live["charging"]:
            sess["peak_kw"] = max(sess.get("peak_kw") or 0, live["kw"])
            if live.get("active_phases"):
                sess["phases"] = max(sess.get("phases") or 0, live["active_phases"])
        self._check_command()
        async_dispatcher_send(self.hass, SIGNAL_UPDATE)

    def live(self) -> dict[str, Any] | None:
        """Aktuel effekt på den styrede lader."""
        return self._power(self.cfg.get(CONF_POWER_SENSORS) or [])

    def view(self) -> dict[str, Any] | None:
        """Laderen der kun vises: effekt nu og kWh i dag."""
        cfg = self.cfg
        if not cfg.get(CONF_VIEW_POWER) and not cfg.get(CONF_VIEW_ENERGY):
            return None
        today_kwh = None
        meter = _num(self.hass.states.get(cfg.get(CONF_VIEW_ENERGY) or ""))
        if meter is not None:
            day = dt_util.now().date().isoformat()
            vd = self.state.get("view_day") or {}
            if vd.get("date") != day or meter < vd.get("start", meter):
                vd = {"date": day, "start": meter}
                self.state["view_day"] = vd
            today_kwh = round(meter - vd["start"], 2)
        return {
            "name": cfg.get(CONF_VIEW_NAME) or "Lader 2",
            "live": self._power(cfg.get(CONF_VIEW_POWER) or []),
            "today_kwh": today_kwh,
        }

    def _power(self, entities: list[str]) -> dict[str, Any] | None:
        """Effekt i alt og pr. fase ud fra effekt-sensorer."""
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
        entity = event.data.get("entity_id")
        changed = False
        for cid, car in self.state["cars"].items():
            if car.get("soc_sensor") == entity and self._apply_car_soc(cid):
                changed = True
        if changed:
            self.hass.async_create_task(self.async_refresh(save=True))

    def _apply_car_soc(self, cid: str) -> bool:
        """Brug bilens batteriniveau, hvis det er nyere end det sidst angivne."""
        car = self.state["cars"][cid]
        state = self.hass.states.get(car.get("soc_sensor") or "")
        value = _num(state)
        if value is None or state is None:
            return False
        reported = dt_util.as_local(state.last_updated)
        if (dt_util.now() - reported).total_seconds() > SOC_FRESH_HOURS * 3600:
            return False
        manual = _parse_dt(car.get("soc_set_at"))
        if manual and manual >= reported:
            return False  # skyderen er sat efter bilens seneste melding
        car.update(
            soc=round(max(0.0, min(100.0, value)), 1),
            soc_base=max(0.0, min(100.0, value)),
            meter_base=self._meter() if cid == self.car_id else None,
            soc_set_at=reported.isoformat(),
            soc_source="bil",
        )
        if cid == self.car_id:
            self.state["needs_soc"] = False
        return True

    def _car_soc_fresh(self, cid: str) -> bool:
        car = self.state["cars"][cid]
        state = self.hass.states.get(car.get("soc_sensor") or "")
        if _num(state) is None:
            return False
        age = (dt_util.now() - state.last_updated).total_seconds()
        return age <= SOC_FRESH_HOURS * 3600

    def _source_name(self, entity_id: str | None) -> str | None:
        """Navnet på det, der leverer bilens batteriniveau (integration eller enhed)."""
        if not entity_id:
            return None
        from homeassistant.helpers import entity_registry as er  # noqa: PLC0415

        from homeassistant.loader import async_get_loaded_integration  # noqa: PLC0415

        entry = er.async_get(self.hass).async_get(entity_id)
        if entry and entry.platform:
            try:
                return async_get_loaded_integration(self.hass, entry.platform).name
            except Exception:  # noqa: BLE001 – ikke indlæst endnu
                return entry.platform
        state = self.hass.states.get(entity_id)
        return state.name if state else entity_id

    def _car_limit(self, cid: str) -> float | None:
        entity = self.state["cars"][cid].get("limit_sensor")
        return _num(self.hass.states.get(entity)) if entity else None

    def _start_session(self, cid: str) -> None:
        """En bil er (valgt som) sat i: nulstil energiestimatet og spørg om batteri."""
        car = self.state["cars"][cid]
        self._apply_car_soc(cid)
        car["soc_base"] = car["soc"]
        car["meter_base"] = self._meter()
        self.state["needs_soc"] = self.plugged and not self._car_soc_fresh(cid)

    async def async_select_car(self, cid: str) -> None:
        if cid not in self.state["cars"]:
            raise ValueError("Ukendt bil")
        changed = cid != self.state.get("active_car")
        self._learn_auth(cid)
        self.state["active_car"] = cid
        self.state["car_confirmed"] = True
        sess = self.state.get("session")
        if sess and sess["car"] != cid:
            sess["car"] = cid
            if sess["kwh"] < 0.5:
                sess["soc_start"] = self.state["cars"][cid]["soc"]
        self.state["choose_until"] = None
        if changed or self.state["needs_soc"]:
            self._start_session(cid)
        await self.async_refresh(save=True)

    @callback
    def _on_notify_action(self, event: Event) -> None:
        action = str(event.data.get("action", ""))
        if action.startswith(NOTIFY_ACTION_PREFIX):
            cid = action[len(NOTIFY_ACTION_PREFIX):]
            if cid in self.state["cars"]:
                self.hass.async_create_task(self.async_select_car(cid))

    async def _on_tick(self, _now: datetime) -> None:
        until = _parse_dt(self.state.get("choose_until"))
        if until and dt_util.now() >= until and not self.state["car_confirmed"]:
            self.state["car_confirmed"] = True  # ingen svar – standardbilen bruges
            self.state["choose_until"] = None
        self._update_soc_estimate()
        self._session_meter()
        self._record_odometers()
        sess = self.state.get("session")
        live = self.live()
        if sess and ((live and live["charging"]) or self._charger_on()):
            if self.state["mode"] not in sess["modes"]:
                sess["modes"].append(self.state["mode"])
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
        # Én kilde pr. dag: den prissensor med den fineste opløsning (flest perioder) vinder,
        # så kvarterpriser (Strømligning) aldrig blandes med timepriser (fx Energi Data Service).
        # Ved lige mange vinder den første i listen. Prognoser bruges kun på dage uden rigtige priser.
        kept: list[Slot] = []
        self._price_sources: dict[str, set[str]] = {}
        by_day: dict[str, list[tuple[int, int, str, list[Slot]]]] = {}
        for order, entity_id in enumerate(cfg.get(CONF_PRICE_ENTITIES, [])):
            per_day: dict[str, list[Slot]] = {}
            for s in self._read_slots(entity_id, False):
                per_day.setdefault(s.start.date().isoformat(), []).append(s)
            for day, items in per_day.items():
                by_day.setdefault(day, []).append((-len(items), order, entity_id, items))
        for day, options in by_day.items():
            _, _, entity_id, items = sorted(options, key=lambda o: (o[0], o[1]))[0]
            kept.extend(items)
            self._price_sources[day] = {entity_id}
        if cfg.get(CONF_FORECAST_ENTITY):
            for s in self._read_slots(cfg[CONF_FORECAST_ENTITY], True):
                day = s.start.date().isoformat()
                if day not in by_day:
                    kept.append(s)
                    self._price_sources.setdefault(day, set()).add(cfg[CONF_FORECAST_ENTITY])
        self._slots = sorted(kept, key=lambda s: s.start)
        # Nettarif pr. kvarter (kendes typisk kun for i dag – samme tid på døgnet bruges i morgen)
        self._net = {}
        self._net_tod = {}
        if self._net_entity():
            for s in self._read_slots(self._net_entity(), False):
                self._net[s.start] = s.price
                self._net_tod[(s.start.hour, s.start.minute)] = s.price
        self.price_rev = getattr(self, "price_rev", 0) + 1

    def _net_entity(self) -> str | None:
        entity = self.cfg.get(CONF_NET_ENTITY)
        if entity:
            return entity
        guess = "sensor.stromligning_distribution_vat"
        return guess if self.hass.states.get(guess) else None

    def day_prices(self) -> dict[str, Any]:
        """Alle kendte priser for i dag og i morgen, med nettarif, til prisgrafen."""
        now = dt_util.now()
        today = now.date()
        days = []
        for add, label in ((0, "I dag"), (1, "I morgen")):
            day = today + timedelta(days=add)
            rows = []
            for s in self._slots:
                if s.start.date() != day:
                    continue
                band = _load_band(s.start)
                net = self._net.get(s.start)
                if net is None and self._is_n1():
                    season = "winter" if s.start.month in WINTER_MONTHS else "summer"
                    net = N1_TARIFF[season][band]
                if net is None:
                    net = self._net_tod.get((s.start.hour, s.start.minute))
                rows.append([s.start.isoformat(), round(s.price, 4),
                             None if net is None else round(net, 4), s.forecast, band])
            src = sorted(getattr(self, "_price_sources", {}).get(day.isoformat(), set()))
            names = []
            for e in src:
                st = self.hass.states.get(e)
                names.append(st.name if st else e)
            days.append({"date": day.isoformat(), "label": label, "slots": rows, "sources": names})
        return {"days": days, "rev": self.price_rev, "bands": LOAD_LABELS}

    def _is_n1(self) -> bool:
        owner = self.hass.states.get("sensor.stromligning_net_owner")
        return bool(owner and owner.state.upper().startswith("N1"))

    def _meter(self) -> float | None:
        entity = self.cfg.get(CONF_ENERGY_SENSOR)
        return _num(self.hass.states.get(entity)) if entity else None

    def _update_soc_estimate(self) -> bool:
        meter = self._meter()
        if meter is None:
            return False
        car = self.car
        base = car.get("meter_base")
        if base is None or meter < base:  # første gang eller måleren er nulstillet
            car["meter_base"] = meter
            car["soc_base"] = car["soc"]
            return False
        if not self.plugged:
            return False  # strøm uden bil ved laderen tælles ikke med
        added = (meter - base) * self.efficiency / 100 / self.capacity * 100
        new_soc = min(100.0, car["soc_base"] + added)
        if abs(new_soc - car["soc"]) >= 0.1:
            car["soc"] = round(new_soc, 1)
            return True
        return False

    # ---------- genkendelse via Monta ----------
    def _monta_client(self) -> MontaClient | None:
        if self._monta is None:
            creds = find_credentials(self.hass, self.cfg.get(CONF_CHARGER_SWITCH))
            if creds:
                self._monta = MontaClient(self.hass, *creds)
        return self._monta

    async def _identify(self, plugged_at: datetime) -> None:
        """Se hos Monta, hvordan ladningen blev godkendt – og vælg bilen, hvis den er kendt."""
        import asyncio  # noqa: PLC0415

        client = self._monta_client()
        found = None
        waited = 0
        try:
            if self._monta_cp is None:
                self._monta_cp = find_charge_point_id(
                    self.hass, self.cfg.get(CONF_CHARGER_SWITCH)
                ) or await client.first_charge_point()
            for delay in IDENTIFY_DELAYS:
                await asyncio.sleep(delay - waited)
                waited = delay
                charge = await client.latest_charge(self._monta_cp)
                if not charge:
                    continue
                created = _parse_dt(charge.get("createdAt"))
                if created and created < plugged_at - timedelta(minutes=3):
                    continue  # en gammel ladning – ny er ikke oprettet endnu
                found = describe_charge(charge)
                break
        except asyncio.CancelledError:
            raise
        except (MontaError, Exception) as err:  # noqa: BLE001
            _LOGGER.info("Ladeplan: kunne ikke læse ladningen hos Monta: %s", err)
        finally:
            self._identify_task = None

        if found:
            found["at"] = dt_util.now().isoformat()
            self.state["monta_last"] = found
            cid = self.state["auth_map"].get(found["key"]) if found.get("key") else None
            if cid in self.state["cars"] and self.plugged:
                _LOGGER.info("Ladeplan: Monta genkendte %s", self.state["cars"][cid]["name"])
                self.state["recognized"] = found["key"]
                await self.async_select_car(cid)
                self._apply_monta_soc(found)
                if self.state["needs_soc"]:
                    await self._notify_plugged()
                return
            if self.state["car_confirmed"] and self.plugged:
                self._learn_auth(self.car_id)  # brugeren valgte bilen, mens vi ventede på Monta
            self._apply_monta_soc(found)
        if self.plugged and not self.state["car_confirmed"]:
            await self._notify_plugged()
        async_dispatcher_send(self.hass, SIGNAL_UPDATE)

    def _apply_monta_soc(self, found: dict[str, Any]) -> None:
        soc = found.get("soc")
        if soc is None or self._car_soc_fresh(self.car_id):
            return
        car = self.car
        car.update(soc=round(soc, 1), soc_base=soc, meter_base=self._meter(),
                   soc_set_at=dt_util.now().isoformat(), soc_source="monta")
        self.state["needs_soc"] = False

    def _learn_auth(self, cid: str) -> None:
        """Brugeren har valgt bilen: husk Montas bil-id/RFID for denne ladning."""
        last = self.state.get("monta_last")
        if not last or not last.get("key") or not self.plugged:
            return
        sess = self.state.get("session")
        if not sess or (_parse_dt(last.get("at")) or dt_util.now()) < (_parse_dt(sess["start"]) or dt_util.now()):
            return  # Montas svar hører til en tidligere tilslutning
        if self.state["auth_map"].get(last["key"]) != cid:
            self.state["auth_map"][last["key"]] = cid
            _LOGGER.info("Ladeplan: husker %s som %s", last["key"], self.state["cars"][cid]["name"])

    # ---------- opladninger og statistik ----------
    def _price_at(self, when: datetime) -> float | None:
        for s in self._slots:
            if s.start <= when < s.end:
                return s.price
        return None

    def _session_begin(self) -> None:
        now = dt_util.now()
        sessions = self.history["sessions"]
        last = sessions[-1] if sessions else None
        if (
            last and last.get("end") and last["car"] == self.car_id
            and (now - _parse_dt(last["end"])).total_seconds() < RESUME_MINUTES * 60
        ):
            # Kablet var kun taget ud kort – fortsæt den samme opladning
            sessions.pop()
            last.pop("end", None)
            last.update(
                meter_last=self._meter(),
                modes=[m for m in [last.get("mode_key")] if m],
                prices=[],
                slots={k: [kw, p] for k, kw, p in last.get("slots", [])},
            )
            self.state["session"] = last
            self._history_changed()
            return
        self.state["session"] = {
            "id": f"{now.strftime('%Y%m%d%H%M%S')}-{secrets.token_hex(2)}",
            "car": self.car_id,
            "start": now.isoformat(),
            "meter_last": self._meter(),
            "kwh": 0.0,
            "cost": 0.0,
            "slots": {},
            "peak_kw": None,
            "phases": None,
            "soc_start": self.car["soc"],
            "modes": [],
            "prices": [
                [s.start.isoformat(), s.price]
                for s in self._slots
                if s.end > now and s.start < now + timedelta(hours=24)
            ],
        }
        self.hass.async_create_task(self.store.async_save(self.state))

    def _session_meter(self) -> None:
        sess = self.state.get("session")
        meter = self._meter()
        if not sess or meter is None:
            return
        last = sess.get("meter_last")
        sess["meter_last"] = meter
        if last is None:
            return
        delta = meter - last
        if delta <= 0 or delta > 60:  # nulstillet måler eller urimeligt spring
            return
        now = dt_util.now()
        price = self._price_at(now)
        if price is None:
            price = sess.get("last_price") or 0.0
        sess["last_price"] = price
        key = now.replace(minute=now.minute // 15 * 15, second=0, microsecond=0).isoformat()
        slot = sess["slots"].setdefault(key, [0.0, price])
        slot[0] = round(slot[0] + delta, 4)
        slot[1] = price
        sess["kwh"] = round(sess["kwh"] + delta, 4)
        sess["cost"] = round(sess["cost"] + delta * price, 4)
        self.store.async_delay_save(lambda: self.state, 30)

    def _session_finish(self) -> None:
        self._session_meter()
        sess = self.state.get("session")
        self.state["session"] = None
        if not sess or sess["kwh"] < 0.1:
            return
        car = self.state["cars"].get(sess["car"])
        kw = sess.get("peak_kw") or (car["power"] if car else self.power)
        prices = [(_parse_dt(s), p) for s, p in sess.get("prices") or []]
        start = _parse_dt(sess["start"])
        imm = immediate_cost(prices, start, sess["kwh"], kw) if prices else None
        record = {
            "id": sess["id"],
            "car": sess["car"],
            "start": sess["start"],
            "end": dt_util.now().isoformat(),
            "kwh": round(sess["kwh"], 3),
            "cost": round(sess["cost"], 2),
            "peak_kw": round(sess["peak_kw"], 2) if sess.get("peak_kw") else None,
            "phases": sess.get("phases"),
            "soc_start": sess.get("soc_start"),
            "soc_end": car["soc"] if car else None,
            "mode": "Lad nu" if MODE_NOW in sess.get("modes", []) else "Smart",
            "mode_key": MODE_NOW if MODE_NOW in sess.get("modes", []) else MODE_SMART,
            "saved": round(imm - sess["cost"], 2) if imm is not None and imm > sess["cost"] else (0.0 if imm is not None else None),
            "slots": sorted([k, round(v[0], 3), v[1]] for k, v in sess["slots"].items()),
        }
        self.history["sessions"].append(record)
        cutoff = dt_util.now() - timedelta(days=HISTORY_DAYS)
        self.history["sessions"] = [s for s in self.history["sessions"] if _parse_dt(s["start"]) >= cutoff]
        self._history_changed()

    def _history_changed(self) -> None:
        self.history["rev"] = self.history.get("rev", 0) + 1
        self.history_store.async_delay_save(lambda: self.history, 5)
        self.hass.async_create_task(self.store.async_save(self.state))

    def _record_odometers(self) -> None:
        day = today_key(dt_util.now())
        odo = self.history.setdefault("odo", {})
        changed = False
        for cid, car in self.state["cars"].items():
            value = _num(self.hass.states.get(car.get("odometer_sensor") or ""))
            if value is None or value <= 0:
                continue
            days = odo.setdefault(cid, {})
            cur = days.get(day)
            if not isinstance(cur, list):
                days[day] = [value, value]
                changed = True
            elif cur[1] != value:
                cur[1] = value
                changed = True
        if changed:
            self.history_store.async_delay_save(lambda: self.history, 60)

    def history_for(self, cid: str) -> dict[str, Any]:
        car = self.state["cars"].get(cid)
        if car is None:
            raise ValueError("Ukendt bil")
        sessions = [s for s in self.history["sessions"] if s["car"] == cid]
        now = dt_util.now()
        sess = self.state.get("session")
        current = None
        if sess and sess["car"] == cid:
            current = {"start": sess["start"], "kwh": round(sess["kwh"], 2), "cost": round(sess["cost"], 2)}
        return {
            "car": cid,
            "stats": car_stats(sessions, self.history.get("odo", {}).get(cid, {}), now),
            "sessions": sorted(sessions, key=lambda s: s["start"], reverse=True)[:60],
            "current": current,
            "has_odometer": bool(car.get("odometer_sensor")),
            "rev": self.history.get("rev", 0),
        }

    def history_csv(self, cid: str | None) -> str:
        names = {k: v["name"] for k, v in self.state["cars"].items()}
        sessions = [s for s in self.history["sessions"] if cid is None or s["car"] == cid]
        return csv_rows(sessions, names)

    async def async_history_edit(self, sid: str, car: str | None, delete: bool) -> None:
        sessions = self.history["sessions"]
        for i, s in enumerate(sessions):
            if s["id"] == sid:
                if delete:
                    sessions.pop(i)
                elif car in self.state["cars"]:
                    s["car"] = car
                self._history_changed()
                async_dispatcher_send(self.hass, SIGNAL_UPDATE)
                return
        raise ValueError("Ukendt opladning")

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
        car = self.car
        once = car["once"]
        if once["active"]:
            at = _parse_dt(once.get("at"))
            if at is None:
                found = next_deadline(now, car["rules"], once)
                if found:
                    once["at"] = found[0].isoformat()
                    save = True
            elif at <= now:
                # Engangsladningen er overstået – tilbage til de faste regler
                once["active"] = False
                once["at"] = None
                save = True
        found = next_deadline(now, car["rules"], once)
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
            car["soc"],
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
        cars = self.state["cars"]
        car = self.car
        if len(cars) > 1:
            title = "En bil er sat i"
            message = (
                f"Hvilken bil lader? Ellers bruges {car['name']} "
                f"om {CHOOSE_CAR_MINUTES} min."
            )
        elif self.state["needs_soc"]:
            title = f"{car['name']} er sat i"
            message = f"Hvor meget strøm er der på? Sidst kendt: {round(car['soc'])} %."
        else:
            return
        data: dict[str, Any] = {"url": "/ladeplan", "clickAction": "/ladeplan"}
        if len(cars) > 1:
            data["actions"] = [
                {"action": f"{NOTIFY_ACTION_PREFIX}{cid}", "title": c["name"]}
                for cid, c in list(cars.items())[:6]
            ]
        try:
            await self.hass.services.async_call(
                domain, name, {"title": title, "message": message, "data": data}, blocking=False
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
        cars = self.state["cars"]
        target = cars.get(data.get("car") or "", self.car)
        if "soc" in data:
            soc = max(0.0, min(100.0, float(data["soc"])))
            target.update(
                soc=soc,
                soc_base=soc,
                meter_base=self._meter() if target is self.car else None,
                soc_set_at=dt_util.now().isoformat(),
                soc_source="manuel",
            )
            if target is self.car:
                self.state["needs_soc"] = False
        for key in DAYS:
            if key in data.get("rules", {}):
                target["rules"][key].update(_clean_rule(data["rules"][key]))
        if "once" in data:
            once = data["once"]
            if "active" in once:
                target["once"]["active"] = bool(once["active"])
            target["once"].update(_clean_rule(once))
            target["once"]["at"] = None  # beregnes forfra ved næste refresh

        sensors_changed = False
        if "car_settings" in data:
            s = data["car_settings"]
            car = cars.get(s.get("id") or "")
            if car is None:
                raise ValueError("Ukendt bil")
            if s.get("name"):
                car["name"] = str(s["name"]).strip()[:30]
            if s.get("capacity"):
                car["capacity"] = max(5.0, min(200.0, float(s["capacity"])))
            if s.get("power"):
                car["power"] = max(1.0, min(22.0, float(s["power"])))
            if "stats" in s:
                car["stats"] = bool(s["stats"])
            if "odometer_sensor" in s:
                car["odometer_sensor"] = (str(s["odometer_sensor"]).strip() or None) if s["odometer_sensor"] else None
            for key in ("soc_sensor", "limit_sensor"):
                if key in s:
                    car[key] = (str(s[key]).strip() or None) if s[key] else None
                    sensors_changed = True
        if "add_car" in data:
            s = data["add_car"]
            cid = f"bil_{secrets.token_hex(3)}"
            cars[cid] = new_car(
                str(s.get("name") or f"Bil {len(cars) + 1}").strip()[:30],
                float(s.get("capacity") or DEFAULT_CAPACITY),
                float(s.get("power") or DEFAULT_POWER),
            )
        if "delete_car" in data:
            cid = data["delete_car"]
            if cid in cars and len(cars) > 1:
                del cars[cid]
                first = next(iter(cars))
                if self.state["default_car"] == cid:
                    self.state["default_car"] = first
                if self.state["active_car"] == cid:
                    self.state["active_car"] = self.state["default_car"]
                sensors_changed = True
        if data.get("forget_auth"):
            self.state["auth_map"].pop(data["forget_auth"], None)
        if "delete_car" in data:
            self.state["auth_map"] = {k: v for k, v in self.state["auth_map"].items() if v in cars}
        if data.get("default_car") in cars:
            self.state["default_car"] = data["default_car"]
        if sensors_changed:
            self._watch_car_sensors()
            for cid in cars:
                self._apply_car_soc(cid)
        if data.get("select_car"):
            await self.async_select_car(data["select_car"])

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
            "active_car": self.car_id,
            "default_car": self.state["default_car"],
            "car_confirmed": self.state["car_confirmed"],
            "choose_until": self.state.get("choose_until"),
            "cars": [
                {
                    "id": cid,
                    "name": c["name"],
                    "capacity": c["capacity"],
                    "power": c["power"],
                    "soc": c["soc"],
                    "soc_set_at": c["soc_set_at"],
                    "soc_source": c.get("soc_source", "manuel"),
                    "soc_base": c.get("soc_base"),
                    "soc_source_name": self._source_name(c.get("soc_sensor")),
                    "odometer_sensor": c.get("odometer_sensor"),
                    "auth_keys": [k for k, v in self.state["auth_map"].items() if v == cid],
                    "stats": c.get("stats", True),
                    "soc_sensor": c.get("soc_sensor"),
                    "limit_sensor": c.get("limit_sensor"),
                    "car_limit": self._car_limit(cid),
                    "rules": c["rules"],
                    "once": c["once"],
                }
                for cid, c in self.state["cars"].items()
            ],
            "soc": self.car["soc"],
            "soc_set_at": self.car["soc_set_at"],
            "soc_source": self.car.get("soc_source", "manuel"),
            "manual_start": self.state.get("manual_start"),
            "car_limit": self._car_limit(self.car_id),
            "live": self.live(),
            "view": self.view(),
            "command": self.command,
            "needs_soc": self.state["needs_soc"],
            "rules": self.car["rules"],
            "once": self.car["once"],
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
            "version": VERSION,
            "history_rev": self.history.get("rev", 0),
            "price_rev": getattr(self, "price_rev", 0),
            "monta": {
                "enabled": self._monta_client() is not None,
                "last": self.state.get("monta_last"),
                "recognized": self.state.get("recognized"),
                "identifying": self._identify_task is not None,
            },
            "session": None if not self.state.get("session") else {
                "car": self.state["session"]["car"],
                "start": self.state["session"]["start"],
                "kwh": round(self.state["session"]["kwh"], 2),
                "cost": round(self.state["session"]["cost"], 2),
            },
        }


def _migrate_state(stored: dict[str, Any], cfg: dict[str, Any]) -> dict[str, Any]:
    """Indlæs gemt tilstand – og flyt en gammel enkelt-bil-opsætning ind som første bil."""
    state = deepcopy(DEFAULT_STATE)
    for key in DEFAULT_STATE:
        if key in stored:
            state[key] = stored[key]
    cars: dict[str, Any] = {}
    for cid, c in (stored.get("cars") or {}).items():
        car = new_car(c.get("name") or cid)
        car.update({k: v for k, v in c.items() if k in car})
        car["rules"] = _migrate_rules(c.get("rules", {}))
        car["once"] = {**DEFAULT_ONCE, **c.get("once", {})}
        cars[cid] = car
    if not cars:
        car = new_car(
            "Bil 1",
            cfg.get(CONF_CAPACITY, DEFAULT_CAPACITY),
            cfg.get(CONF_POWER, DEFAULT_POWER),
        )
        for key in ("soc", "soc_base", "meter_base", "soc_set_at", "soc_source"):
            if key in stored:
                car[key] = stored[key]
        car["rules"] = _migrate_rules(stored.get("rules", {}))
        car["once"] = {**DEFAULT_ONCE, **stored.get("once", {})}
        car["soc_sensor"] = cfg.get(CONF_SOC_SENSOR)
        car["limit_sensor"] = cfg.get(CONF_LIMIT_SENSOR)
        cars["bil_1"] = car
    state["cars"] = cars
    if state.get("default_car") not in cars:
        state["default_car"] = next(iter(cars))
    if state.get("active_car") not in cars:
        state["active_car"] = state["default_car"]
    return state


def _migrate_rules(stored: dict[str, Any]) -> dict[str, Any]:
    """Byg en regel pr. ugedag – også fra den gamle hverdag/weekend-opdeling."""
    rules = deepcopy(DEFAULT_RULES)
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


def _load_band(when: datetime) -> str:
    for start, end, name in LOAD_BANDS:
        if start <= when.hour < end:
            return name
    return "høj"
