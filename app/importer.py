"""Import of Excel/CSV files: the data pack, its separate sheets, or similar logs.

The importer recognises a table by its header row, not by sheet name or position, so
the jury can upload the whole data pack, one sheet as .xlsx, or one sheet as .csv.
"""
from __future__ import annotations

import ast
import csv
import io
import operator
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, Optional

import openpyxl

from .models import Enterprise, LogRecord, Node
from .store import slugify
from .templates import PRODUCT_UNITS, apply_defaults, node_id_for, starter_nodes


class ImportErrorUser(ValueError):
    """An error whose message is safe and useful to show to the user."""


@dataclass
class RawTable:
    name: str
    rows: list[list[Any]]


@dataclass
class ParsedTable:
    kind: str  # params | concrete_log | metal_log | mill_log | reference
    name: str
    title: str = ""
    data: dict = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


# --------------------------------------------------------------------------- helpers

def norm(v: Any) -> str:
    return re.sub(r"\s+", " ", str(v if v is not None else "")).lower().replace("ё", "е").strip()


def to_num(v: Any) -> Optional[float]:
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return None if v != v else float(v)  # NaN check
    s = str(v).strip().replace(" ", "").replace(" ", "").replace("₸", "")
    if not s:
        return None
    pct = s.endswith("%")
    s = s.rstrip("%").replace(",", ".")
    try:
        x = float(s)
    except ValueError:
        return None
    return x / 100.0 if pct else x


def to_date(v: Any) -> Optional[str]:
    if isinstance(v, datetime):
        return v.date().isoformat()
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, (int, float)) and 30000 < v < 80000:  # Excel serial date
        return (date(1899, 12, 30) + timedelta(days=int(v))).isoformat()
    s = str(v or "").strip()
    if not s:
        return None
    for fmt in ("%Y-%m-%d", "%Y-%m-%d %H:%M:%S", "%d.%m.%Y", "%d/%m/%Y", "%d.%m.%y", "%Y.%m.%d", "%Y/%m/%d"):
        try:
            return datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            continue
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})", s)
    if m:
        return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    return None


_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.USub: operator.neg, ast.UAdd: operator.pos}


