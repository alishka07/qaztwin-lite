"""One call that runs the whole deterministic pipeline for an enterprise."""
from __future__ import annotations

from ..config import INDUSTRY_NAMES, industry_benchmark
from ..models import Enterprise
from . import anomalies, economics, findings, metrics, reference


def analyze(ent: Enterprise) -> dict:
    st = metrics.log_stats(ent)
    nodes = metrics.node_metrics(ent, st)
    ei = metrics.energy_intensity(ent, st)
    oee_res = metrics.oee(ent, st, nodes)
    found = findings.detect_all(ent, st, nodes, ei)
    total = sum(f["loss_kzt"] for f in found if f["included_in_total"] and f["loss_kzt"] is not None)
    econ = economics.simulate(ent, st)
    plan = economics.simulate(ent, st, economics.recommended_overrides(ent, st)) if econ.get("ok") else None
    missing = sorted({m for f in found for m in f.get("missing", [])} | set(economics.missing_inputs(ent)))
    return {
        "enterprise": {"id": ent.id, "name": ent.name, "industry": ent.industry,
                       "industry_name": INDUSTRY_NAMES.get(ent.industry, ent.industry), "unit": ent.product.unit},
        "period": {"days": st.n_days, "records": len(ent.log), "from": st.days[0] if st.days else None,
                   "to": st.days[-1] if st.days else None, "node_level": st.node_level},
        "production": {"plan": st.plan_total, "fact": st.output_total, "defect": st.defect_total,
                       "good": st.output_total - (st.defect_total if not st.node_level else 0.0),
                       "defect_rate": st.defect_rate, "input": st.input_total or None},
        "daily": [{"date": d.date, "output": d.output, "defect": d.defect, "energy": d.energy, "idle_h": d.idle_h,
                   "input": d.input_qty or None, "motohours": d.motohours} for d in st.per_day],
        "energy": ei,
        "oee": oee_res,
        "nodes": nodes,
        "benchmarks": metrics.benchmark_rows(ent, st, ei, oee_res),
        "benchmark_source": industry_benchmark(ent.industry),
        "findings": found,
        "total_loss_kzt": total,
        "anomalies": anomalies.detect(ent, st),
        "economics": econ,
        "plan_economics": plan,
        "reference_check": reference.check(ent, found),
        "missing_inputs": missing,
    }
