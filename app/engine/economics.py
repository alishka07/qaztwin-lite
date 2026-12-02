"""Unit economics and the What-If simulator. One model serves both: the baseline is simply
simulate() with parameters taken from the shift log.

Cost model (₸/month):
  materials  = produced × material cost per unit (defective units also consume materials)
  energy     = line energy per unit × produced × average shift tariff
             + unlogged process nodes: power × operating hours
             + cyclic nodes: cycles × kWh per cycle × tariff of the cycle's zone
             + idle preheating: hours × power × tariff before the shifts
  payroll    = payroll × shifts / base shifts (one crew per shift)
  other      = other fixed costs (amortisation, overheads); calibrated from the planned unit cost
               when the profile does not give them
"""
from __future__ import annotations

import math
from typing import Optional

from ..models import Enterprise
from .metrics import LogStats, capacity_rate, operating_hours
from .tariff import night_length, preheat_rate, rates, shifts_rate, window_rate

PARAM_KEYS = ("price", "material_cost", "volume", "shifts", "downtime_h", "defect_rate", "night_cycles",
              "idle_preheat", "tariff_day")


def missing_inputs(ent: Enterprise) -> list[str]:
    miss = []
    if ent.product.price is None:
        miss.append("product.price")
    if ent.product.material_cost is None:
        miss.append("product.material_cost")
    if ent.tariff.day_rate is None:
        miss.append("tariff.day_rate")
    if ent.staff.payroll_total is None:
        miss.append("staff.payroll_total")
    return miss


def _batch(ent: Enterprise):
    return next((n for n in ent.nodes if n.kind == "batch" and n.cycle_kwh and n.cycle_hours), None)


def _line_kwh_per_unit(ent: Enterprise, st: LogStats) -> tuple[float, bool]:
    """kWh per produced unit for the energy measured in the log (excluding cyclic nodes).

    Returns (kwh_per_unit, logged). If logged is False the value comes from nameplate power.
    """
    if st.has_log and st.output_total:
        line = sum(r.energy_by.get("line", 0.0) for r in ent.log)
        if line:
            return line / st.output_total, True
        if not any(r.energy_by for r in ent.log) and st.energy_total:
            return st.energy_total / st.output_total, True
    return 0.0, False


def context(ent: Enterprise, st: LogStats) -> dict:
    """Everything the simulator needs that does not change with the sliders."""
    s = ent.schedule
    cap_rate, cap_node = capacity_rate(ent)
    produced_per_day = st.output_total / st.n_days if st.n_days else (ent.product.nominal_output_per_day or 0.0)
    cap_note = "мощность узкого места"
    if cap_rate is None:
        base = ent.product.nominal_output_per_day or produced_per_day
        cap_rate = base / operating_hours(ent) if base else None
        cap_note = "номинальный выпуск / часы смен" if ent.product.nominal_output_per_day else "фактический выпуск"
    kwh_unit, logged = _line_kwh_per_unit(ent, st)
    unlogged_kw = sum(n.power_kw for n in ent.nodes if n.kind == "process" and not n.energy_logged)
    if not logged:
        # no measured energy: process nodes run at nameplate power during operating hours
        unlogged_kw = sum(n.power_kw for n in ent.nodes if n.kind == "process")
    elif not any(n.energy_logged for n in ent.nodes):
        unlogged_kw = 0.0  # the log already covers all process energy
    b = _batch(ent)
    units_per_cycle = None
    if b:
        units_per_cycle = b.units_per_cycle or (
            (ent.product.nominal_output_per_day or produced_per_day) / b.cycles_per_day if b.cycles_per_day else None)
    return {"capacity_rate": cap_rate, "capacity_node": cap_node, "capacity_note": cap_note,
            "line_kwh_per_unit": kwh_unit, "energy_logged": logged, "unlogged_kw": unlogged_kw,
            "batch_id": b.id if b else None, "units_per_cycle": units_per_cycle,
            "base_shifts": s.shifts_per_day}


def baseline_params(ent: Enterprise, st: LogStats) -> dict:
    s = ent.schedule
    norm = ent.product.defect_norm or 0.0
    if st.has_log and st.output_total:
        produced = st.output_total * s.working_days / st.n_days
        defect = st.defect_rate if st.defect_rate is not None else norm
        down = st.downtime_total / st.n_days if not st.node_level else 0.0
    else:
        produced = (ent.product.nominal_output_per_day or 0.0) * s.working_days
        defect, down = norm, 0.0
    b = _batch(ent)
    night_now = 0
    if b:
        from .tariff import zone_split
        night_now = sum(1 for a in b.cycle_starts if zone_split(a, b.cycle_hours, ent.tariff)[1] / b.cycle_hours > 0.99)
    return {
        "price": ent.product.price, "material_cost": ent.product.material_cost,
        "volume": round(produced * (1 - defect), 2), "shifts": s.shifts_per_day, "downtime_h": round(down, 3),
        "defect_rate": round(defect, 6), "night_cycles": night_now,
        "idle_preheat": bool(b and b.idle_preheat_h_per_day > 0), "tariff_day": ent.tariff.day_rate,
    }