def safe_arith(formula: str) -> Optional[float]:
    """Evaluate a pure arithmetic Excel formula such as '=1.5*22*60*40.19'. No names, no calls."""
    expr = formula.lstrip("=").replace(",", ".")
    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError:
        return None

    def ev(node):
        if isinstance(node, ast.Expression):
            return ev(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return float(node.value)
        if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
            return _OPS[type(node.op)](ev(node.left), ev(node.right))
        if isinstance(node, ast.UnaryOp) and type(node.op) in _OPS:
            return _OPS[type(node.op)](ev(node.operand))
        raise ValueError("unsupported")

    try:
        return ev(tree)
    except (ValueError, ZeroDivisionError):
        return None


# --------------------------------------------------------------------------- reading files

def read_tables(content: bytes, filename: str) -> list[RawTable]:
    name = filename.lower()
    if not content:
        raise ImportErrorUser("Файл пустой.")
    if name.endswith((".xlsx", ".xlsm")):
        return _read_xlsx(content)
    if name.endswith((".csv", ".txt")):
        return [RawTable(filename, _read_csv(content))]
    if name.endswith(".xls"):
        raise ImportErrorUser("Старый формат .xls не поддерживается: сохраните файл как .xlsx или .csv.")
    raise ImportErrorUser(f"Неподдерживаемый формат файла «{filename}». Нужен .xlsx или .csv.")


def _read_xlsx(content: bytes) -> list[RawTable]:
    try:
        wb_v = openpyxl.load_workbook(io.BytesIO(content), data_only=True)
        wb_f = openpyxl.load_workbook(io.BytesIO(content), data_only=False)
    except Exception as e:  # corrupted or not really xlsx
        raise ImportErrorUser(f"Не удалось открыть Excel-файл: {e}") from e
    tables = []
    for ws in wb_v.worksheets:
        wf = wb_f[ws.title]
        rows = []
        for row_v, row_f in zip(ws.iter_rows(), wf.iter_rows()):
            vals = []
            for cv, cf in zip(row_v, row_f):
                v = cv.value
                if v is None and isinstance(cf.value, str) and cf.value.startswith("="):
                    # formula without a cached value (file re-saved by a tool that does not compute)
                    v = safe_arith(cf.value)
                    if v is None:
                        v = cf.value  # keep the formula text, parsers decide what to do
                vals.append(v)
            rows.append(vals)
        tables.append(RawTable(ws.title, rows))
    return tables


def _read_csv(content: bytes) -> list[list[Any]]:
    text = None
    for enc in ("utf-8-sig", "cp1251", "utf-16"):
        try:
            text = content.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        raise ImportErrorUser("Не удалось определить кодировку CSV (нужна UTF-8 или Windows-1251).")
    sample = "\n".join(text.splitlines()[:20])
    delim = max([";", ",", "\t"], key=sample.count)
    return [row for row in csv.reader(io.StringIO(text), delimiter=delim)]


# --------------------------------------------------------------------------- classification

HEADER_WORDS = ("дата", "смена", "выпуск", "брак", "параметр", "значение", "участок", "оборудование",
                "зерно", "мука", "статья", "формула", "мощность", "простой", "линия", "категория", "потери")


def _find_header(rows: list[list[Any]]) -> int:
    best, best_hits = -1, 1
    for i, row in enumerate(rows[:20]):
        cells = [norm(c) for c in row if isinstance(c, str) and c.strip()]
        hits = sum(1 for c in cells if any(w in c for w in HEADER_WORDS))
        if hits > best_hits:
            best, best_hits = i, hits
    return best


def classify(rows: list[list[Any]]) -> tuple[Optional[str], int]:
    h = _find_header(rows)
    if h < 0:
        return None, -1
    head = " | ".join(norm(c) for c in rows[h])
    if "параметр" in head and "значение" in head:
        return "params", h
    if "статья" in head or ("потер" in head and "формул" in head):
        return "reference", h
    if "участок" in head and ("простой" in head or "оборудование" in head):
        return "metal_log", h
    if "зерно" in head and "мука" in head:
        return "mill_log", h
    if "брак" in head and ("факт" in head or "выпуск" in head):
        return "concrete_log", h
    return None, h


def _title(rows: list[list[Any]], header_idx: int) -> str:
    parts = []
    for row in rows[:max(header_idx, 0)]:
        parts += [str(c).strip() for c in row if c not in (None, "") and str(c).strip()]
    return " ".join(parts)


def _col(headers: list[str], *include: str, exclude: tuple[str, ...] = ()) -> Optional[int]:
    for i, h in enumerate(headers):
        if all(k in h for k in include) and not any(x in h for x in exclude):
            return i
    return None


def _cell(row: list[Any], idx: Optional[int]) -> Any:
    if idx is None or idx >= len(row):
        return None
    return row[idx]


def company_from_title(title: str) -> tuple[Optional[str], Optional[str]]:
    name = None
    m = re.search(r"((?:ТОО|ИП|АО|ТОВ|LLP|LLC)\s*«[^»]+»)", title)
    if m:
        name = m.group(1)
    low = norm(title)
    industry = None
    if any(k in low for k in ("жби", "плитк", "бетон")):
        industry = "concrete_jbi"
    elif "металл" in low:
        industry = "metal_fabrication"
    elif any(k in low for k in ("мельн", "мука", "зерн")):
        industry = "flour_mill"
    return name, industry


# --------------------------------------------------------------------------- table parsers

def parse_params(t: RawTable, h: int) -> ParsedTable:
    rows = t.rows
    headers = [norm(c) for c in rows[h]]
    c_par, c_val = _col(headers, "параметр"), _col(headers, "значение")
    c_unit, c_note = _col(headers, "ед"), _col(headers, "примеч")
    title = _title(rows, h)
    out = ParsedTable("params", t.name, title)
    prof: dict[str, Any] = {"schedule": {}, "tariff": {}, "product": {}, "staff": {}}
    nodes: list[dict] = []
    for row in rows[h + 1:]:
        p = norm(_cell(row, c_par))
        if not p:
            continue
        raw_val = _cell(row, c_val)
        val = to_num(raw_val)
        unit = norm(_cell(row, c_unit))
        note = str(_cell(row, c_note) or "")
        if p.startswith("узел") or (unit == "квт" and ":" in p):
            nodes.append(_parse_node_row(str(_cell(row, c_par)), val, note, len(nodes) + 1))
            continue
        if val is None:
            out.warnings.append(f"Параметр «{_cell(row, c_par)}»: не удалось прочитать значение «{raw_val}».")
            continue
        if "количество смен" in p:
            prof["schedule"]["shifts_per_day"] = int(val)
            starts = re.findall(r"(\d{1,2}):00\s*-\s*\d{1,2}:00", note)
            if starts:
                prof["schedule"]["first_shift_start"] = float(starts[0])
        elif "продолжительность смены" in p:
            prof["schedule"]["shift_hours"] = val
        elif "рабочих дней" in p:
            prof["schedule"]["working_days"] = int(val)
        elif "дневной тариф" in p:
            prof["tariff"]["day_rate"] = val
            m = re.search(r"(\d{1,2}):\d{2}\s*-\s*(\d{1,2}):\d{2}", p)
            if m:
                prof["tariff"]["night_end"], prof["tariff"]["night_start"] = float(m.group(1)), float(m.group(2))
        elif "ночной тариф" in p:
            prof["tariff"]["night_rate"] = val
        elif "номинальный выпуск" in p:
            prof["product"]["nominal_output_per_day"] = val
            u = unit.split("/")[0].strip()
            if u:
                prof["product"]["unit"] = u
            prof["product"]["name"] = note.strip()
        elif "цена" in p:
            prof["product"]["price"] = val
        elif "сырье" in p or "материал" in p:
            prof["product"]["material_cost"] = val
        elif "персонал" in p:
            prof["staff"]["headcount"] = int(val)
        elif "оклад" in p:
            prof["staff"]["avg_salary"] = val
        elif "фот" in p:
            prof["staff"]["payroll_total"] = val
        elif "себестоимост" in p:
            prof["product"]["planned_unit_cost"] = val
        elif "нормативный брак" in p:
            prof["product"]["defect_norm"] = val / 100 if val > 1 else val
        elif "фактический брак" in p:
            prof["actual_defect_rate"] = val / 100 if val > 1 else val
        elif "моточас" in p:
            prof["motohours"] = val
        elif "ремонт" in p:
            prof["repair_cost"] = val
        else:
            out.warnings.append(f"Параметр «{_cell(row, c_par)}» не распознан, пропущен.")
    out.data = {"profile": prof, "nodes": nodes}
    return out


def _parse_node_row(label: str, power: Optional[float], note: str, idx: int) -> dict:
    name = label.split(":", 1)[1].strip() if ":" in label else label.strip()
    low = norm(note)
    spec: dict[str, Any] = {"id": node_id_for(name, f"node_{idx}"), "name": name, "power_kw": power or 0.0}
    m = re.search(r"(\d+[.,]?\d*)\s*(м³|м3|м²|м2|т|шт|кг)\s*/\s*ч", low)
    if m:
        spec["capacity_per_hour"] = to_num(m.group(1))
        spec["capacity_unit"] = m.group(2).replace("м3", "м³").replace("м2", "м²") + "/ч"
    m = re.search(r"то\s+каждые\s+(\d+)", low)
    if m:
        spec["maintenance_interval_h"] = float(m.group(1))
    m = re.search(r"(\d+)\s*цикл\w*\s+по\s+(\d+[.,]?\d*)\s*ч", low)
    if m:
        spec["kind"] = "batch"
        spec["cycles_per_day"] = float(m.group(1))
        spec["cycle_hours"] = to_num(m.group(2))
    m = re.search(r"(\d+[.,]?\d*)\s*квт.?ч\s*/\s*цикл", low)
    if m:
        spec["cycle_kwh"] = to_num(m.group(1))
    m = re.search(r"(\d+[.,]?\d*)\s*ч\s+холост", low)
    if m:
        spec["idle_preheat_h_per_day"] = to_num(m.group(1))
    if note.strip():
        spec["notes"] = note.strip()
    return spec


def parse_concrete_log(t: RawTable, h: int) -> ParsedTable:
    rows = t.rows
    headers = [norm(c) for c in rows[h]]
    out = ParsedTable("concrete_log", t.name, _title(rows, h))
    c = {
        "date": _col(headers, "дата"),
        "shift": _col(headers, "смена"),
        "plan": _col(headers, "план"),
        "fact": _col(headers, "факт") if _col(headers, "факт") is not None else _col(headers, "выпуск", exclude=("план",)),
        "defect": _col(headers, "брак", exclude=("доля", "%")),
        "rate": _col(headers, "доля брака") if _col(headers, "доля брака") is not None else _col(headers, "брак", "%"),
        "idle": _col(headers, "холост"),
        "moto": _col(headers, "моточас"),
        "note": _col(headers, "статус") if _col(headers, "статус") is not None else _col(headers, "замеч"),
    }
    if c["date"] is None or c["fact"] is None:
        raise ImportErrorUser(f"Лист «{t.name}»: нет обязательных колонок «Дата» и «Выпуск факт».")
    energy_cols = []
    for i, hd in enumerate(headers):
        if ("ээ" in hd or "квт" in hd) and "удельн" not in hd:
            key = "batch" if ("пропар" in hd or "камер" in hd) else "line"
            energy_cols.append((i, key, hd))
    line_nodes = sorted({node_id_for(part, "") for _, key, hd in energy_cols if key == "line"
                         for part in re.split(r"[+,/]", hd)} - {""})
    records, skipped, pct_fixed = [], [], 0
    for r_i, row in enumerate(rows[h + 1:], start=h + 2):
        d = to_date(_cell(row, c["date"]))
        fact = to_num(_cell(row, c["fact"]))
        if d is None or fact is None:
            if any(v not in (None, "") for v in row):
                skipped.append(f"строка {r_i} ({str(_cell(row, c['date']) or '').strip()[:30] or 'без даты'})")
            continue
        defect = to_num(_cell(row, c["defect"]))
        rate = to_num(_cell(row, c["rate"]))
        if rate is not None and rate > 1:  # percent instead of fraction
            rate, pct_fixed = rate / 100.0, pct_fixed + 1
        if defect is None and rate is not None:
            defect = rate * fact
        shift_raw = _cell(row, c["shift"])
        m = re.search(r"\d+", str(shift_raw or ""))
        energy_by = {}
        for i, key, _ in energy_cols:
            v = to_num(_cell(row, i))
            if v is not None:
                energy_by[key] = energy_by.get(key, 0.0) + v
        records.append(LogRecord(
            date=d, shift=int(m.group()) if m else None, plan=to_num(_cell(row, c["plan"])), fact=fact,
            defect=defect, energy_kwh=sum(energy_by.values()) if energy_by else None, energy_by=energy_by,
            idle_h=to_num(_cell(row, c["idle"])), motohours=to_num(_cell(row, c["moto"])),
            note=str(_cell(row, c["note"]) or "").strip(),
        ))
    if not records:
        raise ImportErrorUser(f"Лист «{t.name}»: не найдено ни одной строки с датой и выпуском.")
    if skipped:
        out.warnings.append("Пропущены строки без даты/выпуска (итоги, пустые): " + ", ".join(skipped[:5]))
    if pct_fixed:
        out.warnings.append(f"Доля брака в {pct_fixed} строках была в процентах — переведена в доли.")
    out.data = {"records": records, "line_nodes": line_nodes}
    return out


def parse_metal_log(t: RawTable, h: int) -> ParsedTable:
    rows = t.rows
    headers = [norm(c) for c in rows[h]]
    out = ParsedTable("metal_log", t.name, _title(rows, h))
    c = {
        "date": _col(headers, "дата"), "section": _col(headers, "участок"), "equip": _col(headers, "оборудование"),
        "power": _col(headers, "мощност"), "run": _col(headers, "работ"), "down": _col(headers, "простой"),
        "out": _col(headers, "выпуск"), "scrap": _col(headers, "брак") if _col(headers, "брак") is not None else _col(headers, "отход"),
        "reason": _col(headers, "причин"),
    }
    if c["date"] is None or c["section"] is None:
        raise ImportErrorUser(f"Лист «{t.name}»: нет колонок «Дата» и «Участок».")
    scrap_in_kg = c["scrap"] is not None and "кг" in headers[c["scrap"]]
    records, nodes, order = [], {}, []
    for row in rows[h + 1:]:
        d, section = to_date(_cell(row, c["date"])), str(_cell(row, c["section"]) or "").strip()
        if d is None or not section:
            continue
        nid = "sec-" + slugify(section)
        power, run = to_num(_cell(row, c["power"])) or 0.0, to_num(_cell(row, c["run"]))
        fact, scrap = to_num(_cell(row, c["out"])), to_num(_cell(row, c["scrap"]))
        if scrap is not None and scrap_in_kg:
            scrap /= 1000.0
        records.append(LogRecord(
            date=d, node_id=nid, fact=fact, defect=scrap, run_h=run, downtime_h=to_num(_cell(row, c["down"])),
            energy_kwh=power * run if run is not None else None, note=str(_cell(row, c["reason"]) or "").strip(),
            extra={"power_kw": power},
        ))
        if nid not in nodes:
            order.append(nid)
            nodes[nid] = {"id": nid, "name": section, "power_kw": power, "capacity_unit": "т/ч", "rates": [],
                          "notes": str(_cell(row, c["equip"]) or "").strip()}
        if fact and run:
            nodes[nid]["rates"].append(fact / run)
    node_specs = []
    for nid in order:
        spec = nodes[nid]
        rates = spec.pop("rates")
        if rates:
            spec["capacity_per_hour"] = round(max(rates), 3)
            spec["notes"] = (spec["notes"] + " Производительность оценена по журналу (макс. т/ч).").strip()
        node_specs.append(spec)
    if not records:
        raise ImportErrorUser(f"Лист «{t.name}»: нет строк с датой и участком.")
    out.data = {"records": records, "nodes": node_specs}
    out.warnings.append("Для металлоцеха цены, тарифы и ФОТ нужно ввести вручную в профиле.")
    return out


def parse_mill_log(t: RawTable, h: int) -> ParsedTable:
    rows = t.rows
    headers = [norm(c) for c in rows[h]]
    out = ParsedTable("mill_log", t.name, _title(rows, h))
    c = {
        "date": _col(headers, "дата"), "line": _col(headers, "линия"), "grain": _col(headers, "зерно"),
        "top": _col(headers, "в/с"), "first": _col(headers, "1/с"), "bran": _col(headers, "отруб"),
        "kwh": _col(headers, "ээ", exclude=("удельн",)),
    }
    if c["date"] is None or c["grain"] is None:
        raise ImportErrorUser(f"Лист «{t.name}»: нет колонок «Дата» и «Зерно на вход».")
    records, lines = [], []
    for row in rows[h + 1:]:
        d = to_date(_cell(row, c["date"]))
        grain = to_num(_cell(row, c["grain"]))
        if d is None or grain is None:
            continue
        line = str(_cell(row, c["line"]) or "Линия").strip()
        nid = "line-" + slugify(line)
        top, first = to_num(_cell(row, c["top"])) or 0.0, to_num(_cell(row, c["first"])) or 0.0
        bran = to_num(_cell(row, c["bran"])) or 0.0
        records.append(LogRecord(
            date=d, node_id=nid, input_qty=grain, fact=top + first, energy_kwh=to_num(_cell(row, c["kwh"])),
            extra={"flour_top": top, "flour_first": first, "bran": bran, "losses": grain - top - first - bran},
        ))
        if nid not in [x["id"] for x in lines]:
            lines.append({"id": nid, "name": line, "capacity_unit": "т/сут"})
    if not records:
        raise ImportErrorUser(f"Лист «{t.name}»: нет строк с датой и зерном.")
    out.data = {"records": records, "nodes": lines}
    out.warnings.append("Для мельницы цены, тарифы и ФОТ нужно ввести вручную в профиле.")
    return out


def parse_reference(t: RawTable, h: int) -> ParsedTable:
    rows = t.rows
    headers = [norm(c) for c in rows[h]]
    c_label = _col(headers, "стать") if _col(headers, "стать") is not None else 0
    c_formula = _col(headers, "формул")
    c_val = _col(headers, "₸") if _col(headers, "₸") is not None else _col(headers, "потери")
    out = ParsedTable("reference", t.name, _title(rows, h))
    lines: list[dict] = []
    for row in rows[h + 1:]:
        label = str(_cell(row, c_label) or "").strip()
        if not label:
            continue
        low = norm(label)
        raw = _cell(row, c_val)
        val = to_num(raw)
        if val is None and isinstance(raw, str) and raw.startswith("="):
            val = safe_arith(raw)
            if val is None and "sum" in raw.lower():
                val = sum(x["value"] for x in lines if x["included"] and x["value"] is not None)
        if "итого" in low:
            key, included = "total", False
        elif "справочно" in low or "авари" in low:
            key, included = "maintenance_risk", False
        elif "брак" in low:
            key, included = "excess_defect", True
        elif "холост" in low or "прогрев" in low:
            key, included = "idle_preheat", True
        elif "тариф" in low or "ночн" in low:
            key, included = "tariff_shift", True
        else:
            key, included = slugify(label)[:30], True
        lines.append({"key": key, "label": label, "formula": str(_cell(row, c_formula) or ""),
                      "value": val, "included": included})
    out.data = {"lines": lines}
    return out


PARSERS = {"params": parse_params, "concrete_log": parse_concrete_log, "metal_log": parse_metal_log,
           "mill_log": parse_mill_log, "reference": parse_reference}


def parse_file(content: bytes, filename: str) -> tuple[list[ParsedTable], list[str]]:
    tables, notes = [], []
    for raw in read_tables(content, filename):
        if not any(any(v not in (None, "") for v in r) for r in raw.rows):
            continue
        kind, h = classify(raw.rows)
        if kind is None:
            notes.append(f"Лист «{raw.name}»: формат не распознан (ожидались параметры, сменный журнал ЖБИ, "
                         "журнал металлоцеха, журнал мельницы или эталон потерь).")
            continue
        tables.append(PARSERS[kind](raw, h))
    if not tables:
        raise ImportErrorUser("В файле не найдено ни одной распознаваемой таблицы. " + " ".join(notes))
    return tables, notes


# --------------------------------------------------------------------------- applying to enterprises

def _merge_nodes(ent: Enterprise, specs: list[dict]) -> None:
    for spec in specs:
        existing = ent.node(spec["id"])
        if existing is None:
            ent.nodes.append(Node(**spec))
        else:
            data = existing.model_dump()
            data.update({k: v for k, v in spec.items() if v is not None})
            ent.nodes[ent.nodes.index(existing)] = Node(**data)


def apply_table(ent: Enterprise, t: ParsedTable) -> list[str]:
    msgs: list[str] = []
    if t.kind == "params":
        prof = t.data["profile"]
        for section in ("schedule", "tariff", "product", "staff"):
            if prof.get(section):
                model = getattr(ent, section)
                setattr(ent, section, model.model_copy(update=prof[section]))
        if "repair_cost" in prof:
            ent.repair_cost = prof["repair_cost"]
        _merge_nodes(ent, t.data["nodes"])
        if "motohours" in prof:
            target = next((n for n in ent.nodes if n.maintenance_interval_h), None)
            if target:
                target.motohours = prof["motohours"]
        msgs.append(f"Параметры предприятия: {len(t.data['nodes'])} узлов, тарифы, цены, ФОТ.")
    elif t.kind == "concrete_log":
        ent.log, ent.log_kind = t.data["records"], "concrete_shift"
        for n in ent.nodes:
            if n.id in t.data["line_nodes"]:
                n.energy_logged = True
        msgs.append(f"Сменный журнал: {len(ent.log)} смен за {len({r.date for r in ent.log})} дней.")
    elif t.kind in ("metal_log", "mill_log"):
        ent.log, ent.log_kind = t.data["records"], t.kind
        _merge_nodes(ent, t.data["nodes"])
        msgs.append(f"Журнал: {len(ent.log)} записей, узлов в цепочке: {len(ent.nodes)}.")
    elif t.kind == "reference":
        ent.reference = t.data["lines"]
        msgs.append("Эталонный расчёт потерь загружен для сверки.")
    msgs += [f"⚠ {w}" for w in t.warnings]
    return msgs


def derive_from_log(ent: Enterprise) -> None:
    """Fill node state that the shift log tells us: engine hours, idle preheat, cycles per day."""
    if not ent.log:
        return
    days = len({r.date for r in ent.log}) or 1
    moto = [r.motohours for r in ent.log if r.motohours is not None]
    if moto:
        target = next((n for n in ent.nodes if n.maintenance_interval_h), None)
        if target:
            target.motohours = moto[-1]
    batch = next((n for n in ent.nodes if n.kind == "batch"), None)
    if batch:
        idle = [r.idle_h for r in ent.log if r.idle_h is not None]
        if idle:
            batch.idle_preheat_h_per_day = round(sum(idle) / days, 4)
        batch_kwh = [r.energy_by.get("batch") for r in ent.log if "batch" in r.energy_by]
        if batch_kwh and batch.cycle_kwh:
            per_day = sum(batch_kwh) / days - batch.idle_preheat_h_per_day * batch.power_kw
            cycles = per_day / batch.cycle_kwh
            if cycles > 0 and abs(cycles - round(cycles)) < 0.05:
                batch.cycles_per_day = float(round(cycles))
                if ent.product.nominal_output_per_day:
                    batch.units_per_cycle = ent.product.nominal_output_per_day / batch.cycles_per_day


def _enterprise_for(title: str, kind_hint: str, fallback_name: str,
                    owner: Optional[str]) -> tuple[Enterprise, bool]:
    """Find the account's enterprise a table belongs to (by company name in its title) or create one.

    Returns (enterprise, is_new). Uploading the data pack sheet by sheet therefore fills one
    enterprise instead of creating a copy per file.
    """
    from . import store

    name, industry = company_from_title(title)
    industry = industry or {"metal_log": "metal_fabrication", "mill_log": "flour_mill"}.get(kind_hint, "concrete_jbi")
    name = name or fallback_name
    mine = next((e for e in store.list_enterprises() if e.owner == owner and e.name == name), None)
    if mine is not None:
        return mine, False
    # the IoT emulator sends enterprise_id "astana-beton-prom", so the reference plant keeps that id
    base_id = "astana-beton-prom" if "астанабетонпром" in name.lower() else slugify(name)[:60]
    ent_id = base_id if store.get(base_id) is None else store.unique_id(base_id)
    ent = Enterprise(id=ent_id, name=name, owner=owner, industry=industry,
                     product={"unit": PRODUCT_UNITS.get(industry, "ед.")})
    if industry == "concrete_jbi":
        ent.nodes = starter_nodes(industry)  # params sheet, if present, overwrites them by node id
    return ent, True


_ORDER = ["params", "concrete_log", "metal_log", "mill_log", "reference"]


def enterprises_from_file(content: bytes, filename: str,
                          owner: Optional[str] = None) -> tuple[list[Enterprise], list[str]]:
    """Create (or update) the account's enterprises from a file. The full data pack yields three."""
    tables, notes = parse_file(content, filename)
    groups: dict[str, list[ParsedTable]] = {}
    for t in tables:
        group = t.kind if t.kind in ("metal_log", "mill_log") else "concrete"
        groups.setdefault(group, []).append(t)
    result: list[Enterprise] = []
    msgs = list(notes)
    for group, ts in groups.items():
        title = next((t.title for t in ts if t.title and "«" in t.title), next((t.title for t in ts if t.title), ""))
        ent, is_new = _enterprise_for(title, ts[0].kind, fallback_name=filename.rsplit(".", 1)[0], owner=owner)
        if group == "concrete" and all(t.kind == "reference" for t in ts) and is_new:
            # sheet 5 carries no company name: it belongs to the account's reference plant, if any
            from . import store

            ref_ent = next((e for e in store.list_enterprises()
                            if e.owner == owner and "астанабетонпром" in e.name.lower()), None)
            if ref_ent is None:
                msgs.append("Эталон потерь без параметров и журнала — нечего сверять, пропущен.")
                continue
            ent, is_new = ref_ent, False
        msgs.append(("Создано предприятие: " if is_new else "Обновлено предприятие: ") + ent.name)
        for t in sorted(ts, key=lambda x: _ORDER.index(x.kind)):
            msgs += apply_table(ent, t)
        if is_new and group == "mill_log":
            # a mill log describes only the milling line: frame it with intake and packing stages
            starter = {n.id: n for n in starter_nodes("flour_mill")}
            ent.nodes = [starter["intake"], *ent.nodes, starter["packing"]]
        derive_from_log(ent)
        apply_defaults(ent)
        ent.sources.append({"file": filename, "tables": [t.name for t in ts]})
        result.append(ent)
    return result, msgs


def merge_file_into(ent: Enterprise, content: bytes, filename: str) -> list[str]:
    tables, notes = parse_file(content, filename)
    msgs = list(notes)
    wrong = {"metal_log": "metal_fabrication", "mill_log": "flour_mill"}
    for t in sorted(tables, key=lambda x: _ORDER.index(x.kind)):
        target_industry = wrong.get(t.kind)
        if target_industry and ent.industry not in (target_industry, "custom"):
            msgs.append(f"Лист «{t.name}» относится к другой отрасли — пропущен. "
                        "Загрузите его как новое предприятие.")
            continue
        if t.kind == "concrete_log" and ent.industry in ("metal_fabrication", "flour_mill"):
            msgs.append(f"Лист «{t.name}» — журнал ЖБИ, не подходит этому предприятию — пропущен.")
            continue
        msgs += apply_table(ent, t)
    derive_from_log(ent)
    apply_defaults(ent)
    ent.sources.append({"file": filename, "tables": [t.name for t in tables]})
    return msgs
