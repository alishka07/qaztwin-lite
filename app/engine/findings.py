"""Loss detectors. Each returns findings with a monthly loss in ₸, the formula, and the inputs.

The formulas are the same arithmetic as sheet 5 of the data pack, so the result can be
checked by hand. Nothing here calls an LLM.
"""
from __future__ import annotations

from typing import Optional

from ..models import Enterprise
from .metrics import LogStats
from .tariff import (fmt_hour, night_length, preheat_rate, preheat_windows, rates, shifts_rate, window_rate,
                     zone_split)


def fnum(x: Optional[float], digits: int = 2) -> str:
    if x is None:
        return "—"
    s = f"{x:,.{digits}f}".replace(",", " ")
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return s


def pct(x: float, digits: int = 1) -> str:
    return f"{x * 100:.{digits}f}%".replace(".0%", "%")


def _finding(**kw) -> dict:
    base = {"id": "", "title": "", "category": "", "severity": "medium", "node_id": None, "loss_kzt": None,
            "included_in_total": True, "formula": "", "inputs": {}, "evidence": [], "recommendation": "",
            "projection": None, "missing": []}
    base.update(kw)
    return base


def _wear_node(ent: Enterprise):
    return next((n for n in ent.nodes if n.maintenance_interval_h and n.motohours is not None), None)


# --------------------------------------------------------------------------- 1. excess defects

def excess_defect(ent: Enterprise, st: LogStats) -> Optional[dict]:
    norm, mat, unit = ent.product.defect_norm, ent.product.material_cost, ent.product.unit
    if norm is None or not st.has_defect:
        return None
    rows = [r for r in ent.log if r.fact and r.defect is not None]
    excess_rows = [(r, r.defect - norm * r.fact) for r in rows if r.defect - norm * r.fact > 1e-6]
    if not excess_rows:
        return None
    excess = sum(e for _, e in excess_rows)
    first, last = excess_rows[0][0], excess_rows[-1][0]
    # the log may cover less than a month (templates): scale to working days; a full month gives 1
    scale = ent.schedule.working_days / st.n_days if st.n_days and st.n_days < ent.schedule.working_days else 1.0
    loss = excess * mat * scale if mat is not None else None
    same = len({(r.defect, r.fact) for r, _ in excess_rows}) == 1
    n = len(excess_rows)
    what = "смен" if any(r.shift for r, _ in excess_rows) else "записей"
    scale_txt = f" × {ent.schedule.working_days}/{st.n_days} дн" if scale != 1.0 else ""
    if same:
        r0 = excess_rows[0][0]
        formula = (f"{n} {what} × ({fnum(r0.defect)} − {pct(norm)} × {fnum(r0.fact)}) {unit} = "
                   f"{fnum(excess)} {unit} × {fnum(mat)} ₸/{unit}{scale_txt}")
    else:
        formula = (f"Σ по {n} {what}: (брак − {pct(norm)} × выпуск) = {fnum(excess, 3)} {unit} × "
                   f"{fnum(mat)} ₸/{unit}{scale_txt}")
    if not st.node_level:
        last_day = [r for r in ent.log if r.date == st.days[-1] and r.fact]
        cur_rate = sum(r.defect or 0 for r in last_day) / sum(r.fact for r in last_day) if last_day else None
    else:
        cur_rate = None
    projection = None
    nominal = ent.product.nominal_output_per_day
    if cur_rate and cur_rate > norm and nominal and mat is not None:
        month_units = (cur_rate - norm) * nominal * ent.schedule.working_days
        projection = {"label": f"Если брак {pct(cur_rate)} сохранится весь месяц",
                      "value": month_units * mat,
                      "formula": f"({pct(cur_rate)} − {pct(norm)}) × {fnum(nominal)} {unit}/сут × "
                                 f"{ent.schedule.working_days} дн = {fnum(month_units)} {unit} × {fnum(mat)} ₸"}
    evidence = [f"Норма брака {pct(norm)}; превышение: {n} {what}, {first.date} — {last.date}."]
    avg_rate = sum(r.defect for r, _ in excess_rows) / sum(r.fact for r, _ in excess_rows)
    evidence.append(f"Средняя доля брака при превышении: {pct(avg_rate)}.")
    notes = sorted({r.note for r, _ in excess_rows if r.note and r.note.lower() not in ("штатно", "штатный режим")})
    if notes:
        evidence.append("Замечания мастера: " + "; ".join(notes[:3]))
    node_id, severity = None, "high"
    rec = "Найдите участок и причину роста брака: сравните смены, сырьё и оснастку; верните долю брака к норме."
    wn = _wear_node(ent)
    if wn and first.motohours is not None:
        left = wn.maintenance_interval_h - first.motohours
        evidence.append(f"Рост брака начался на {fnum(first.motohours, 0)} моточасах узла «{wn.name}» — "
                        f"за {fnum(left, 0)} ч до ТО ({fnum(wn.maintenance_interval_h, 0)} мч).")
        if left <= 100:
            node_id, severity = wn.id, "critical"
            rec = (f"Срочно провести ТО узла «{wn.name}» (диагностика и замена изношенной матрицы/пуансона, "
                   f"уплотнителей): износ в последние 100 мч до ТО даёт рост брака. После ТО брак должен "
                   f"вернуться к {pct(norm)}.")
    missing = [] if mat is not None else ["product.material_cost"]
    return _finding(id="excess_defect", title="Сверхнормативный брак", category="quality", severity=severity,
                    node_id=node_id, loss_kzt=loss, formula=formula, projection=projection, evidence=evidence,
                    recommendation=rec, missing=missing,
                    inputs={"excess_units": excess, "norm": norm, "material_cost": mat, "records": n})


