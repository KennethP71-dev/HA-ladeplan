"""Statistik over opladninger – ingen Home Assistant-afhængigheder."""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any


def _d(value: str) -> datetime:
    return datetime.fromisoformat(value)


def period_bounds(now: datetime) -> dict[str, tuple[datetime, datetime]]:
    """Start/slut for denne uge, sidste uge, denne måned, sidste måned (+ perioden før)."""
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    week = midnight - timedelta(days=midnight.weekday())
    month = midnight.replace(day=1)
    prev_month = (month - timedelta(days=1)).replace(day=1)
    prev2_month = (prev_month - timedelta(days=1)).replace(day=1)
    return {
        "week": (week, week + timedelta(days=7)),
        "last_week": (week - timedelta(days=7), week),
        "before_last_week": (week - timedelta(days=14), week - timedelta(days=7)),
        "month": (month, _next_month(month)),
        "last_month": (prev_month, month),
        "before_last_month": (prev2_month, prev_month),
    }


def _next_month(d: datetime) -> datetime:
    return (d.replace(day=28) + timedelta(days=4)).replace(day=1)


def odometer_km(odo: dict[str, Any], start: datetime, end: datetime) -> float | None:
    """Kørte km i [start, end) ud fra kilometertal pr. dag ([første, sidste] aflæsning)."""
    if not odo:
        return None
    days = sorted((d, v if isinstance(v, list) else [v, v]) for d, v in odo.items())
    start_day = start.date().isoformat()
    end_day = (end - timedelta(seconds=1)).date().isoformat()
    before = [v for d, v in days if d < start_day]
    inside = [v for d, v in days if start_day <= d <= end_day]
    if not inside:
        return None
    first = before[-1][1] if before else inside[0][0]
    km = inside[-1][1] - first
    return round(km, 1) if km >= 0 else None


def summarize(sessions: list[dict[str, Any]], start: datetime, end: datetime,
              odo: dict[str, float] | None = None) -> dict[str, Any]:
    """Totaler for opladninger, der startede i [start, end)."""
    chosen = [s for s in sessions if start <= _d(s["start"]) < end]
    kwh = sum(s.get("kwh", 0.0) for s in chosen)
    cost = sum(s.get("cost", 0.0) for s in chosen)
    saved = sum(s.get("saved") or 0.0 for s in chosen)
    km = odometer_km(odo or {}, start, end)
    out: dict[str, Any] = {
        "kwh": round(kwh, 2),
        "cost": round(cost, 2),
        "avg": round(cost / kwh, 3) if kwh > 0.05 else None,
        "count": len(chosen),
        "saved": round(saved, 2),
        "km": km,
        "kwh_100": None,
        "kr_100": None,
        "away_hint": False,
    }
    if km and km >= 20 and kwh > 0:
        out["kwh_100"] = round(kwh / km * 100, 1)
        out["kr_100"] = round(cost / km * 100, 1)
        # Under ~10 kWh/100 km er urealistisk for en elbil: der er ladet ude
        out["away_hint"] = out["kwh_100"] < 10
    return out


def trend(cur: dict[str, Any], prev: dict[str, Any]) -> dict[str, Any]:
    """Ændring i procent mod perioden før (None når der ikke er noget at sammenligne med)."""
    def pct(a: float | None, b: float | None) -> float | None:
        if a is None or b is None or b == 0:
            return None
        return round((a - b) / b * 100)

    return {
        "kwh": pct(cur["kwh"], prev["kwh"]),
        "cost": pct(cur["cost"], prev["cost"]),
        "avg": round(cur["avg"] - prev["avg"], 2) if cur["avg"] is not None and prev["avg"] is not None else None,
        "km": pct(cur["km"], prev["km"]),
    }


def monthly(sessions: list[dict[str, Any]], now: datetime, months: int = 12) -> list[dict[str, Any]]:
    """kWh og kr pr. måned, ældste først."""
    month = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    starts = [month]
    for _ in range(months - 1):
        starts.insert(0, (starts[0] - timedelta(days=1)).replace(day=1))
    out = []
    for s in starts:
        e = _next_month(s)
        chosen = [x for x in sessions if s <= _d(x["start"]) < e]
        out.append({
            "month": s.date().isoformat()[:7],
            "kwh": round(sum(x.get("kwh", 0.0) for x in chosen), 1),
            "cost": round(sum(x.get("cost", 0.0) for x in chosen), 1),
        })
    return out


def car_stats(sessions: list[dict[str, Any]], odo: dict[str, float], now: datetime) -> dict[str, Any]:
    b = period_bounds(now)
    s = {k: summarize(sessions, *v, odo) for k, v in b.items()}
    return {
        "periods": {
            "week": {**s["week"], "trend": trend(s["week"], s["last_week"]), "vs": "sidste uge"},
            "last_week": {**s["last_week"], "trend": trend(s["last_week"], s["before_last_week"]), "vs": "ugen før"},
            "month": {**s["month"], "trend": trend(s["month"], s["last_month"]), "vs": "sidste måned"},
            "last_month": {**s["last_month"], "trend": trend(s["last_month"], s["before_last_month"]), "vs": "måneden før"},
        },
        "monthly": monthly(sessions, now),
    }


def immediate_cost(prices: list[tuple[datetime, float]], start: datetime, kwh: float, kw: float) -> float | None:
    """Hvad ladningen ville have kostet, hvis den var startet med det samme ved tilslutning."""
    if kwh <= 0 or kw <= 0 or not prices:
        return None
    remaining_h = kwh / kw
    cost, t = 0.0, start
    for slot_start, price in sorted(prices):
        slot_end = slot_start + timedelta(minutes=15)
        if slot_end <= t:
            continue
        use = min((slot_end - max(t, slot_start)).total_seconds() / 3600, remaining_h)
        cost += use * kw * price
        remaining_h -= use
        t = slot_end
        if remaining_h <= 1e-6:
            return round(cost, 2)
    return None  # priserne rakte ikke langt nok


def csv_rows(sessions: list[dict[str, Any]], names: dict[str, str]) -> str:
    head = "bil;start;slut;kwh;kr;kr_pr_kwh;max_kw;faser;batteri_start;batteri_slut;tilstand;sparet_kr"
    rows = [head]
    for s in sorted(sessions, key=lambda x: x["start"]):
        def n(v: Any, digits: int = 2) -> str:
            return "" if v is None else f"{v:.{digits}f}".replace(".", ",")
        avg = s["cost"] / s["kwh"] if s.get("kwh") else None
        rows.append(";".join([
            names.get(s["car"], s["car"]), s["start"], s.get("end") or "",
            n(s.get("kwh")), n(s.get("cost")), n(avg, 3), n(s.get("peak_kw")),
            str(s.get("phases") or ""), n(s.get("soc_start"), 0), n(s.get("soc_end"), 0),
            s.get("mode") or "", n(s.get("saved")),
        ]))
    return "\n".join(rows) + "\n"


def today_key(now: datetime) -> str:
    return date(now.year, now.month, now.day).isoformat()
