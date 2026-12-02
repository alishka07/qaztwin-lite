"""Checks the claims the README makes: reference losses, robust import, live alarms, what-if."""
import csv
import io

import openpyxl
import pytest

from app.engine.analysis import analyze
from app.engine.tariff import zone_split
from app.importer import enterprises_from_file
from app.models import Tariff

REFERENCE = {"excess_defect": 730_750.0, "idle_preheat": 79_576.2, "tariff_shift": 203_464.8}
REFERENCE_TOTAL = 1_013_791.0


def _concrete(datapack_bytes):
    ents, _ = enterprises_from_file(datapack_bytes, "QazTwin_Lite_DataPack.xlsx")
    return next(e for e in ents if e.id == "astana-beton-prom")


def _sheet_csv(datapack_bytes, index: int, delimiter=";", decimal_comma=True, encoding="cp1251") -> bytes:
    """Export one sheet the way Russian-locale Excel saves CSV."""
    wb = openpyxl.load_workbook(io.BytesIO(datapack_bytes), data_only=True)
    ws = wb.worksheets[index]
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=delimiter)
    for row in ws.iter_rows(values_only=True):
        out = []
        for v in row:
            if isinstance(v, float) and decimal_comma:
                out.append(repr(v).replace(".", ","))
            elif hasattr(v, "strftime"):
                out.append(v.strftime("%d.%m.%Y"))
            else:
                out.append("" if v is None else v)
        w.writerow(out)
    return buf.getvalue().encode(encoding, errors="replace")


# ---------------------------------------------------------------- reference case

def test_reference_losses_match_sheet5(datapack_bytes):
    a = analyze(_concrete(datapack_bytes))
    losses = {f["id"]: f["loss_kzt"] for f in a["findings"] if f["included_in_total"]}
    for key, ref in REFERENCE.items():
        assert losses[key] == pytest.approx(ref, rel=0.005), key
    assert a["total_loss_kzt"] == pytest.approx(REFERENCE_TOTAL, rel=0.05)
    assert a["reference_check"]["passed"] is True


def test_breakdown_risk_is_not_in_monthly_total(datapack_bytes):
    a = analyze(_concrete(datapack_bytes))
    risk = next(f for f in a["findings"] if f["id"].startswith("maintenance_"))
    assert risk["loss_kzt"] == 1_200_000 and risk["included_in_total"] is False
    assert a["total_loss_kzt"] < 1_100_000


def test_twin_finds_the_three_bottlenecks_itself(datapack_bytes):
    a = analyze(_concrete(datapack_bytes))
    tariff = next(f for f in a["findings"] if f["id"] == "tariff_shift")
    assert tariff["inputs"]["cycles_moved"] == 1  # only one 6 h cycle fits into the 8 h night zone
    defect = next(f for f in a["findings"] if f["id"] == "excess_defect")
    assert defect["node_id"] == "node_2_vibropress"  # linked to engine-hour wear
    assert defect["projection"]["value"] == pytest.approx(3_256_000, rel=0.001)
    bn = next(n for n in a["nodes"] if n["is_bottleneck"])
    assert bn["id"] == "node_2_vibropress"
    mh = bn["motohours"]
    assert mh["remaining_h"] == 15 and mh["status"] == "critical"


def test_import_skips_totals_row_and_keeps_fractions(datapack_bytes):
    ent = _concrete(datapack_bytes)
    assert len(ent.log) == 44
    assert sum(r.fact for r in ent.log) == pytest.approx(35_100)
    assert sum(r.defect for r in ent.log) == pytest.approx(1_097)
    assert ent.product.defect_norm == pytest.approx(0.02)


# ---------------------------------------------------------------- import robustness

