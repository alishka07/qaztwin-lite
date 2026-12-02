"""Pro mode: live telemetry from sensors/cameras, threshold alarms, SSE broadcast, built-in simulator.

Message format is the one iot_emulator.py sends:
  {"timestamp": "...Z", "enterprise_id": "astana-beton-prom", "node_id": "node_2_vibropress",
   "source_type": "iot_sensor", "metrics": {"temperature_c": 89.7, "vibration_mm_s": 7.35,
   "throughput_per_hour": 89.0, "motohours_total": 486.5, "defect_rate_pct": 6.6, "power_kw": 35.2}}
"""
from __future__ import annotations

import asyncio
import random
import time
from collections import deque
from datetime import datetime, timezone
from typing import Optional

from . import store
from .config import DEFAULT_THRESHOLDS
from .engine import economics, metrics


class TelemetryError(ValueError):
    pass


METRIC_LABELS = {
    "temperature_c": ("Температура", "°C"),
    "vibration_mm_s": ("Вибрация", "мм/с"),
    "throughput_per_hour": ("Темп", "ед./ч"),
    "power_kw": ("Мощность", "кВт"),
    "motohours_total": ("Моточасы", "мч"),
    "defect_rate_pct": ("Брак", "%"),
    "ppe_violations": ("Нарушения СИЗ", "шт"),
    "idle_seconds": ("Простой", "с"),
    "people_in_zone": ("Людей в зоне", "чел"),
}


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def validate(payload) -> dict:
    if not isinstance(payload, dict):
        raise TelemetryError("Ожидался JSON-объект.")
    node_id = payload.get("node_id")
    if not isinstance(node_id, str) or not node_id.strip():
        raise TelemetryError("Поле node_id обязательно (строка).")
    m = payload.get("metrics")
    if not isinstance(m, dict) or not m:
        raise TelemetryError("Поле metrics обязательно (объект с числовыми показателями).")
    clean = {}
    for k, v in m.items():
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise TelemetryError(f"Показатель metrics.{k} должен быть числом, получено {v!r}.")
        clean[k] = float(v)
    ent_id = payload.get("enterprise_id") or "unknown"
    if not isinstance(ent_id, str):
        raise TelemetryError("enterprise_id должен быть строкой.")
    return {"timestamp": payload.get("timestamp") or _now(), "enterprise_id": ent_id.strip().lower(),
            "node_id": node_id.strip(), "source_type": payload.get("source_type") or "iot_sensor", "metrics": clean}


