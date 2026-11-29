"""Ren planlægningslogik for Ladeplan – ingen Home Assistant-afhængigheder."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, time, timedelta


@dataclass
class Slot:
    """En prisperiode."""

    start: datetime
    end: datetime
    price: float
    forecast: bool = False

    @property
    def hours(self) -> float:
        return (self.end - self.start).total_seconds() / 3600


@dataclass
class Plan:
    """Resultatet af en planlægning."""

    deadline: datetime
    target: int
    source: str  # "hverdag", "weekend" eller "engang"
    energy_kwh: float = 0.0  # fra nettet, inkl. tab
    hours: float = 0.0
    segments: list[tuple[datetime, datetime]] = field(default_factory=list)
    cost: float = 0.0
    cost_now: float = 0.0
    full: bool = False
    waiting: bool = False
    cannot_reach: bool = False
    preliminary: bool = False  # bygger på prognose eller mangler priser frem til deadline
    known_until: datetime | None = None

    @property
    def savings(self) -> float:
        return max(0.0, self.cost_now - self.cost)

    def charging_at(self, now: datetime) -> bool:
        return any(s <= now < e for s, e in self.segments)

    @property
    def start(self) -> datetime | None:
        return self.segments[0][0] if self.segments else None

    @property
    def end(self) -> datetime | None:
        return self.segments[-1][1] if self.segments else None


def parse_hhmm(value: str) -> time:
    hh, mm = value.split(":")[:2]
    return time(int(hh), int(mm))


def next_deadline(now: datetime, rules: dict, once: dict) -> tuple[datetime, int, str]:
    """Find næste tidspunkt bilen skal være klar, og målet for det."""
    if once.get("active"):
        at = once.get("at")
        if isinstance(at, str):
            at = datetime.fromisoformat(at)
        if isinstance(at, datetime) and at > now:
            return at, int(once["target"]), "engang"
        t = parse_hhmm(once["time"])
        dt = now.replace(hour=t.hour, minute=t.minute, second=0, microsecond=0)
        if dt <= now:
            dt += timedelta(days=1)
        return dt, int(once["target"]), "engang"

    for add in range(0, 8):
        day = now + timedelta(days=add)
        key = "weekend" if day.weekday() >= 5 else "hverdag"
        rule = rules[key]
        t = parse_hhmm(rule["time"])
        dt = day.replace(hour=t.hour, minute=t.minute, second=0, microsecond=0)
        if dt > now:
            return dt, int(rule["target"]), key
    raise ValueError("Ingen deadline fundet")


def build_plan(
    now: datetime,
    slots: list[Slot],
    soc: float,
    target: int,
    deadline: datetime,
    source: str,
    capacity: float,
    power: float,
    efficiency: float,
) -> Plan:
    """Vælg de billigste perioder frem til deadline."""
    plan = Plan(deadline=deadline, target=target, source=source)

    battery_kwh = max(0.0, capacity * (target - soc) / 100)
    if battery_kwh <= 0.05:
        plan.full = True
        return plan

    plan.energy_kwh = battery_kwh / (efficiency / 100)
    plan.hours = plan.energy_kwh / power

    # Klip perioderne til vinduet [nu, deadline]
    window: list[Slot] = []
    for s in slots:
        start = max(s.start, now)
        end = min(s.end, deadline)
        if end > start:
            window.append(Slot(start, end, s.price, s.forecast))
    window.sort(key=lambda s: s.start)

    if not window:
        plan.waiting = True
        return plan

    plan.known_until = window[-1].end
    plan.preliminary = plan.known_until < deadline or any(s.forecast for s in window)

    available = sum(s.hours for s in window)
    need = plan.hours
    # Kan ikke nås: hele vinduet bruges. Er det kun fordi priserne ikke er kendt
    # endnu, er planen blot foreløbig og bliver udvidet, når priserne kommer.
    plan.cannot_reach = available < need - 1e-6 and not plan.preliminary

    # Mangler der priser frem til deadline, lades kun den del, der ikke kan
    # nås i den ukendte periode. Resten planlægges, når priserne kommer.
    unknown_h = max(0.0, (deadline - plan.known_until).total_seconds() / 3600)
    plan_hours = need
    if unknown_h > 0:
        plan_hours = max(0.0, need - unknown_h)
        if plan_hours <= 1e-6:
            plan.waiting = True
            return plan

    # Billigste perioder først; ved lige pris den tidligste
    chosen: list[tuple[datetime, datetime, float]] = []
    remaining = plan_hours
    for s in sorted(window, key=lambda s: (s.price, s.start)):
        if remaining <= 1e-6:
            break
        use = min(s.hours, remaining)
        chosen.append((s.start, s.start + timedelta(hours=use), s.price))
        remaining -= use

    plan.cost = sum((e - st).total_seconds() / 3600 * power * p for st, e, p in chosen)

    # Sammenlign med at lade fra nu af
    remaining = plan_hours
    for s in window:
        if remaining <= 1e-6:
            break
        use = min(s.hours, remaining)
        plan.cost_now += use * power * s.price
        remaining -= use

    # Slå tilstødende segmenter sammen
    merged: list[list[datetime]] = []
    for st, e, _ in sorted(chosen):
        if merged and abs((st - merged[-1][1]).total_seconds()) < 1:
            merged[-1][1] = e
        else:
            merged.append([st, e])
    plan.segments = [(a, b) for a, b in merged]
    return plan
