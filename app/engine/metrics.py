"""Production metrics: output, defects, energy intensity, utilization, OEE, engine-hour forecast."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Optional

from ..config import industry_benchmark
from ..models import Enterprise, Node


@dataclass
class DayAgg:
    date: str
    output: float = 0.0
    defect: float = 0.0
    plan: float = 0.0
    input_qty: float = 0.0
    energy: float = 0.0
    idle_h: float = 0.0
    downtime_h: float = 0.0
    run_h: float = 0.0
    motohours: Optional[float] = None
    notes: list[str] = field(default_factory=list)


@dataclass
class LogStats:
    has_log: bool
    node_level: bool
    days: list[str]
    output_node: Optional[str]
    output_total: float
    defect_total: float
    stage_output_total: float
    plan_total: float
    input_total: float
    energy_total: float
    idle_total: float
    downtime_total: float
    per_day: list[DayAgg]
    per_node: dict[str, dict]
    has_defect: bool
    has_energy: bool

    @property
    def n_days(self) -> int:
        return len(self.days)

    @property
    def defect_rate(self) -> Optional[float]:
        if not self.has_defect:
            return None
        denom = self.stage_output_total if self.node_level else self.output_total
        return self.defect_total / denom if denom else None


def log_stats(ent: Enterprise) -> LogStats:
    log = ent.log
    node_level = any(r.node_id for r in log)
    output_node = None
    if node_level:
        in_log = {r.node_id for r in log if r.fact is not None}
        chain_order = [n.id for n in ent.nodes if n.id in in_log]
        output_node = chain_order[-1] if chain_order else next(iter(in_log), None)
    days_map: dict[str, DayAgg] = {}
    per_node: dict[str, dict] = {}
    for r in log:
        d = days_map.setdefault(r.date, DayAgg(r.date))
        is_output = (not node_level) or r.node_id == output_node
        if is_output and r.fact is not None:
            d.output += r.fact
            d.plan += r.plan or 0.0
            d.input_qty += r.input_qty or 0.0
        d.defect += r.defect or 0.0
        d.energy += r.energy_kwh or 0.0
        d.idle_h += r.idle_h or 0.0
        if r.motohours is not None:
            d.motohours = r.motohours
        if r.note and r.note.lower() not in ("штатный режим", "штатно"):
            d.notes.append(r.note)
        if node_level and r.node_id:
            pn = per_node.setdefault(r.node_id, {"output": 0.0, "defect": 0.0, "run_h": 0.0, "downtime_h": 0.0,
                                                 "energy": 0.0, "days": set(), "notes": []})
            pn["output"] += r.fact or 0.0
            pn["defect"] += r.defect or 0.0
            pn["run_h"] += r.run_h or 0.0
            pn["downtime_h"] += r.downtime_h or 0.0
            pn["energy"] += r.energy_kwh or 0.0
            pn["days"].add(r.date)
            if r.note and r.note.lower() not in ("штатно", "штатный режим"):
                pn["notes"].append(f"{r.date}: {r.note} ({r.downtime_h or 0:g} ч)")
        if r.downtime_h and ((not node_level) or r.node_id == output_node):
            d.downtime_h += r.downtime_h
        if r.run_h and ((not node_level) or r.node_id == output_node):
            d.run_h += r.run_h
    per_day = [days_map[k] for k in sorted(days_map)]
    stage_total = sum(r.fact or 0.0 for r in log) if node_level else sum(d.output for d in per_day)
    return LogStats(
        has_log=bool(log), node_level=node_level, days=[d.date for d in per_day], output_node=output_node,
        output_total=sum(d.output for d in per_day), defect_total=sum(d.defect for d in per_day),
        stage_output_total=stage_total, plan_total=sum(d.plan for d in per_day),
        input_total=sum(d.input_qty for d in per_day), energy_total=sum(d.energy for d in per_day),
        idle_total=sum(d.idle_h for d in per_day), downtime_total=sum(d.downtime_h for d in per_day),
        per_day=per_day, per_node=per_node, has_defect=any(r.defect is not None for r in log),
        has_energy=any(r.energy_kwh is not None for r in log),
    )


def operating_hours(ent: Enterprise, shifts: Optional[int] = None) -> float:
    s = ent.schedule
    return (shifts or s.shifts_per_day) * s.shift_hours


def capacity_rate(ent: Enterprise) -> tuple[Optional[float], Optional[str]]:
    """Line capacity in product units per hour = slowest process node. Returns (rate, node_id)."""
    best, best_id = None, None
    for n in ent.nodes:
        if n.kind == "process" and n.capacity_per_hour:
            rate = n.capacity_per_hour / (n.units_per_product or 1.0)
            if best is None or rate < best:
                best, best_id = rate, n.id
    return best, best_id


def energy_intensity(ent: Enterprise, st: LogStats) -> Optional[dict]:
    if not st.has_energy:
        return None
    bench = industry_benchmark(ent.industry)
    per_input = ent.industry == "flour_mill" and st.input_total > 0
    denom = st.input_total if per_input else st.output_total
    if not denom:
        return None
    key = next((k for k in bench if k.startswith("specific_energy")), None)
    value = st.energy_total / denom
    unit = f"кВт·ч/{'т зерна' if per_input else ent.product.unit}"
    out = {"value": value, "unit": unit, "kwh_total": st.energy_total, "denominator": denom,
           "basis": "на тонну зерна" if per_input else "на единицу выпуска (факт)",
           "benchmark": bench.get(key) if key else None}
    if out["benchmark"]:
        out["deviation_pct"] = (value / out["benchmark"] - 1) * 100
    return out


def _next_working_day(d: date, n: int) -> date:
    while n > 0:
        d += timedelta(days=1)
        if d.weekday() < 5:
            n -= 1
    return d


def motohours_forecast(ent: Enterprise, st: LogStats, node: Node) -> Optional[dict]:
    if node.motohours is None or not node.maintenance_interval_h:
        return None
    moto_series = [d.motohours for d in st.per_day if d.motohours is not None]
    if len(moto_series) >= 2:
        per_day = (moto_series[-1] - moto_series[0]) / (len(moto_series) - 1)
        source = "по журналу моточасов"
    else:
        per_day = operating_hours(ent)
        source = "по графику смен"
    interval = node.maintenance_interval_h
    since = node.motohours % interval if node.motohours > interval else node.motohours
    remaining = interval - since
    days_left = remaining / per_day if per_day > 0 else None
    last = date.fromisoformat(st.days[-1]) if st.days else date.today()
    due = _next_working_day(last, max(1, int(-(-days_left // 1)))) if days_left is not None else None
    diag = node.diagnostic_at_h
    if remaining <= max(per_day, 20) or (diag and since >= diag):
        status = "critical"
    elif remaining <= 100:
        status = "warning"
    else:
        status = "ok"
    return {"node_id": node.id, "motohours": node.motohours, "interval": interval, "remaining_h": remaining,
            "hours_per_day": per_day, "days_left": days_left, "due_date": due.isoformat() if due else None,
            "diagnostic_at_h": diag, "status": status, "source": source}


def node_metrics(ent: Enterprise, st: LogStats) -> list[dict]:
    op_h = operating_hours(ent)
    out_per_day = st.output_total / st.n_days if st.n_days else (ent.product.nominal_output_per_day or 0.0)
    rows = []
    for idx, n in enumerate(ent.nodes, start=1):
        row: dict = {"id": n.id, "index": idx, "name": n.name, "kind": n.kind, "mode": n.mode,
                     "utilization": None, "utilization_basis": None}
        if n.kind == "batch" and n.cycle_hours and n.cycles_per_day:
            busy = n.cycles_per_day * n.cycle_hours + n.idle_preheat_h_per_day
            row["utilization"] = busy / 24.0
            row["utilization_basis"] = (f"{n.cycles_per_day:g} цикла × {n.cycle_hours:g} ч + "
                                        f"{n.idle_preheat_h_per_day:g} ч прогрева из 24 ч")
        elif st.node_level and n.id in st.per_node:
            pn = st.per_node[n.id]
            total = pn["run_h"] + pn["downtime_h"]
            if total:
                row["utilization"] = pn["run_h"] / total
                row["utilization_basis"] = f"{pn['run_h']:g} ч работы из {total:g} ч (журнал)"
            nd = len(pn["days"]) or 1
            row["output_per_day"] = pn["output"] / nd
            row["downtime_per_day"] = pn["downtime_h"] / nd
            row["defect_rate"] = pn["defect"] / pn["output"] if pn["output"] else None
            row["energy_kwh"] = pn["energy"]
            row["downtime_notes"] = pn["notes"]
        elif n.capacity_per_hour and op_h and out_per_day:
            need = out_per_day * (n.units_per_product or 1.0) / op_h
            row["utilization"] = need / n.capacity_per_hour
            row["utilization_basis"] = (f"нужно {need:.1f} {n.capacity_unit or 'ед./ч'} при мощности "
                                        f"{n.capacity_per_hour:g} {n.capacity_unit}")
        fc = motohours_forecast(ent, st, n)
        if fc:
            row["motohours"] = fc
        rows.append(row)
    # bottleneck: the busiest process node; for section logs, the one with the lowest daily output
    if st.node_level:
        cands = [r for r in rows if r.get("output_per_day")]
        # with a single logged stage there is nothing to compare against
        bn = min(cands, key=lambda r: r["output_per_day"]) if len(cands) >= 2 else None
    else:
        cands = [r for r in rows if r["kind"] == "process" and r["utilization"] is not None]
        bn = max(cands, key=lambda r: r["utilization"], default=None)
    for r in rows:
        r["is_bottleneck"] = bn is not None and r["id"] == bn["id"]
    return rows


def oee(ent: Enterprise, st: LogStats, nodes: list[dict]) -> Optional[dict]:
    bench = industry_benchmark(ent.industry)
    target = bench.get("target_oee_pct")
    bn = next((r for r in nodes if r["is_bottleneck"]), None)
    if bn is None:
        return None
    node = ent.node(bn["id"])
    if st.node_level:
        pn = st.per_node.get(bn["id"])
        if not pn or not pn["output"]:
            return None
        avail = pn["run_h"] / (pn["run_h"] + pn["downtime_h"]) if (pn["run_h"] + pn["downtime_h"]) else None
        perf = pn["output"] / (node.capacity_per_hour * pn["run_h"]) if node and node.capacity_per_hour and pn["run_h"] else None
        qual = 1 - pn["defect"] / pn["output"]
        res = {"node_id": bn["id"], "availability": avail, "performance": perf, "quality": qual,
               "note": "Производительность узла оценена по лучшему дню журнала."}
    else:
        if not node or not node.capacity_per_hour or not st.output_total:
            return None
        rate = node.capacity_per_hour / (node.units_per_product or 1.0)

        def calc(days: list[DayAgg]) -> dict:
            planned = operating_hours(ent) * len(days)
            down = sum(d.downtime_h for d in days)
            out = sum(d.output for d in days)
            bad = sum(d.defect for d in days)
            a = (planned - down) / planned if planned else None
            p = out / (rate * (planned - down)) if planned - down > 0 else None
            q = 1 - bad / out if out else None
            return {"availability": a, "performance": p, "quality": q,
                    "oee": a * p * q if None not in (a, p, q) else None}

        res = {"node_id": bn["id"], **calc(st.per_day)}
        res["last_week"] = calc(st.per_day[-5:])
        res["series"] = [{"date": d.date, **calc([d])} for d in st.per_day]
        res["note"] = ("Простои в журнале не указаны — доступность принята 100%."
                       if st.downtime_total == 0 else "")
    a, p, q = res.get("availability"), res.get("performance"), res.get("quality")
    res["oee"] = a * p * q if None not in (a, p, q) else None
    res["target"] = target / 100 if target else None
    return res


def benchmark_rows(ent: Enterprise, st: LogStats, ei: Optional[dict], oee_res: Optional[dict]) -> list[dict]:
    bench = industry_benchmark(ent.industry)
    rows = []
    if st.has_defect and st.defect_rate is not None and (ent.product.defect_norm is not None):
        rows.append({"metric": "Доля брака (месяц)", "value": st.defect_rate * 100, "benchmark": ent.product.defect_norm * 100,
                     "unit": "%", "better": "lower"})
        last = st.per_day[-5:]
        out = sum(d.output for d in last)
        if out and not st.node_level:
            rows.append({"metric": "Доля брака (последние 5 дней)", "value": sum(d.defect for d in last) / out * 100,
                         "benchmark": ent.product.defect_norm * 100, "unit": "%", "better": "lower"})
    if ei and ei.get("benchmark"):
        rows.append({"metric": "Удельный расход ЭЭ", "value": ei["value"], "benchmark": ei["benchmark"],
                     "unit": ei["unit"], "better": "lower"})
    if oee_res and oee_res.get("oee") is not None and oee_res.get("target"):
        rows.append({"metric": "OEE узкого места", "value": oee_res["oee"] * 100, "benchmark": oee_res["target"] * 100,
                     "unit": "%", "better": "higher"})
    if "flour_yield_norm_pct" in bench and st.input_total:
        rows.append({"metric": "Выход муки", "value": st.output_total / st.input_total * 100,
                     "benchmark": bench["flour_yield_norm_pct"], "unit": "%", "better": "higher"})
    if ent.staff.avg_salary and bench.get("avg_monthly_salary_kzt"):
        rows.append({"metric": "Средний оклад", "value": ent.staff.avg_salary, "benchmark": bench["avg_monthly_salary_kzt"],
                     "unit": "₸/мес", "better": "neutral"})
    for r in rows:
        dev = (r["value"] / r["benchmark"] - 1) * 100 if r["benchmark"] else 0.0
        r["deviation_pct"] = dev
        if r["better"] == "lower":
            r["status"] = "bad" if dev > 5 else ("warn" if dev > 2 else "ok")
        elif r["better"] == "higher":
            r["status"] = "bad" if dev < -5 else ("warn" if dev < -2 else "ok")
        else:
            r["status"] = "ok"
    return rows