class LiveHub:
    def __init__(self) -> None:
        self.history: dict[tuple[str, str], deque] = {}
        self.active: dict[tuple[str, str], dict[str, dict]] = {}
        self.alarm_log: dict[str, deque] = {}
        self.subscribers: dict[str, set[asyncio.Queue]] = {}
        self.sim_tasks: dict[str, asyncio.Task] = {}
        self.counts: dict[str, int] = {}
        self._money: dict[str, tuple[float, dict]] = {}

    # ---------------------------------------------------------------- money context
    def invalidate(self, ent_id: str) -> None:
        self._money.pop(ent_id, None)

    def _money_ctx(self, ent) -> dict:
        cached = self._money.get(ent.id)
        if cached and time.time() - cached[0] < 300:
            return cached[1]
        ctx = {"contribution": None, "repair_cost": ent.repair_cost, "unit": ent.product.unit}
        try:
            st = metrics.log_stats(ent)
            res = economics.simulate(ent, st)
            if res.get("ok"):
                ctx["contribution"] = res["contribution_per_unit"]
        except Exception:
            pass
        self._money[ent.id] = (time.time(), ctx)
        return ctx

    # ---------------------------------------------------------------- ingest
    def ingest(self, payload) -> dict:
        msg = validate(payload)
        ent_id, node_id, m = msg["enterprise_id"], msg["node_id"], msg["metrics"]
        ent = store.get(ent_id)
        node = ent.node(node_id) if ent else None
        th = dict(DEFAULT_THRESHOLDS.get(node_id, {}))
        if node:
            th.update({k: v for k, v in node.thresholds.model_dump().items() if v is not None})
        checks = self._check(ent, node, th, m)
        key = (ent_id, node_id)
        prev = self.active.setdefault(key, {})
        current = {c["metric"]: c for c in checks}
        new_alarms = [c for k, c in current.items() if k not in prev]
        recovered = [k for k in prev if k not in current]
        self.active[key] = current
        point = {"ts": msg["timestamp"], "metrics": m, "alarms": list(current)}
        self.history.setdefault(key, deque(maxlen=300)).append(point)
        self.counts[ent_id] = self.counts.get(ent_id, 0) + 1
        if node and node.mode != "live":
            node.mode = "live"  # data arrived: the node switches from Manual Input to Live Stream
            store.save(ent)
        if any(c["severity"] in ("critical", "high") for c in current.values()):
            level = "alarm"
        else:
            level = "warning" if current else "ok"
        impact = self._impact(ent, node, current) if level == "alarm" else None
        log = self.alarm_log.setdefault(ent_id, deque(maxlen=200))
        for a in new_alarms:
            entry = {**a, "ts": msg["timestamp"], "node_id": node_id,
                     "node_name": node.name if node else node_id, "event": "alarm"}
            log.appendleft(entry)
            self._broadcast(ent_id, {"type": "alarm", **entry, "impact": impact})
        for metric in recovered:
            entry = {"metric": metric, "ts": msg["timestamp"], "node_id": node_id, "event": "recovered",
                     "message": f"{METRIC_LABELS.get(metric, (metric, ''))[0]}: вернулось в норму"}
            log.appendleft(entry)
            self._broadcast(ent_id, {"type": "recovered", **entry})
        self._broadcast(ent_id, {"type": "telemetry", "node_id": node_id, "ts": msg["timestamp"],
                                 "source_type": msg["source_type"], "metrics": m,
                                 "status": level, "alarms": list(current.values()),
                                 "impact": impact, "thresholds": th})
        return {"status": "ok", "enterprise_id": ent_id, "node_id": node_id,
                "state": level.upper(), "alarms": list(current.values()), "impact": impact,
                "known_enterprise": ent is not None, "known_node": node is not None}

    def _check(self, ent, node, th: dict, m: dict) -> list[dict]:
        out = []
        unit = (node.capacity_unit if node and node.capacity_unit else (ent.product.unit + "/ч" if ent else "ед./ч"))

        def add(metric, severity, message, value, limit, action):
            out.append({"metric": metric, "severity": severity, "message": message, "value": value,
                        "limit": limit, "action": action})

        t, v, q = m.get("temperature_c"), m.get("vibration_mm_s"), m.get("throughput_per_hour")
        if t is not None and th.get("max_temp_c") is not None and t > th["max_temp_c"]:
            add("temperature_c", "critical", f"Перегрев: {t:g} °C > {th['max_temp_c']:g} °C", t, th["max_temp_c"],
                "Остановить узел и проверить охлаждение/гидростанцию (паспортный порог превышен).")
        if v is not None and th.get("max_vib_mm_s") is not None and v > th["max_vib_mm_s"]:
            add("vibration_mm_s", "critical", f"Вибрация: {v:g} мм/с > {th['max_vib_mm_s']:g} мм/с", v,
                th["max_vib_mm_s"], "Остановить линию: проверить крепление матрицы, подшипники, износ оснастки.")
        if q is not None and th.get("min_throughput") is not None and q < th["min_throughput"]:
            add("throughput_per_hour", "high", f"Падение темпа: {q:g} {unit} < {th['min_throughput']:g} {unit}", q,
                th["min_throughput"], "Найти причину замедления: подача сырья, износ, простой соседнего узла.")
        d = m.get("defect_rate_pct")
        norm = ent.product.defect_norm if ent else None
        if d is not None and norm is not None and d > norm * 100 * 2:
            add("defect_rate_pct", "warning", f"Брак {d:g}% при норме {norm * 100:g}%", d, norm * 100 * 2,
                "Проверить качество изделий текущей партии.")
        mh = m.get("motohours_total")
        if mh is not None and node and node.maintenance_interval_h and mh >= node.maintenance_interval_h - 20:
            add("motohours_total", "warning", f"Моточасы {mh:g} из {node.maintenance_interval_h:g} — ТО на подходе",
                mh, node.maintenance_interval_h, "Запланировать ТО.")
        if m.get("ppe_violations", 0) > 0:
            add("ppe_violations", "high", f"Камера: нарушение СИЗ ({m['ppe_violations']:g})", m["ppe_violations"], 0,
                "Мастеру смены: остановить работу в зоне до устранения нарушения.")
        if m.get("idle_seconds", 0) > 300:
            add("idle_seconds", "high", f"Камера: простой {m['idle_seconds']:g} с за интервал", m["idle_seconds"], 300,
                "Проверить подачу продукции на участок.")
        return out

    def _impact(self, ent, node, current: dict) -> Optional[dict]:
        if ent is None:
            return None
        ctx = self._money_ctx(ent)
        contrib = ctx["contribution"]
        res: dict = {"contribution_per_unit": contrib, "unit": ctx["unit"]}
        q = current.get("throughput_per_hour")
        nominal = node.capacity_per_hour if node and node.capacity_per_hour else None
        if q and nominal and contrib is not None:
            lost = max(0.0, nominal - q["value"]) / (node.units_per_product or 1.0)
            res["pace_loss_kzt_per_hour"] = lost * contrib
            res["pace_text"] = (f"Недовыпуск {lost:.0f} {ctx['unit']}/ч ≈ {lost * contrib:,.0f} ₸/час "
                                f"маржинального дохода").replace(",", " ")
        if any(c["severity"] == "critical" for c in current.values()):
            if nominal and contrib is not None:
                stop = nominal / (node.units_per_product or 1.0) * contrib
                res["stop_cost_kzt_per_hour"] = stop
                res["stop_text"] = f"Остановка узла стоит ≈ {stop:,.0f} ₸/час".replace(",", " ")
            if ctx["repair_cost"]:
                res["repair_text"] = (f"Работа до отказа: внеплановый ремонт ≈ {ctx['repair_cost']:,.0f} ₸ "
                                      f"+ аварийный простой").replace(",", " ")
        return res

    # ---------------------------------------------------------------- SSE
    def subscribe(self, ent_id: str) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=500)
        self.subscribers.setdefault(ent_id, set()).add(q)
        return q

    def unsubscribe(self, ent_id: str, q: asyncio.Queue) -> None:
        self.subscribers.get(ent_id, set()).discard(q)

    def _broadcast(self, ent_id: str, event: dict) -> None:
        for q in list(self.subscribers.get(ent_id, ())):
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                pass

    def state(self, ent_id: str) -> dict:
        nodes = {}
        for (e, n), hist in self.history.items():
            if e != ent_id:
                continue
            nodes[n] = {"last": hist[-1] if hist else None, "history": list(hist)[-120:],
                        "active_alarms": list(self.active.get((e, n), {}).values())}
        return {"enterprise_id": ent_id, "messages": self.counts.get(ent_id, 0), "nodes": nodes,
                "alarms": list(self.alarm_log.get(ent_id, []))[:50], "simulating": self.is_simulating(ent_id)}

    def reset(self, ent_id: str) -> None:
        for key in [k for k in self.history if k[0] == ent_id]:
            self.history.pop(key, None)
            self.active.pop(key, None)
        self.alarm_log.pop(ent_id, None)
        self.counts.pop(ent_id, None)

    # ---------------------------------------------------------------- simulator
    def is_simulating(self, ent_id: str) -> bool:
        t = self.sim_tasks.get(ent_id)
        return bool(t and not t.done())

    def start_simulation(self, ent_id: str, kind: str = "sensor", interval: float = 2.0,
                         anomaly_after: int = 3, max_ticks: int = 60) -> None:
        self.stop_simulation(ent_id)
        self.sim_tasks[ent_id] = asyncio.get_running_loop().create_task(
            self._run_sim(ent_id, kind, interval, anomaly_after, max_ticks))

    def stop_simulation(self, ent_id: str) -> bool:
        t = self.sim_tasks.pop(ent_id, None)
        if t and not t.done():
            t.cancel()
            return True
        return False

    async def _run_sim(self, ent_id, kind, interval, anomaly_after, max_ticks):
        self._broadcast(ent_id, {"type": "sim", "running": True, "kind": kind})
        try:
            for tick in range(1, max_ticks + 1):
                payload = simulated_payload(ent_id, kind, anomaly=tick >= anomaly_after)
                try:
                    self.ingest(payload)
                except TelemetryError:
                    pass
                await asyncio.sleep(interval)
        except asyncio.CancelledError:
            pass
        finally:
            self._broadcast(ent_id, {"type": "sim", "running": False, "kind": kind})