# --------------------------------------------------------------------------- 2. idle preheating

def idle_preheat(ent: Enterprise, st: LogStats) -> list[dict]:
    out = []
    s, t = ent.schedule, ent.tariff
    for n in ent.nodes:
        if n.kind != "batch" or not n.power_kw:
            continue
        if st.has_log and st.idle_total > 0:
            per_day = st.idle_total / st.n_days
            idle_month = st.idle_total * s.working_days / st.n_days
            src = f"журнал: {fnum(st.idle_total)} ч за {st.n_days} дн"
        elif n.idle_preheat_h_per_day:
            per_day = n.idle_preheat_h_per_day
            idle_month = per_day * s.working_days
            src = "профиль узла"
        else:
            continue
        rate = preheat_rate(s, t, per_day) if t.day_rate is not None else None
        loss = idle_month * n.power_kw * rate if rate is not None else None
        wins = preheat_windows(s, per_day)
        win_txt = ", ".join(f"{fmt_hour(a)}–{fmt_hour(a + d)}" for a, d in wins)
        zone = "дневная зона" if all(zone_split(a, d, t)[1] == 0 for a, d in wins) else "смешанная зона"
        formula = (f"{fnum(per_day)} ч/сут × {s.working_days} дн × {fnum(n.power_kw)} кВт × "
                   f"{fnum(rate)} ₸/кВт·ч")
        rec = (f"Исключить холостой прогрев «{n.name}»: загружать камеру сразу после формовки (непрерывный "
               f"график), прогрев без загрузки — непроизводительная потеря энергии.")
        out.append(_finding(
            id="idle_preheat", title=f"Холостой прогрев: {n.name}", category="energy", severity="high",
            node_id=n.id, loss_kzt=loss, formula=formula, recommendation=rec,
            evidence=[f"Источник: {src}.", f"Окна прогрева перед сменами: {win_txt} ({zone}).",
                      f"Камера потребляет {fnum(n.power_kw)} кВт без выпуска продукции."],
            missing=[] if rate is not None else ["tariff.day_rate"],
            inputs={"idle_h_month": idle_month, "power_kw": n.power_kw, "rate": rate}))
    return out


# --------------------------------------------------------------------------- 3. night tariff for cycles