def _calibrated_other_fixed(ent: Enterprise, st: LogStats, ctx: dict) -> tuple[float, str]:
    if ent.other_fixed_costs is not None:
        return ent.other_fixed_costs, "задано в профиле"
    p = ent.product
    if p.planned_unit_cost and p.nominal_output_per_day and p.material_cost is not None:
        norm = p.defect_norm or 0.0
        produced = p.nominal_output_per_day * ent.schedule.working_days
        params = baseline_params(ent, st) | {"volume": produced * (1 - norm), "defect_rate": norm,
                                             "night_cycles": 0, "downtime_h": 0.0}
        res = _simulate(ent, st, ctx, params, other_fixed=0.0)
        if res.get("ok"):
            planned_total = p.planned_unit_cost * res["good"]
            val = max(0.0, planned_total - res["total_cost"])
            return val, (f"откалибровано по плановой себестоимости {p.planned_unit_cost:,.0f} ₸/{p.unit} "
                         f"при браке {norm * 100:.0f}%").replace(",", " ")
    return 0.0, "не задано (0)"


def _simulate(ent: Enterprise, st: LogStats, ctx: dict, params: dict, other_fixed: float) -> dict:
    s, t = ent.schedule, ent.tariff.model_copy()
    warnings: list[str] = []
    price, mat = params.get("price"), params.get("material_cost")
    if params.get("tariff_day") is not None:
        t.day_rate = params["tariff_day"]
    if price is None or mat is None or t.day_rate is None:
        return {"ok": False, "missing": missing_inputs(ent)}
    shifts = int(params.get("shifts") or s.shifts_per_day)
    shifts = max(1, min(3, shifts))
    days = s.working_days
    defect = min(max(float(params.get("defect_rate") or 0.0), 0.0), 0.95)
    down = min(max(float(params.get("downtime_h") or 0.0), 0.0), shifts * s.shift_hours)
    op_h_day = shifts * s.shift_hours - down
    cap_rate = ctx["capacity_rate"]
    capacity_produced = cap_rate * op_h_day * days if cap_rate else math.inf
    b = ent.node(ctx["batch_id"]) if ctx["batch_id"] else None
    if b and ctx["units_per_cycle"]:
        max_cycles_day = math.floor(24 / b.cycle_hours)
        capacity_produced = min(capacity_produced, max_cycles_day * ctx["units_per_cycle"] * days)
    volume = max(float(params.get("volume") or 0.0), 0.0)
    required = volume / (1 - defect)
    produced = min(required, capacity_produced)
    if required > capacity_produced + 1e-9:
        warnings.append(f"Заказ больше мощности: линия выпустит {produced:,.0f} из {required:,.0f} "
                        f"(узкое место — {ctx['capacity_note']}).".replace(",", " "))
    good = produced * (1 - defect)

    d_rate, n_rate = rates(t)
    sh_rate = shifts_rate(s, t, shifts)
    e_line_kwh = ctx["line_kwh_per_unit"] * produced
    e_line = e_line_kwh * sh_rate
    e_unlogged_kwh = ctx["unlogged_kw"] * op_h_day * days
    if not ctx["energy_logged"] and capacity_produced not in (0, math.inf):
        e_unlogged_kwh *= min(1.0, produced / capacity_produced)
    e_unlogged = e_unlogged_kwh * sh_rate
    e_batch = e_idle = e_batch_kwh = e_idle_kwh = 0.0
    night_cycles_used = 0.0
    if b and ctx["units_per_cycle"]:
        cycles_month = produced / ctx["units_per_cycle"]
        n_fit = int(night_length(t) / b.cycle_hours + 1e-9)
        night_per_day = min(int(params.get("night_cycles") or 0), n_fit)
        night_cycles_used = min(night_per_day * days, cycles_month)
        # cycles that stay out of the night run at the rate of their current (daytime) windows
        day_starts = [a for a in (b.cycle_starts or [s.first_shift_start])
                      if window_rate(a, b.cycle_hours, t) != n_rate or n_rate == d_rate]
        day_cycle_rate = (sum(window_rate(a, b.cycle_hours, t) for a in day_starts) / len(day_starts)
                          if day_starts else d_rate)
        e_batch_kwh = cycles_month * b.cycle_kwh
        e_batch = b.cycle_kwh * (night_cycles_used * n_rate + (cycles_month - night_cycles_used) * day_cycle_rate)
        if params.get("idle_preheat") and b.idle_preheat_h_per_day:
            idle_day = b.idle_preheat_h_per_day * shifts / ctx["base_shifts"]
            e_idle_kwh = idle_day * b.power_kw * days
            e_idle = e_idle_kwh * preheat_rate(s, t, idle_day, shifts)
    energy = e_line + e_unlogged + e_batch + e_idle
    payroll = (ent.staff.payroll_total or 0.0) * shifts / ctx["base_shifts"]
    materials = produced * mat
    total = materials + energy + payroll + other_fixed
    revenue = good * price
    profit = revenue - total
    fixed = payroll + other_fixed + e_unlogged + e_idle
    var_per_good = (materials + e_line + e_batch) / good if good else (mat + ctx["line_kwh_per_unit"] * sh_rate) / (1 - defect)
    contrib = price - var_per_good
    be = fixed / contrib if contrib > 0 else None
    capacity_good = capacity_produced * (1 - defect) if capacity_produced != math.inf else None
    if be is not None and capacity_good is not None and be > capacity_good:
        warnings.append("Точка безубыточности выше мощности линии — при этих параметрах прибыль недостижима.")
    return {
        "ok": True, "params": {**params, "shifts": shifts, "defect_rate": defect, "downtime_h": down},
        "produced": produced, "good": good, "required": required,
        "capacity_produced": capacity_produced if capacity_produced != math.inf else None,
        "capacity_good": capacity_good,
        "load": produced / capacity_produced if capacity_produced not in (0, math.inf) else None,
        "revenue": revenue,
        "costs": {"materials": materials, "energy": energy, "payroll": payroll, "other_fixed": other_fixed},
        "energy_detail": {"line": e_line, "unlogged": e_unlogged, "cycles": e_batch, "idle": e_idle,
                          "kwh_total": e_line_kwh + e_unlogged_kwh + e_batch_kwh + e_idle_kwh,
                          "night_cycles_month": night_cycles_used},
        "total_cost": total, "profit": profit, "unit_cost": total / good if good else None,
        "margin_per_unit": price - total / good if good else None,
        "margin_pct": profit / revenue * 100 if revenue else None,
        "variable_per_unit": var_per_good, "contribution_per_unit": contrib, "fixed_costs": fixed,
        "break_even_units": be, "warnings": warnings,
    }


