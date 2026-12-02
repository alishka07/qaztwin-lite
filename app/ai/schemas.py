"""Contracts between the portal and the LLM. Use these as structured-output schemas."""
from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field


class DocumentExtraction(BaseModel):
    """What the LLM must return for an uploaded PDF/scan (equipment passport or utility bill)."""

    doc_type: Literal["equipment_passport", "utility_bill", "other"]
    model: Optional[str] = Field(None, description="Модель оборудования, напр. VP-120KZ")
    manufacturer: Optional[str] = None
    equipment_type: Optional[str] = Field(None, description="вибропресс, камера пропаривания, ...")
    node_hint: Optional[str] = Field(None, description="id узла, если указан в документе, напр. node_2_vibropress")
    power_kw: Optional[float] = None
    capacity_per_hour: Optional[float] = None
    capacity_unit: Optional[str] = Field(None, description="м²/ч, м³/ч, т/ч")
    maintenance_interval_h: Optional[float] = None
    diagnostic_at_h: Optional[float] = Field(None, description="моточасы обязательной диагностики")
    max_temp_c: Optional[float] = Field(None, description="аварийный порог температуры")
    max_vib_mm_s: Optional[float] = Field(None, description="аварийный порог вибрации")
    min_throughput: Optional[float] = Field(None, description="минимально допустимая производительность")
    cycle_hours: Optional[float] = None
    cycle_kwh: Optional[float] = None
    specific_energy_kwh_per_unit: Optional[float] = None
    recommended_tariff_zone: Optional[str] = None
    day_rate: Optional[float] = Field(None, description="₸/кВт·ч, для счёта за ЭЭ")
    night_rate: Optional[float] = None
    night_start: Optional[float] = Field(None, description="час начала ночной зоны, 23.0")
    night_end: Optional[float] = Field(None, description="час окончания ночной зоны, 7.0")
    consumption_kwh: Optional[float] = None
    notes: list[str] = Field(default_factory=list, description="регламентные указания из документа")


class Recommendation(BaseModel):
    finding_id: Optional[str] = Field(None, description="id детерминированной находки; сумма ₸ берётся из неё")
    title: str
    actions: list[str]
    priority: Literal["critical", "high", "medium", "low"]
    rationale: str


class AdvisorResponse(BaseModel):
    summary: str
    recommendations: list[Recommendation]
    anomaly_explanations: list[str] = Field(default_factory=list)
    risks: list[str] = Field(default_factory=list)
