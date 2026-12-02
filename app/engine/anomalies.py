"""Statistical anomaly detection on daily series of the log (robust z-score + benchmark breach).

Deterministic and explainable: every flag says which day, the value, the baseline and the rule.
"""
from __future__ import annotations

from statistics import median
from typing import Callable, Optional

from ..config import industry_benchmark
from ..models import Enterprise
from .metrics import LogStats


def _series(st: LogStats, fn: Callable) -> list[tuple[str, Optional[float]]]:
    return [(d.date, fn(d)) for d in st.per_day]


def _flags(values: list[tuple[str, Optional[float]]], higher_is_bad: bool, bench: Optional[float],
           bench_tol: float, scale: float = 1.0) -> list[tuple[str, float, float, str]]:
    xs = [v for _, v in values if v is not None]
    if len(xs) < 3:
        return []
    med = median(xs)
    mad = median([abs(x - med) for x in xs])
    out = []
    for day, v in values:
        if v is None:
            continue
        sign = 1 if higher_is_bad else -1
        rule = None
        if mad > 0:
            z = 0.6745 * (v - med) / mad
            if sign * z > 3.5:
                rule = f"robust z = {z:.1f}"
        elif med and sign * (v - med) / abs(med) > 0.15:
            rule = f"отклонение {((v - med) / abs(med)) * 100:+.0f}% от медианы"
        if rule is None and bench and sign * (v - bench) / bench > bench_tol:
            rule = f"хуже бенчмарка {bench * scale:g} на {abs(v / bench - 1) * 100:.1f}%"
        if rule:
            out.append((day, v, med, rule))
    return out


def _group(flags: list[tuple[str, float, float, str]], all_days: list[str]) -> list[list]:
    """Merge flags on consecutive log days into one episode."""
    pos = {d: i for i, d in enumerate(all_days)}
    groups: list[list] = []
    for f in flags:
        if groups and pos[f[0]] == pos[groups[-1][-1][0]] + 1:
            groups[-1].append(f)
        else:
            groups.append([f])
    return groups


def detect(ent: Enterprise, st: LogStats) -> list[dict]:
    if not st.has_log or st.n_days < 3:
        return []
    bench = industry_benchmark(ent.industry)
    unit = ent.product.unit
    specs = []
    if st.has_defect and not st.node_level:
        specs.append(("defect_rate", "Доля брака", "%", True, ent.product.defect_norm, 0.25,
                      lambda d: d.defect / d.output if d.output else None, 100.0))
    if st.has_energy:
        per_input = ent.industry == "flour_mill"
        key = next((k for k in bench if k.startswith("specific_energy")), None)
        specs.append(("kwh_per_unit", "Удельный расход ЭЭ", f"кВт·ч/{'т зерна' if per_input else unit}", True,
                      bench.get(key) if key else None, 0.05,
                      (lambda d: d.energy / d.input_qty if d.input_qty else None) if per_input else
                      (lambda d: d.energy / d.output if d.output else None), 1.0))
    if any(d.input_qty for d in st.per_day):
        norm = bench.get("flour_yield_norm_pct")
        specs.append(("yield", "Выход продукции", "%", False, norm / 100 if norm else None, 0.005,
                      lambda d: d.output / d.input_qty if d.input_qty else None, 100.0))
    specs.append(("output", "Выпуск", unit, False, None, 1.0, lambda d: d.output or None, 1.0))
    if any(d.idle_h for d in st.per_day):
        specs.append(("idle_h", "Холостой прогрев", "ч/сут", True, None, 1.0, lambda d: d.idle_h, 1.0))

    found = []
    for key, label, u, higher_bad, b, tol, fn, scale in specs:
        flags = _flags(_series(st, fn), higher_bad, b, tol, scale)
        for g in _group(flags, st.days):
            vals = [x[1] for x in g]
            notes = sorted({n for d in st.per_day if d.date in {x[0] for x in g} for n in d.notes})
            found.append({
                "metric": key, "label": label, "unit": u,
                "date_from": g[0][0], "date_to": g[-1][0], "days": len(g),
                "value": sum(vals) / len(vals) * scale, "baseline": g[0][2] * scale,
                "benchmark": b * scale if b else None, "rule": g[0][3], "notes": notes[:3],
            })
    # per-node anomalies for section logs (metal workshop)
    if st.node_level:
        norm = ent.product.defect_norm
        for r in ent.log:
            if norm and r.fact and r.defect is not None and r.defect / r.fact > norm * 1.5:
                node = ent.node(r.node_id)
                found.append({"metric": "defect_rate", "label": f"Брак: {node.name if node else r.node_id}",
                              "unit": "%", "date_from": r.date, "date_to": r.date, "days": 1,
                              "value": r.defect / r.fact * 100, "baseline": None, "benchmark": norm * 100,
                              "rule": f"выше нормы {norm * 100:g}% в 1.5+ раза", "notes": [r.note] if r.note else []})
    return found