def simulated_payload(ent_id: str, kind: str, anomaly: bool) -> dict:
    """Same ranges as iot_emulator.py for the vibropress; a camera stream for the packaging line."""
    r = random.uniform
    if kind == "camera":
        metrics_ = ({"throughput_per_hour": round(r(70, 95), 1), "ppe_violations": float(random.choice([1, 2])),
                     "idle_seconds": round(r(320, 900)), "people_in_zone": float(random.choice([1, 2]))}
                    if anomaly else
                    {"throughput_per_hour": round(r(114, 124), 1), "ppe_violations": 0.0,
                     "idle_seconds": round(r(0, 40)), "people_in_zone": float(random.choice([2, 3]))})
        return {"timestamp": _now(), "enterprise_id": ent_id, "node_id": "node_4_packaging",
                "source_type": "camera_cv", "metrics": metrics_}
    if anomaly:
        metrics_ = {"power_kw": round(r(33.5, 36.0), 1), "temperature_c": round(r(84.0, 91.5), 1),
                    "vibration_mm_s": round(r(5.8, 7.4), 2), "throughput_per_hour": round(r(82.0, 94.0), 1),
                    "motohours_total": 486.5, "defect_rate_pct": round(r(6.5, 7.8), 1)}
    else:
        metrics_ = {"power_kw": round(r(28.5, 30.5), 1), "temperature_c": round(r(58.0, 66.0), 1),
                    "vibration_mm_s": round(r(2.4, 3.4), 2), "throughput_per_hour": round(r(116.0, 122.0), 1),
                    "motohours_total": 485.0, "defect_rate_pct": round(r(1.8, 2.2), 1)}
    return {"timestamp": _now(), "enterprise_id": ent_id, "node_id": "node_2_vibropress",
            "source_type": "iot_sensor", "metrics": metrics_}


hub = LiveHub()
