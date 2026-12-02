"""Builds the facts the advisor works from, and applies extracted document data to the twin."""
from __future__ import annotations

from typing import Optional

from ..models import Enterprise, Thresholds
from ..templates import node_id_for
from .schemas import DocumentExtraction


def advisor_context(ent: Enterprise, analysis: dict) -> dict:
    """Compact, deterministic facts for the LLM. All ₸ values are computed by the engine."""
    econ = analysis.get("economics") or {}
    return {
        "enterprise": analysis["enterprise"],
        "period": analysis["period"],
        "tariff": ent.tariff.model_dump(),
        "schedule": ent.schedule.model_dump(),
        "product": ent.product.model_dump(),
        "chain": [{"index": i + 1, "id": n.id, "name": n.name, "kind": n.kind, "power_kw": n.power_kw,
                   "capacity": n.capacity_per_hour, "capacity_unit": n.capacity_unit, "mode": n.mode,
                   "passport": n.passport} for i, n in enumerate(ent.nodes)],
        "nodes": [{k: v for k, v in r.items() if k != "downtime_notes"} for r in analysis["nodes"]],
        "findings": [{k: f[k] for k in ("id", "title", "category", "severity", "node_id", "loss_kzt",
                                        "included_in_total", "formula", "evidence", "recommendation", "projection")}
                     for f in analysis["findings"]],
        "total_loss_kzt": analysis["total_loss_kzt"],
        "benchmarks": analysis["benchmarks"],
        "anomalies": analysis["anomalies"],
        "oee": {k: v for k, v in (analysis.get("oee") or {}).items() if k != "series"},
        "economics": {k: econ.get(k) for k in ("revenue", "total_cost", "profit", "unit_cost", "margin_pct",
                                               "break_even_units", "costs")} if econ.get("ok") else None,
        "plan_profit_delta": ((analysis.get("plan_economics") or {}).get("profit", 0) - econ.get("profit", 0))
        if econ.get("ok") else None,
    }


def guess_node(ent: Enterprise, ex: DocumentExtraction) -> Optional[str]:
    if ex.node_hint and ent.node(ex.node_hint):
        return ex.node_hint
    for text in (ex.equipment_type, ex.model, ex.node_hint):
        if text:
            nid = node_id_for(text, "")
            if nid and ent.node(nid):
                return nid
    return None


def apply_extraction(ent: Enterprise, ex: DocumentExtraction, node_id: Optional[str]) -> list[str]:
    """Write extracted values into the twin. Returns a human-readable list of changes."""
    changes: list[str] = []
    if ex.doc_type == "utility_bill":
        t = ent.tariff
        for field, label in (("day_rate", "дневной тариф"), ("night_rate", "ночной тариф"),
                             ("night_start", "начало ночной зоны"), ("night_end", "конец ночной зоны")):
            val = getattr(ex, field)
            if val is not None:
                setattr(t, field, val)
                changes.append(f"{label}: {val:g}")
        return changes
    node = ent.node(node_id) if node_id else None
    if node is None:
        raise ValueError("Выберите узел цепочки, к которому относится паспорт.")
    for field, label in (("power_kw", "мощность, кВт"), ("capacity_per_hour", "производительность"),
                         ("capacity_unit", "ед. производительности"),
                         ("maintenance_interval_h", "интервал ТО, мч"), ("diagnostic_at_h", "диагностика, мч"),
                         ("cycle_hours", "длительность цикла, ч"), ("cycle_kwh", "кВт·ч на цикл")):
        val = getattr(ex, field)
        if val not in (None, ""):
            setattr(node, field, val)
            changes.append(f"{label}: {val}")
    th = node.thresholds.model_dump()
    for field in Thresholds.model_fields:
        val = getattr(ex, field)
        if val is not None:
            th[field] = val
            changes.append(f"порог {field}: {val:g}")
    node.thresholds = Thresholds(**th)
    node.passport = ex.model_dump()
    return changes