def tariff_shift(ent: Enterprise, st: LogStats) -> list[dict]:
    out = []
    s, t = ent.schedule, ent.tariff
    if t.day_rate is None:
        return out
    day_rate, night_rate = rates(t)
    if night_rate >= day_rate:
        return out
    nl = night_length(t)
    for n in ent.nodes:
        if n.kind != "batch" or not (n.cycle_hours and n.cycle_kwh and n.cycles_per_day):
            continue
        h, kwh = n.cycle_hours, n.cycle_kwh
        kw = kwh / h
        starts = n.cycle_starts or [(s.first_shift_start + i * s.shift_hours) % 24 for i in range(int(n.cycles_per_day))]
        cycles = []
        for i, a in enumerate(starts, start=1):
            _, night_h = zone_split(a, h, t)
            cycles.append({"no": i, "start": a, "cost": kwh * window_rate(a, h, t), "night_share": night_h / h})
        n_fit = int(nl / h + 1e-9)
        in_night = sum(1 for c in cycles if c["night_share"] > 0.99)
        movable = sorted([c for c in cycles if c["night_share"] <= 0.99], key=lambda c: (-c["cost"], -c["start"]))
        k = max(0, min(n_fit - in_night, len(movable)))
        if k == 0:
            continue
        moved = movable[:k]
        night_cost = kwh * night_rate
        saving_day = sum(c["cost"] - night_cost for c in moved)
        loss = saving_day * s.working_days
        all_day = all(c["night_share"] == 0 for c in moved)
        if all_day:
            formula = (f"{fnum(h * k)} ч/сут × {s.working_days} дн × {fnum(kw)} кВт × "
                       f"({fnum(day_rate)} − {fnum(night_rate)}) ₸/кВт·ч")
        else:
            formula = (f"Σ (стоимость цикла сейчас − {fnum(kwh)} кВт·ч × {fnum(night_rate)} ₸) × "
                       f"{s.working_days} дн")
        plan = []
        for j, c in enumerate(sorted(moved, key=lambda c: c["start"])):
            new_start = (t.night_start + j * h) % 24
            plan.append(f"цикл №{c['no']} {fmt_hour(c['start'])}–{fmt_hour(c['start'] + h)} → "
                        f"{fmt_hour(new_start)}–{fmt_hour(new_start + h)}")
        evidence = [f"Сейчас циклы: " + ", ".join(
            f"№{c['no']} {fmt_hour(c['start'])}–{fmt_hour(c['start'] + h)} ({'ночь' if c['night_share'] > 0.99 else 'день'})"
            for c in cycles) + ".",
            f"Ночная зона {fmt_hour(t.night_start)}–{fmt_hour(t.night_end)} ({fnum(nl)} ч) вмещает {n_fit} цикл(а) по {fnum(h)} ч."]
        if len(cycles) - in_night > k:
            evidence.append("Остальные циклы в ночь не помещаются и остаются в дневной зоне.")
        rec = (f"Перенести на ночной тариф: {'; '.join(plan)}. Изделия второй смены загружаются в камеру "
               f"в конце смены — ночной цикл не требует дополнительного персонала.")
        out.append(_finding(
            id="tariff_shift", title=f"Цикл в дорогой тарифной зоне: {n.name}", category="tariff", severity="high",
            node_id=n.id, loss_kzt=loss, formula=formula, evidence=evidence, recommendation=rec,
            inputs={"cycles_moved": k, "cycle_kwh": kwh, "day_rate": day_rate, "night_rate": night_rate,
                    "saving_per_day": saving_day, "new_schedule": plan}))
    return out


# --------------------------------------------------------------------------- 4. maintenance (reference only)

def maintenance(ent: Enterprise, st: LogStats, nodes: list[dict]) -> list[dict]:
    out = []
    for row in nodes:
        fc = row.get("motohours")
        if not fc or fc["status"] == "ok":
            continue
        n = ent.node(row["id"])
        days_txt = f"≈ {fnum(fc['days_left'], 1)} рабочего дня" if fc["days_left"] is not None else "—"
        ev = [f"Наработка {fnum(fc['motohours'], 0)} из {fnum(fc['interval'], 0)} мч, осталось "
              f"{fnum(fc['remaining_h'], 0)} ч ({days_txt} при {fnum(fc['hours_per_day'], 0)} ч/сут, {fc['source']}).",
              f"Плановое ТО наступит {fc['due_date']}."]
        if fc.get("diagnostic_at_h") and fc["motohours"] >= fc["diagnostic_at_h"]:
            ev.append(f"Порог обязательной диагностики {fnum(fc['diagnostic_at_h'], 0)} мч уже пройден.")
        out.append(_finding(
            id=f"maintenance_{n.id}", title=f"Скорое ТО: {n.name}", category="maintenance",
            severity="critical" if fc["status"] == "critical" else "medium", node_id=n.id,
            loss_kzt=ent.repair_cost, included_in_total=False,
            formula="Разовый ущерб от внепланового ремонта при пропуске ТО (справочно, в месячные потери не входит)",
            evidence=ev,
            recommendation=f"Запланировать ТО «{n.name}» до {fc['due_date']}, не дожидаясь отказа; "
                           f"до ТО контролировать вибрацию и температуру."))
    return out


