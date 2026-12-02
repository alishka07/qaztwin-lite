"""Comparison of the twin's results with the reference sheet (sheet 5 of the data pack, ±5%)."""
from __future__ import annotations

from functools import lru_cache
from typing import Optional

from ..config import REFERENCE_DATAPACK, REFERENCE_ENTERPRISE_ID
from ..models import Enterprise

TOLERANCE = 0.05


@lru_cache(maxsize=1)
def bundled_reference() -> Optional[list[dict]]:
    from ..importer import parse_file

    if not REFERENCE_DATAPACK.exists():
        return None
    tables, _ = parse_file(REFERENCE_DATAPACK.read_bytes(), REFERENCE_DATAPACK.name)
    ref = next((t for t in tables if t.kind == "reference"), None)
    return ref.data["lines"] if ref else None


def check(ent: Enterprise, findings: list[dict]) -> Optional[dict]:
    lines = ent.reference or (bundled_reference() if ent.id == REFERENCE_ENTERPRISE_ID else None)
    if not lines:
        return None
    ours_by_key: dict[str, float] = {}
    for f in findings:
        if f["loss_kzt"] is None:
            continue
        key = f["id"] if not f["id"].startswith("maintenance_") else "maintenance_risk"
        ours_by_key[key] = ours_by_key.get(key, 0.0) + f["loss_kzt"]
    included_keys = [ln["key"] for ln in lines if ln["included"]]
    rows = []
    for ln in lines:
        if ln["key"] == "total":
            ours = sum(ours_by_key.get(k, 0.0) for k in included_keys)
        else:
            ours = ours_by_key.get(ln["key"])
        ref = ln["value"]
        dev = (ours / ref - 1) if (ours is not None and ref) else None
        rows.append({"key": ln["key"], "label": ln["label"], "reference": ref, "ours": ours,
                     "deviation_pct": dev * 100 if dev is not None else None,
                     "ok": dev is not None and abs(dev) <= TOLERANCE,
                     "included": ln["included"] or ln["key"] == "total", "formula": ln.get("formula", "")})
    checked = [r for r in rows if r["included"]]
    return {"tolerance_pct": TOLERANCE * 100, "rows": rows,
            "passed": all(r["ok"] for r in checked), "source": "лист 5 дата-пака"}
