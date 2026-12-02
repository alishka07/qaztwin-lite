"""FastAPI app: REST API for the portal, the IoT webhook, SSE stream and the static web UI.

Every portal endpoint works inside the logged-in company account (cookie session, app/auth.py).
The device endpoint /webhook is open so sensors and iot_emulator.py can post without a login.
"""
from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from typing import Literal, Optional

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError

from . import auth, importer, store
from .ai import llm
from .ai.context import advisor_context, apply_extraction, guess_node
from .ai.schemas import DocumentExtraction
from .config import (DEFAULT_THRESHOLDS, INDUSTRY_NAMES, REFERENCE_DATAPACK, REFERENCE_ENTERPRISE_ID, STATIC_DIR,
                     load_benchmarks)
from .engine import economics, metrics
from .engine.analysis import analyze
from .live import TelemetryError, hub
from .models import Enterprise
from .templates import PRODUCT_UNITS, apply_defaults, starter_nodes

MAX_UPLOAD = 15 * 1024 * 1024
Account = Depends(auth.current_account)


def load_datapack(owner: str, reset: bool = False) -> list[str]:
    """Import the organisers' data pack into an account (three enterprises). reset=True replaces old copies."""
    if reset:
        for e in store.list_enterprises():
            if e.owner == owner and any(s.get("file") == REFERENCE_DATAPACK.name for s in e.sources):
                hub.stop_simulation(e.id)
                hub.reset(e.id)
                hub.invalidate(e.id)
                store.delete(e.id)
    ents, _ = importer.enterprises_from_file(REFERENCE_DATAPACK.read_bytes(), REFERENCE_DATAPACK.name, owner=owner)
    for e in ents:
        store.save(e)
    return [e.id for e in ents]


@asynccontextmanager
async def lifespan(_app: FastAPI):
    auth.ensure_demo()
    for e in store.list_enterprises():  # data created before accounts existed belongs to the demo account
        if e.owner is None:
            e.owner = auth.DEMO_LOGIN
            store.save(e)
    if store.get(REFERENCE_ENTERPRISE_ID) is None and REFERENCE_DATAPACK.exists():
        load_datapack(auth.DEMO_LOGIN)
    yield
    for ent_id in list(hub.sim_tasks):
        hub.stop_simulation(ent_id)