# --------------------------------------------------------------------------- 5. bottleneck and load

def bottleneck(ent: Enterprise, st: LogStats, nodes: list[dict]) -> list[dict]:
    out = []
    bn = next((r for r in nodes if r["is_bottleneck"]), None)
    if not bn:
        return out
    if st.node_level:
        ev = [f"Средний выпуск {fnum(bn['output_per_day'], 2)} {ent.product.unit}/сут — минимальный в цепочке."]
        waiting = [r for r in nodes if r.get("downtime_notes")]
        for r in waiting:
            ev += [f"{r['name']}: {x}" for x in r["downtime_notes"][:2]]
        rec = (f"Расшить «{bn['name']}»: добавить пост/смену или перераспределить операции — участки после "
               f"него простаивают в ожидании партий.")
        title = f"Узел #{bn['index']} «{bn['name']}» ограничивает выпуск"
    else:
        if bn["utilization"] is None:
            return out
        ev = [f"Загрузка {pct(bn['utilization'], 0)}: {bn['utilization_basis']}."]
        spare = [r for r in nodes if r["utilization"] is not None and r["utilization"] < 0.6 and r["id"] != bn["id"]]
        for r in spare:
            ev.append(f"Резерв: «{r['name']}» загружен на {pct(r['utilization'], 0)}.")
        rec = (f"Рост выпуска упрётся в «{bn['name']}». Прежде чем брать больший заказ, проверьте в «Что если?» "
               f"третью смену или сокращение простоев этого узла.")
        title = f"Узел #{bn['index']} «{bn['name']}» загружен на {pct(bn['utilization'], 0)} — узкое место"
    out.append(_finding(id="bottleneck", title=title, category="bottleneck", severity="info", node_id=bn["id"],
                        included_in_total=False, evidence=ev, recommendation=rec,
                        formula="Загрузка = требуемая производительность / паспортная мощность узла"))
    return out


# --------------------------------------------------------------------------- 6. downtime (section logs)

def downtime(ent: Enterprise, st: LogStats, nodes: list[dict]) -> list[dict]:
    out = []
    if not st.node_level:
        return out
    price, mat = ent.product.price, ent.product.material_cost
    scale = ent.schedule.working_days / st.n_days if st.n_days else 1
    has_bn = any(r["is_bottleneck"] for r in nodes)
    for r in nodes:
        pn = st.per_node.get(r["id"])
        if not pn or not pn["downtime_h"] or not pn["run_h"]:
            continue
        rate = pn["output"] / pn["run_h"]
        lost = pn["downtime_h"] * rate * scale
        loss = lost * (price - mat) if price is not None and mat is not None else None
        # in a serial line only the bottleneck's downtime reduces output; other stages have slack
        counts = r["is_bottleneck"] or not has_bn
        ev = r.get("downtime_notes", [])[:4]
        if not counts:
            ev = ev + ["Узел не узкое место: его простой не снижает выпуск линии — сумма справочно."]
        out.append(_finding(
            id=f"downtime_{r['id']}", title=f"Простои: {r['name']}", category="downtime",
            severity="high" if r["is_bottleneck"] else "medium", node_id=r["id"], loss_kzt=loss,
            included_in_total=counts,
            formula=(f"{fnum(pn['downtime_h'])} ч простоя за {st.n_days} дн × {fnum(rate, 3)} {ent.product.unit}/ч × "
                     f"{ent.schedule.working_days}/{st.n_days} = {fnum(lost, 2)} {ent.product.unit}/мес × "
                     f"(цена − сырьё)"),
            evidence=ev,
            recommendation=(f"Устранить причины простоев «{r['name']}»" +
                            (": это узкое место, каждый час простоя теряет выпуск всей линии." if r["is_bottleneck"]
                             else " (вторично: часть простоев — ожидание узкого места).")),
            missing=[] if loss is not None else ["product.price", "product.material_cost"],
            inputs={"downtime_h": pn["downtime_h"], "lost_units_month": lost}))
    return out


# --------------------------------------------------------------------------- 7. energy intensity