def test_separate_csv_sheets_build_the_same_twin(client, datapack_bytes):
    client.delete("/api/enterprises/astana-beton-prom")
    for idx, name in ((0, "sheet1.csv"), (1, "sheet2.csv"), (4, "sheet5.csv")):
        r = client.post("/api/import", files={"file": (name, _sheet_csv(datapack_bytes, idx), "text/csv")})
        assert r.status_code == 200, r.text
        assert r.json()["enterprises"][0]["id"] == "astana-beton-prom"
    a = client.get("/api/enterprises/astana-beton-prom/analysis").json()
    assert a["total_loss_kzt"] == pytest.approx(REFERENCE_TOTAL, rel=0.005)
    assert a["reference_check"]["passed"] is True


def test_utf8_comma_csv(client, datapack_bytes):
    data = _sheet_csv(datapack_bytes, 1, delimiter=",", decimal_comma=False, encoding="utf-8-sig")
    r = client.post("/api/enterprises/astana-beton-prom/import", files={"file": ("log.csv", data, "text/csv")})
    assert r.status_code == 200, r.text
    ent = client.get("/api/enterprises/astana-beton-prom").json()
    assert len(ent["log"]) == 44


def test_defect_rate_in_percent_is_normalised(client):
    rows = ["Дата;Смена;Выпуск план (м²);Выпуск факт (м²);Доля брака (%)",
            "01.10.2026;Смена 1;800;800;2", "02.10.2026;Смена 1;800;790;7", "ИТОГО;;1600;1590;"]
    r = client.post("/api/enterprises/astana-beton-prom/import",
                    files={"file": ("pct.csv", "\n".join(rows).encode("utf-8"), "text/csv")})
    assert r.status_code == 200, r.text
    assert any("процентах" in m for m in r.json()["messages"])
    log = client.get("/api/enterprises/astana-beton-prom").json()["log"]
    assert log[1]["defect"] == pytest.approx(55.3)


def test_bad_files_get_clear_errors(client):
    r = client.post("/api/import", files={"file": ("x.txt", b"hello world", "text/plain")})
    assert r.status_code == 400 and "не найдено" in r.json()["detail"]
    r = client.post("/api/import", files={"file": ("old.xls", b"\xd0\xcf\x11", "application/vnd.ms-excel")})
    assert r.status_code == 400 and ".xlsx" in r.json()["detail"]
    r = client.post("/api/import", files={"file": ("broken.xlsx", b"not a zip", "application/octet-stream")})
    assert r.status_code == 400


def test_metal_and_mill_templates(datapack_bytes):
    ents, _ = enterprises_from_file(datapack_bytes, "pack.xlsx")
    metal = next(e for e in ents if e.industry == "metal_fabrication")
    mill = next(e for e in ents if e.industry == "flour_mill")
    assert [n.name for n in metal.nodes] == ["Резка", "Сварка", "Покраска"]
    assert len(mill.nodes) == 3
    am, ai = analyze(metal), analyze(mill)
    assert am["energy"]["value"] == pytest.approx(3827 / 7.9, rel=1e-3)
    assert next(n for n in am["nodes"] if n["is_bottleneck"])["name"] == "Сварка"
    assert "product.price" in am["missing_inputs"]  # prices are entered by hand
    assert any(x["date_from"] == "2026-10-03" for x in ai["anomalies"])


# ---------------------------------------------------------------- live / Pro mode

def test_webhook_detects_emulator_alarm(client, emulator):
    states = []
    for tick in range(1, 5):
        payload = emulator.generate_payload("node_2_vibropress", anomaly=tick >= 3)
        r = client.post("/webhook", json=payload)
        assert r.status_code == 200
        states.append(r.json())
    assert states[0]["state"] in ("OK", "WARNING") and states[1]["state"] in ("OK", "WARNING")
    alarm = states[2]
    assert alarm["state"] == "ALARM"
    metrics = {a["metric"] for a in alarm["alarms"]}
    assert {"temperature_c", "vibration_mm_s", "throughput_per_hour"} <= metrics
    assert alarm["impact"]["pace_loss_kzt_per_hour"] > 0
    ent = client.get("/api/enterprises/astana-beton-prom").json()
    assert next(n for n in ent["nodes"] if n["id"] == "node_2_vibropress")["mode"] == "live"


