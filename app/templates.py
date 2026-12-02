"""Starter chains per industry and defaults that the data pack does not state explicitly."""
from __future__ import annotations

from .config import DEFAULT_THRESHOLDS, industry_benchmark
from .models import Enterprise, Node, Thresholds

# Node ids follow iot_emulator.py so live telemetry lands on the right node.
NODE_KEYWORDS: list[tuple[str, tuple[str, ...]]] = [
    ("node_1_bsu", ("бетоносмес", "бсу", "смесит")),
    ("node_2_vibropress", ("вибропресс", "пресс")),
    ("node_3_steam_chamber", ("пропар", "камера тепловлаж")),
    ("node_4_packaging", ("упаков", "паллет")),
]

STARTER_CHAINS: dict[str, list[dict]] = {
    "concrete_jbi": [
        {"id": "node_1_bsu", "name": "Бетоносмесительный узел", "power_kw": 45, "capacity_per_hour": 15,
         "capacity_unit": "м³/ч", "units_per_product": 0.06},
        {"id": "node_2_vibropress", "name": "Вибропресс формовки", "power_kw": 30, "capacity_per_hour": 120,
         "capacity_unit": "м²/ч", "maintenance_interval_h": 500},
        {"id": "node_3_steam_chamber", "name": "Камера пропаривания", "kind": "batch", "power_kw": 60,
         "cycles_per_day": 2, "cycle_hours": 6, "cycle_kwh": 360},
        {"id": "node_4_packaging", "name": "Линия упаковки", "power_kw": 5},
    ],
    "metal_fabrication": [
        {"id": "sec-rezka", "name": "Резка", "power_kw": 35, "capacity_unit": "т/ч"},
        {"id": "sec-svarka", "name": "Сварка", "power_kw": 48, "capacity_unit": "т/ч"},
        {"id": "sec-pokraska", "name": "Покраска", "power_kw": 55, "capacity_unit": "т/ч"},
    ],
    "flour_mill": [
        {"id": "intake", "name": "Приёмка и очистка зерна", "capacity_unit": "т/ч"},
        {"id": "line-1", "name": "Вальцовая линия №1", "capacity_unit": "т/ч"},
        {"id": "packing", "name": "Рассев и фасовка", "capacity_unit": "т/ч"},
    ],
    "custom": [
        {"id": "stage-1", "name": "Участок 1"},
        {"id": "stage-2", "name": "Участок 2"},
        {"id": "stage-3", "name": "Участок 3"},
    ],
}

PRODUCT_UNITS = {"concrete_jbi": "м²", "metal_fabrication": "т", "flour_mill": "т", "custom": "ед."}


def node_id_for(name: str, fallback: str) -> str:
    low = name.lower()
    for node_id, keys in NODE_KEYWORDS:
        if any(k in low for k in keys):
            return node_id
    return fallback


def starter_nodes(industry: str) -> list[Node]:
    return [Node(**spec) for spec in STARTER_CHAINS.get(industry, STARTER_CHAINS["custom"])]


def apply_defaults(ent: Enterprise) -> None:
    """Fill gaps the source data leaves open. Every assumption is recorded in node.notes."""
    bench = industry_benchmark(ent.industry)
    if ent.product.defect_norm is None and "defect_rate_norm_pct" in bench:
        ent.product.defect_norm = bench["defect_rate_norm_pct"] / 100.0
    if not ent.product.unit:
        ent.product.unit = PRODUCT_UNITS.get(ent.industry, "ед.")

    s = ent.schedule
    for n in ent.nodes:
        if n.id in DEFAULT_THRESHOLDS and n.thresholds == Thresholds():
            n.thresholds = Thresholds(**DEFAULT_THRESHOLDS[n.id])
        if n.kind == "batch":
            if not n.cycle_starts and n.cycles_per_day:
                # by default cycles start with the shifts: 08:00 and 16:00 (both in the day zone)
                count = int(round(n.cycles_per_day))
                n.cycle_starts = [round((s.first_shift_start + i * s.shift_hours) % 24, 2) for i in range(count)]
            if n.cycle_kwh is None and n.cycle_hours and n.power_kw:
                n.cycle_kwh = n.cycle_hours * n.power_kw
            if n.units_per_cycle is None and n.cycles_per_day and ent.product.nominal_output_per_day:
                n.units_per_cycle = ent.product.nominal_output_per_day / n.cycles_per_day
        if (
            ent.industry == "concrete_jbi"
            and n.capacity_unit.startswith("м³")
            and ent.product.unit.startswith("м²")
            and n.units_per_product == 1.0
        ):
            n.units_per_product = 0.06
            if "0.06" not in n.notes:
                n.notes = (n.notes + " Пересчёт м³→м²: плитка 60 мм (паспорт VP-120KZ) = 0.06 м³ бетона на 1 м².").strip()
