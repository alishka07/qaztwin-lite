"""Domain model of the twin: enterprise profile, production chain, shift log."""
from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator


class Tariff(BaseModel):
    day_rate: Optional[float] = Field(None, ge=0, description="₸/кВт·ч, дневная зона")
    night_rate: Optional[float] = Field(None, ge=0, description="₸/кВт·ч, ночная зона")
    night_start: float = Field(23.0, ge=0, lt=24)
    night_end: float = Field(7.0, ge=0, lt=24)


class Schedule(BaseModel):
    shifts_per_day: int = Field(2, ge=1, le=3)
    shift_hours: float = Field(8.0, gt=0, le=24)
    first_shift_start: float = Field(8.0, ge=0, lt=24)
    working_days: int = Field(22, ge=1, le=31)


class Product(BaseModel):
    name: str = ""
    unit: str = "м²"
    price: Optional[float] = Field(None, ge=0)
    material_cost: Optional[float] = Field(None, ge=0)
    nominal_output_per_day: Optional[float] = Field(None, ge=0)
    planned_unit_cost: Optional[float] = Field(None, ge=0)
    defect_norm: Optional[float] = Field(None, ge=0, le=1, description="доля, 0.02 = 2%")

    @field_validator("defect_norm", mode="before")
    @classmethod
    def _percent_to_fraction(cls, v):
        # 2.0 (percent) and 0.02 (fraction) both mean 2 %
        if v is not None and isinstance(v, (int, float)) and v > 1:
            return v / 100.0
        return v


class Staff(BaseModel):
    headcount: Optional[int] = Field(None, ge=0)
    avg_salary: Optional[float] = Field(None, ge=0)
    payroll_total: Optional[float] = Field(None, ge=0, description="ФОТ с налогами, ₸/мес")


class Thresholds(BaseModel):
    max_temp_c: Optional[float] = None
    max_vib_mm_s: Optional[float] = None
    min_throughput: Optional[float] = None


class Connector(BaseModel):
    type: Literal["none", "rest", "mqtt", "rtsp", "1c"] = "none"
    endpoint: str = ""
    topic: str = ""


class Node(BaseModel):
    id: str
    name: str
    kind: Literal["process", "batch"] = "process"
    power_kw: float = Field(0.0, ge=0)
    capacity_per_hour: Optional[float] = Field(None, ge=0)
    capacity_unit: str = ""
    units_per_product: float = Field(1.0, gt=0, description="ед. узла на 1 ед. продукции")
    maintenance_interval_h: Optional[float] = Field(None, gt=0)
    diagnostic_at_h: Optional[float] = Field(None, gt=0)
    motohours: Optional[float] = Field(None, ge=0)
    energy_logged: bool = False
    # cyclic (batch) equipment, e.g. a steam-curing chamber
    cycles_per_day: Optional[float] = Field(None, ge=0)
    cycle_hours: Optional[float] = Field(None, gt=0)
    cycle_kwh: Optional[float] = Field(None, ge=0)
    cycle_starts: list[float] = Field(default_factory=list)
    units_per_cycle: Optional[float] = Field(None, gt=0)
    idle_preheat_h_per_day: float = Field(0.0, ge=0)
    mode: Literal["manual", "live"] = "manual"
    thresholds: Thresholds = Field(default_factory=Thresholds)
    connector: Connector = Field(default_factory=Connector)
    passport: Optional[dict] = None
    notes: str = ""


class LogRecord(BaseModel):
    date: str
    shift: Optional[int] = None
    node_id: Optional[str] = None
    plan: Optional[float] = None
    fact: Optional[float] = None
    defect: Optional[float] = None
    input_qty: Optional[float] = None
    energy_kwh: Optional[float] = None
    energy_by: dict[str, float] = Field(default_factory=dict)
    idle_h: Optional[float] = None
    run_h: Optional[float] = None
    downtime_h: Optional[float] = None
    motohours: Optional[float] = None
    note: str = ""
    extra: dict[str, float] = Field(default_factory=dict)


class Enterprise(BaseModel):
    id: str
    name: str
    owner: Optional[str] = None  # login of the company account
    industry: str = "custom"
    schedule: Schedule = Field(default_factory=Schedule)
    tariff: Tariff = Field(default_factory=Tariff)
    product: Product = Field(default_factory=Product)
    staff: Staff = Field(default_factory=Staff)
    other_fixed_costs: Optional[float] = Field(None, ge=0)
    repair_cost: Optional[float] = Field(None, ge=0)
    nodes: list[Node] = Field(default_factory=list)
    log: list[LogRecord] = Field(default_factory=list)
    log_kind: Optional[str] = None
    reference: Optional[list[dict]] = None
    sources: list[dict] = Field(default_factory=list)

    def node(self, node_id: str) -> Optional[Node]:
        return next((n for n in self.nodes if n.id == node_id), None)
