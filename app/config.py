"""Paths and constants shared across the app."""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
STORE_DIR = DATA_DIR / "store"
REFERENCE_DIR = DATA_DIR / "reference"
STATIC_DIR = BASE_DIR / "static"
BENCHMARKS_PATH = DATA_DIR / "benchmarks_kz.json"
REFERENCE_DATAPACK = REFERENCE_DIR / "QazTwin_Lite_DataPack.xlsx"

REFERENCE_ENTERPRISE_ID = "astana-beton-prom"

# Alarm thresholds per node, identical to iot_emulator.py (THRESHOLDS) and the
# VP-120KZ passport. Used when a node has no thresholds of its own.
DEFAULT_THRESHOLDS: dict[str, dict[str, float]] = {
    "node_1_bsu": {"max_temp_c": 75.0, "max_vib_mm_s": 5.0, "min_throughput": 13.0},
    "node_2_vibropress": {"max_temp_c": 80.0, "max_vib_mm_s": 4.5, "min_throughput": 105.0},
    "node_3_steam_chamber": {"max_temp_c": 95.0, "max_vib_mm_s": 2.0, "min_throughput": 1.0},
    "node_4_packaging": {"max_temp_c": 50.0, "max_vib_mm_s": 3.0, "min_throughput": 110.0},
}

INDUSTRY_NAMES = {
    "concrete_jbi": "Производство ЖБИ и тротуарной плитки",
    "metal_fabrication": "Цех металлоконструкций",
    "flour_mill": "Мельничный комплекс",
    "custom": "Другая отрасль",
}


@lru_cache(maxsize=1)
def load_benchmarks() -> dict:
    with open(BENCHMARKS_PATH, encoding="utf-8") as f:
        return json.load(f)


def industry_benchmark(industry: str) -> dict:
    return load_benchmarks().get("industries", {}).get(industry, {})