def simulate(ent: Enterprise, st: LogStats, overrides: Optional[dict] = None) -> dict:
    ctx = context(ent, st)
    base = baseline_params(ent, st)
    params = {**base, **{k: v for k, v in (overrides or {}).items() if k in PARAM_KEYS and v is not None}}
    other, other_note = _calibrated_other_fixed(ent, st, ctx)
    res = _simulate(ent, st, ctx, params, other)
    if not res.get("ok"):
        return res
    res["baseline_params"] = base
    res["other_fixed_note"] = other_note
    res["context"] = {k: v for k, v in ctx.items() if k != "base_shifts"} | {"base_shifts": ctx["base_shifts"]}
    b = ent.node(ctx["batch_id"]) if ctx["batch_id"] else None
    res["limits"] = {
        "max_night_cycles": int(night_length(ent.tariff) / b.cycle_hours + 1e-9) if b else 0,
        "volume_max": round((res["capacity_good"] or base["volume"] * 2) * 1.3, 0),
        "has_batch": b is not None, "has_idle": bool(b and b.idle_preheat_h_per_day),
    }
    # profit vs volume curve for the chart
    vmax = res["limits"]["volume_max"]
    curve = []
    for i in range(0, 31):
        v = vmax * i / 30
        r = _simulate(ent, st, ctx, {**params, "volume": v}, other)
        curve.append({"volume": v, "profit": r["profit"], "revenue": r["revenue"], "cost": r["total_cost"]})
    res["curve"] = curve
    return res


def recommended_overrides(ent: Enterprise, st: LogStats) -> dict:
    """Scenario 'apply the advisor's plan': defect back to norm, idle preheat off, cycles to night."""
    b = _batch(ent)
    return {
        "defect_rate": ent.product.defect_norm if ent.product.defect_norm is not None else None,
        "idle_preheat": False,
        "night_cycles": int(night_length(ent.tariff) / b.cycle_hours + 1e-9) if b else 0,
    }