app = FastAPI(title="QazTwin Lite — цифровой двойник без дорогого оборудования", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


def _get(ent_id: str, acc: dict) -> Enterprise:
    ent = store.get(ent_id)
    if ent is None or ent.owner != acc["login"]:
        raise HTTPException(404, f"Предприятие «{ent_id}» не найдено в вашем аккаунте.")
    return ent


async def _read_upload(file: UploadFile) -> bytes:
    data = await file.read()
    if len(data) > MAX_UPLOAD:
        raise HTTPException(413, "Файл больше 15 МБ.")
    if not data:
        raise HTTPException(400, "Файл пустой.")
    return data


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/health")
def health():
    return {"status": "ok"}


@app.get("/api/meta")
def meta():
    return {"industries": INDUSTRY_NAMES, "units": PRODUCT_UNITS, "benchmarks": load_benchmarks(),
            "default_thresholds": DEFAULT_THRESHOLDS, "reference_id": REFERENCE_ENTERPRISE_ID,
            "demo_login": auth.DEMO_LOGIN, "demo_password": auth.DEMO_PASSWORD,
            "ai": {"configured": llm.is_configured(), "model": llm.model_name()}}


# ------------------------------------------------------------------ accounts

class LoginBody(BaseModel):
    login: str = Field(..., max_length=60)
    password: str = Field(..., max_length=200)


class RegisterBody(LoginBody):
    company: str = Field(..., max_length=120)


def _with_session(acc: dict, response: Response) -> dict:
    response.set_cookie(auth.COOKIE, auth.make_token(acc["login"]), max_age=auth.SESSION_TTL,
                        httponly=True, samesite="lax", path="/")
    return acc


@app.post("/api/auth/register", status_code=201)
def register(body: RegisterBody, response: Response):
    try:
        acc = auth.register(body.login, body.password, body.company)
    except auth.AuthError as e:
        raise HTTPException(422, str(e))
    return _with_session(acc, response)


@app.post("/api/auth/login")
def login(body: LoginBody, response: Response):
    acc = auth.authenticate(body.login, body.password)
    if acc is None:
        raise HTTPException(401, "Неверный логин или пароль.")
    return _with_session(acc, response)


@app.post("/api/auth/logout")
def logout(response: Response):
    response.delete_cookie(auth.COOKIE, path="/")
    return {"ok": True}


@app.get("/api/auth/me")
def me(acc: dict = Account):
    return acc


# ------------------------------------------------------------------ enterprises

class NewEnterprise(BaseModel):
    name: str = Field(..., min_length=2, max_length=120)
    industry: Literal["concrete_jbi", "metal_fabrication", "flour_mill", "custom"] = "custom"


@app.get("/api/enterprises")
def list_enterprises(acc: dict = Account):
    return [{"id": e.id, "name": e.name, "industry": e.industry, "industry_name": INDUSTRY_NAMES.get(e.industry),
             "nodes": len(e.nodes), "records": len(e.log)}
            for e in store.list_enterprises() if e.owner == acc["login"]]


@app.post("/api/enterprises", status_code=201)
def create_enterprise(body: NewEnterprise, acc: dict = Account):
    ent = Enterprise(id=store.unique_id(body.name), name=body.name.strip(), owner=acc["login"],
                     industry=body.industry, product={"unit": PRODUCT_UNITS[body.industry]},
                     nodes=starter_nodes(body.industry))
    apply_defaults(ent)
    return store.save(ent)


@app.get("/api/enterprises/{ent_id}")
def get_enterprise(ent_id: str, acc: dict = Account):
    return _get(ent_id, acc)


@app.put("/api/enterprises/{ent_id}")
async def update_enterprise(ent_id: str, request: Request, acc: dict = Account):
    old = _get(ent_id, acc)
    try:
        body = await request.json()
        if not isinstance(body, dict):
            raise HTTPException(400, "Ожидался JSON-объект.")
        body["id"], body["owner"] = ent_id, old.owner
        body.setdefault("log", [r.model_dump() for r in old.log])
        ent = Enterprise.model_validate(body)
    except json.JSONDecodeError:
        raise HTTPException(400, "Некорректный JSON.")
    except ValidationError as e:
        errs = "; ".join(f"{'.'.join(str(x) for x in err['loc'])}: {err['msg']}" for err in e.errors()[:5])
        raise HTTPException(422, f"Проверьте поля: {errs}")
    ids = [n.id for n in ent.nodes]
    if len(set(ids)) != len(ids):
        raise HTTPException(422, "У узлов цепочки должны быть разные id.")
    if not ent.nodes:
        raise HTTPException(422, "В цепочке должен быть хотя бы один узел.")
    apply_defaults(ent)
    hub.invalidate(ent_id)
    return store.save(ent)


@app.delete("/api/enterprises/{ent_id}")
def delete_enterprise(ent_id: str, acc: dict = Account):
    _get(ent_id, acc)
    hub.stop_simulation(ent_id)
    store.delete(ent_id)
    hub.reset(ent_id)
    return {"deleted": ent_id}


@app.post("/api/demo/reset")
def demo_reset(acc: dict = Account):
    ids = load_datapack(acc["login"], reset=True)
    return {"enterprises": ids, "message": "Предприятия дата-пака Astana Hub загружены в аккаунт заново."}


class ModeBody(BaseModel):
    mode: Literal["manual", "live"]


@app.post("/api/enterprises/{ent_id}/nodes/{node_id}/mode")
def set_mode(ent_id: str, node_id: str, body: ModeBody, acc: dict = Account):
    ent = _get(ent_id, acc)
    node = ent.node(node_id)
    if node is None:
        raise HTTPException(404, "Узел не найден.")
    node.mode = body.mode
    store.save(ent)
    return {"node_id": node_id, "mode": node.mode}


# ------------------------------------------------------------------ import

@app.post("/api/import")
async def import_new(file: UploadFile = File(...), acc: dict = Account):
    data = await _read_upload(file)
    try:
        ents, msgs = importer.enterprises_from_file(data, file.filename or "upload", owner=acc["login"])
    except importer.ImportErrorUser as e:
        raise HTTPException(400, str(e))
    for e in ents:
        store.save(e)
        hub.invalidate(e.id)
    return {"enterprises": [{"id": e.id, "name": e.name} for e in ents], "messages": msgs}


@app.post("/api/enterprises/{ent_id}/import")
async def import_into(ent_id: str, file: UploadFile = File(...), acc: dict = Account):
    ent = _get(ent_id, acc)
    data = await _read_upload(file)
    try:
        msgs = importer.merge_file_into(ent, data, file.filename or "upload")
    except importer.ImportErrorUser as e:
        raise HTTPException(400, str(e))
    store.save(ent)
    hub.invalidate(ent_id)
    return {"enterprise": {"id": ent.id, "name": ent.name}, "messages": msgs}


# ------------------------------------------------------------------ analysis and what-if

@app.get("/api/enterprises/{ent_id}/analysis")
def get_analysis(ent_id: str, acc: dict = Account):
    return analyze(_get(ent_id, acc))


class WhatIf(BaseModel):
    price: Optional[float] = Field(None, ge=0)
    material_cost: Optional[float] = Field(None, ge=0)
    volume: Optional[float] = Field(None, ge=0)
    shifts: Optional[int] = Field(None, ge=1, le=3)
    downtime_h: Optional[float] = Field(None, ge=0, le=24)
    defect_rate: Optional[float] = Field(None, ge=0, le=0.95)
    night_cycles: Optional[int] = Field(None, ge=0, le=4)
    idle_preheat: Optional[bool] = None
    tariff_day: Optional[float] = Field(None, ge=0)


@app.post("/api/enterprises/{ent_id}/whatif")
def whatif(ent_id: str, body: WhatIf, acc: dict = Account):
    ent = _get(ent_id, acc)
    st = metrics.log_stats(ent)
    res = economics.simulate(ent, st, body.model_dump(exclude_none=True))
    if not res.get("ok"):
        raise HTTPException(422, {"message": "Для расчёта заполните профиль", "missing": res.get("missing", [])})
    base = economics.simulate(ent, st)
    res["baseline"] = {k: base[k] for k in ("profit", "unit_cost", "margin_per_unit", "break_even_units", "revenue",
                                            "total_cost", "good")}
    res["presets"] = {"baseline": base["baseline_params"],
                      "plan": {**base["baseline_params"],
                               **{k: v for k, v in economics.recommended_overrides(ent, st).items() if v is not None}}}
    return res


# ------------------------------------------------------------------ AI integration points

@app.get("/api/ai/status")
def ai_status():
    return {"configured": llm.is_configured(), "model": llm.model_name()}


@app.post("/api/enterprises/{ent_id}/documents")
async def extract_document(ent_id: str, file: UploadFile = File(...), node_id: Optional[str] = Form(None),
                           acc: dict = Account):
    ent = _get(ent_id, acc)
    data = await _read_upload(file)
    name = (file.filename or "").lower()
    mime = file.content_type or ("application/pdf" if name.endswith(".pdf") else "image/png")
    if not (name.endswith((".pdf", ".png", ".jpg", ".jpeg", ".webp")) or mime.startswith("image/")):
        raise HTTPException(400, "Нужен PDF или изображение (PNG/JPG) паспорта или счёта.")
    if not llm.is_configured():
        raise HTTPException(501, llm.NOT_CONFIGURED_MSG)
    try:
        ex = llm.extract_document(data, file.filename or "document", mime)
    except llm.LLMNotConfigured as e:
        raise HTTPException(501, str(e))
    return {"extraction": ex.model_dump(), "suggested_node_id": node_id or guess_node(ent, ex)}


class ApplyBody(BaseModel):
    node_id: Optional[str] = None
    extraction: DocumentExtraction


@app.post("/api/enterprises/{ent_id}/documents/apply")
def apply_document(ent_id: str, body: ApplyBody, acc: dict = Account):
    ent = _get(ent_id, acc)
    try:
        changes = apply_extraction(ent, body.extraction, body.node_id)
    except ValueError as e:
        raise HTTPException(422, str(e))
    apply_defaults(ent)
    store.save(ent)
    hub.invalidate(ent_id)
    return {"changes": changes}


@app.post("/api/enterprises/{ent_id}/advisor")
def advisor(ent_id: str, acc: dict = Account):
    ent = _get(ent_id, acc)
    if not llm.is_configured():
        raise HTTPException(501, llm.NOT_CONFIGURED_MSG)
    a = analyze(ent)
    try:
        res = llm.advise(advisor_context(ent, a))
    except llm.LLMNotConfigured as e:
        raise HTTPException(501, str(e))
    findings = {f["id"]: f for f in a["findings"]}
    out = res.model_dump()
    for r in out["recommendations"]:  # ₸ always comes from the deterministic finding
        f = findings.get(r.get("finding_id") or "")
        r["loss_kzt"] = f["loss_kzt"] if f else None
    return out


@app.get("/api/enterprises/{ent_id}/advisor/context")
def advisor_ctx(ent_id: str, acc: dict = Account):
    ent = _get(ent_id, acc)
    return advisor_context(ent, analyze(ent))


# ------------------------------------------------------------------ Pro mode: live stream

async def _ingest(request: Request):
    try:
        payload = await request.json()
    except Exception:
        return JSONResponse({"status": "error", "detail": "Тело запроса должно быть JSON."}, status_code=400)
    try:
        return hub.ingest(payload)
    except TelemetryError as e:
        return JSONResponse({"status": "error", "detail": str(e)}, status_code=422)


@app.post("/webhook")
async def webhook(request: Request):
    """Device endpoint for sensors and iot_emulator.py (no login, like a real IoT gateway)."""
    return await _ingest(request)


@app.post("/api/live/ingest")
async def live_ingest(request: Request):
    return await _ingest(request)


@app.get("/api/live/state")
def live_state(enterprise_id: str = REFERENCE_ENTERPRISE_ID, acc: dict = Account):
    _get(enterprise_id, acc)
    return hub.state(enterprise_id)


@app.get("/api/live/stream")
async def live_stream(request: Request, enterprise_id: str = REFERENCE_ENTERPRISE_ID, acc: dict = Account):
    _get(enterprise_id, acc)
    q = hub.subscribe(enterprise_id)

    async def events():
        try:
            yield f"data: {json.dumps({'type': 'hello', 'state': hub.state(enterprise_id)}, ensure_ascii=False)}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    ev = await asyncio.wait_for(q.get(), timeout=15)
                    yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
        finally:
            hub.unsubscribe(enterprise_id, q)

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


class SimBody(BaseModel):
    enterprise_id: str = REFERENCE_ENTERPRISE_ID
    kind: Literal["sensor", "camera"] = "sensor"
    interval: float = Field(2.0, ge=0.2, le=30)
    anomaly_after: int = Field(3, ge=1, le=100)
    max_ticks: int = Field(60, ge=1, le=1000)


@app.post("/api/live/simulate")
async def simulate_start(body: SimBody, acc: dict = Account):
    _get(body.enterprise_id, acc)
    hub.start_simulation(body.enterprise_id, body.kind, body.interval, body.anomaly_after, body.max_ticks)
    return {"simulating": True, **body.model_dump()}


class EntBody(BaseModel):
    enterprise_id: str = REFERENCE_ENTERPRISE_ID


@app.post("/api/live/simulate/stop")
async def simulate_stop(body: EntBody, acc: dict = Account):
    _get(body.enterprise_id, acc)
    return {"stopped": hub.stop_simulation(body.enterprise_id)}


@app.post("/api/live/reset")
async def live_reset(body: EntBody, acc: dict = Account):
    ent = _get(body.enterprise_id, acc)
    hub.stop_simulation(body.enterprise_id)
    hub.reset(body.enterprise_id)
    for n in ent.nodes:
        n.mode = "manual"
    store.save(ent)
    return {"reset": body.enterprise_id}