def test_webhook_rejects_bad_payloads(client):
    assert client.post("/webhook", content=b"{oops").status_code == 400
    assert client.post("/webhook", json={"node_id": "node_2_vibropress"}).status_code == 422
    r = client.post("/webhook", json={"node_id": "n", "metrics": {"temperature_c": "hot"}})
    assert r.status_code == 422 and "числом" in r.json()["detail"]


# ---------------------------------------------------------------- company accounts

def test_portal_requires_login_but_webhook_does_not(anon, emulator):
    assert anon.get("/api/enterprises").status_code == 401
    assert anon.get("/api/enterprises/astana-beton-prom/analysis").status_code == 401
    assert anon.get("/api/live/stream").status_code == 401
    r = anon.post("/webhook", json=emulator.generate_payload("node_2_vibropress", anomaly=True))
    assert r.status_code == 200 and r.json()["state"] == "ALARM"


def test_accounts_are_isolated(anon):
    from fastapi.testclient import TestClient

    from app.main import app

    r = anon.post("/api/auth/register", json={"company": "ТОО «Тест»", "login": "test-co", "password": "secret-123"})
    assert r.status_code == 201, r.text
    assert anon.get("/api/enterprises").json() == []
    assert anon.get("/api/enterprises/astana-beton-prom").status_code == 404  # demo's plant is not visible
    ids = anon.post("/api/demo/reset").json()["enterprises"]
    assert "astana-beton-prom" not in ids and len(ids) == 3  # own copies of the data pack
    own = next(i for i in ids if i.startswith("astana-beton-prom"))
    a = anon.get(f"/api/enterprises/{own}/analysis").json()
    assert a["total_loss_kzt"] == pytest.approx(REFERENCE_TOTAL, rel=0.005) and a["reference_check"]["passed"]
    with TestClient(app) as demo:
        demo.post("/api/auth/login", json={"login": "demo", "password": "demo2026"})
        demo_ids = [e["id"] for e in demo.get("/api/enterprises").json()]
        assert "astana-beton-prom" in demo_ids and own not in demo_ids
        assert demo.get(f"/api/enterprises/{own}").status_code == 404


def test_login_errors(anon):
    assert anon.post("/api/auth/login", json={"login": "demo", "password": "wrong"}).status_code == 401
    r = anon.post("/api/auth/register", json={"company": "X Co", "login": "demo", "password": "123456"})
    assert r.status_code == 422 and "уже" in r.json()["detail"]
    r = anon.post("/api/auth/register", json={"company": "X Co", "login": "new-co", "password": "123"})
    assert r.status_code == 422 and "6" in r.json()["detail"]
    anon.post("/api/auth/login", json={"login": "demo", "password": "demo2026"})
    assert anon.get("/api/auth/me").json()["login"] == "demo"
    anon.post("/api/auth/logout")
    assert anon.get("/api/auth/me").status_code == 401


# ---------------------------------------------------------------- what-if

def test_whatif_reacts_to_parameters(client):
    url = "/api/enterprises/astana-beton-prom/whatif"
    base = client.post(url, json={}).json()
    pricier = client.post(url, json={"material_cost": 2100}).json()
    assert pricier["profit"] < base["profit"] and pricier["unit_cost"] > base["unit_cost"]
    big = client.post(url, json={"volume": 60000}).json()
    assert big["warnings"]  # more than two shifts can produce
    three = client.post(url, json={"volume": 60000, "shifts": 3}).json()
    assert three["good"] > big["good"]
    plan = client.post(url, json=base["presets"]["plan"]).json()
    assert plan["profit"] - base["profit"] == pytest.approx(REFERENCE_TOTAL, rel=0.08)
    assert client.post(url, json={"shifts": 7}).status_code == 422


def test_tariff_zone_split():
    t = Tariff(day_rate=40.19, night_rate=14.5, night_start=23, night_end=7)
    assert zone_split(16, 8, t) == (7, 1)  # second shift: last hour is night
    assert zone_split(23, 6, t) == (0, 6)
    assert zone_split(8, 6, t) == (6, 0)
