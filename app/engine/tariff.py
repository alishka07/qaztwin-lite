"""Time-of-use tariff arithmetic: how many hours of a window fall into the day and night zones."""
from __future__ import annotations

from ..models import Schedule, Tariff


def _night_intervals(t: Tariff) -> list[tuple[float, float]]:
    ns, ne = t.night_start, t.night_end
    if ns == ne:
        return []
    out = []
    for k in (-1, 0, 1, 2):
        base = 24.0 * k
        out.append((base + ns, base + (24 + ne if ns > ne else ne)))
    return out


def zone_split(start: float, duration: float, t: Tariff) -> tuple[float, float]:
    """(day_hours, night_hours) of the window [start, start + duration)."""
    s = start % 24.0
    e = s + duration
    night = sum(max(0.0, min(e, b) - max(s, a)) for a, b in _night_intervals(t))
    return duration - night, night


def rates(t: Tariff) -> tuple[float, float]:
    day = t.day_rate or 0.0
    night = t.night_rate if t.night_rate is not None else day
    return day, night


def window_rate(start: float, duration: float, t: Tariff) -> float:
    """Average ₸/kWh for constant load over the window."""
    if duration <= 0:
        return 0.0
    day_h, night_h = zone_split(start, duration, t)
    d, n = rates(t)
    return (day_h * d + night_h * n) / duration


def window_cost(kw: float, start: float, duration: float, t: Tariff) -> float:
    return kw * duration * window_rate(start, duration, t)


def night_length(t: Tariff) -> float:
    return (t.night_end - t.night_start) % 24.0


def shift_windows(s: Schedule, shifts: int | None = None) -> list[tuple[float, float]]:
    n = shifts if shifts is not None else s.shifts_per_day
    return [((s.first_shift_start + i * s.shift_hours) % 24.0, s.shift_hours) for i in range(n)]


def shifts_rate(s: Schedule, t: Tariff, shifts: int | None = None) -> float:
    """Average ₸/kWh for a load spread evenly over the working shifts."""
    wins = shift_windows(s, shifts)
    total_h = sum(d for _, d in wins)
    if total_h == 0:
        return 0.0
    return sum(window_rate(a, d, t) * d for a, d in wins) / total_h


def preheat_windows(s: Schedule, idle_h_per_day: float, shifts: int | None = None) -> list[tuple[float, float]]:
    """Idle preheating happens right before each shift starts."""
    wins = shift_windows(s, shifts)
    if not wins or idle_h_per_day <= 0:
        return []
    per = idle_h_per_day / len(wins)
    return [((a - per) % 24.0, per) for a, _ in wins]


def preheat_rate(s: Schedule, t: Tariff, idle_h_per_day: float, shifts: int | None = None) -> float:
    wins = preheat_windows(s, idle_h_per_day, shifts)
    total = sum(d for _, d in wins)
    return sum(window_rate(a, d, t) * d for a, d in wins) / total if total else rates(t)[0]


def fmt_hour(h: float) -> str:
    h = h % 24.0
    hh = int(h)
    mm = int(round((h - hh) * 60))
    if mm == 60:
        hh, mm = (hh + 1) % 24, 0
    return f"{hh:02d}:{mm:02d}"