def energy_intensity_finding(ent: Enterprise, st: LogStats, ei: Optional[dict]) -> Optional[dict]:
    if not ei or not ei.get("benchmark"):
        return None
    dev = ei["deviation_pct"]
    if dev <= 10:
        return _finding(
            id="energy_intensity", title=f"Удельный расход ЭЭ в норме ({fnum(ei['value'], 2)} {ei['unit']})",
            category="energy", severity="info", included_in_total=False,
            formula=f"{fnum(ei['kwh_total'], 0)} кВт·ч / {fnum(ei['denominator'], 1)} = {fnum(ei['value'], 3)} "
                    f"(бенчмарк {fnum(ei['benchmark'])}, {dev:+.1f}%)",
            evidence=["Объём потребления близок к отраслевому ориентиру."],
            recommendation="Экономия не в объёме, а во времени потребления: переносите энергоёмкие операции "
                           "в ночную тарифную зону и убирайте работу вхолостую.")
    excess_kwh = (ei["value"] - ei["benchmark"]) * ei["denominator"] * ent.schedule.working_days / max(st.n_days, 1)
    rate = shifts_rate(ent.schedule, ent.tariff) if ent.tariff.day_rate is not None else None
    loss = excess_kwh * rate if rate is not None else None
    return _finding(
        id="energy_intensity", title=f"Удельный расход ЭЭ выше отраслевого на {dev:.0f}%", category="energy",
        severity="medium", loss_kzt=loss,
        formula=f"({fnum(ei['value'], 2)} − {fnum(ei['benchmark'])}) {ei['unit']} × {fnum(ei['denominator'], 1)} × "
                f"{ent.schedule.working_days}/{st.n_days} = {fnum(excess_kwh, 0)} кВт·ч/мес × {fnum(rate)} ₸",
        evidence=[f"Факт {fnum(ei['value'], 2)} {ei['unit']}, бенчмарк {fnum(ei['benchmark'])}."],
        recommendation="Проверьте работу оборудования вхолостую и неполную загрузку камер/печей; "
                       "объединяйте партии, чтобы оборудование не работало с недогрузом.",
        missing=[] if loss is not None else ["tariff.day_rate"], inputs={"excess_kwh_month": excess_kwh})


# --------------------------------------------------------------------------- 8. flour yield

def flour_yield(ent: Enterprise, st: LogStats) -> Optional[dict]:
    from ..config import industry_benchmark

    norm_pct = industry_benchmark(ent.industry).get("flour_yield_norm_pct")
    if not norm_pct or not st.input_total:
        return None
    norm = norm_pct / 100
    deficit, days = 0.0, []
    for d in st.per_day:
        if d.input_qty:
            gap = norm * d.input_qty - d.output
            if gap > 1e-6:
                deficit += gap
                days.append(f"{d.date}: выход {pct(d.output / d.input_qty)} (недобор {fnum(gap, 2)} т)")
    if not deficit:
        return None
    month = deficit * ent.schedule.working_days / st.n_days
    price = ent.product.price
    return _finding(
        id="flour_yield", title="Выход муки ниже нормы", category="quality", severity="medium",
        loss_kzt=month * price if price is not None else None,
        formula=f"Σ ({pct(norm)} × зерно − мука) = {fnum(deficit, 2)} т × {ent.schedule.working_days}/{st.n_days} "
                f"= {fnum(month, 2)} т/мес × цена муки",
        evidence=days, missing=[] if price is not None else ["product.price"],
        recommendation="Проверить настройку вальцов и влажность зерна в дни с низким выходом.",
        inputs={"deficit_t_month": month})


def detect_all(ent: Enterprise, st: LogStats, nodes: list[dict], ei: Optional[dict]) -> list[dict]:
    found: list[dict] = []
    for f in (excess_defect(ent, st), energy_intensity_finding(ent, st, ei), flour_yield(ent, st)):
        if f:
            found.append(f)
    found += idle_preheat(ent, st) + tariff_shift(ent, st) + downtime(ent, st, nodes)
    found += maintenance(ent, st, nodes) + bottleneck(ent, st, nodes)
    order = {"critical": 0, "high": 1, "medium": 2, "info": 3}
    found.sort(key=lambda f: (not f["included_in_total"], order.get(f["severity"], 9), -(f["loss_kzt"] or 0)))
    return found
