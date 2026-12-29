# main.py
"""ReproJourney FastAPI 应用入口。

启动：
    uvicorn main:app --reload --port 8000
"""
import logging
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Literal, Optional
from uuid import UUID, uuid4
from pathlib import Path

from fastapi import FastAPI, UploadFile, File, Form, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from agents import orchestrator as orchestrator
from api import audit_routes, auth_routes, demo_routes, flow_routes, handoff_routes, records_routes
from api.role_split import role_split
from api.session import authorize
from db.connection import close_pool, get_pool, healthcheck
from repositories.pending_update_repo import PendingUpdateRepository
from repositories.state_loader import UserNotFoundError, get_shared_state

logger = logging.getLogger(__name__)


UPLOAD_DIR = Path("uploads")
UPLOAD_TYPES = {".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"}
MAX_UPLOAD_BYTES = 15 * 1024 * 1024
UPLOAD_DIR.mkdir(exist_ok=True)


@asynccontextmanager
async def lifespan(app: FastAPI):
    get_pool()          # 预热连接池
    yield
    close_pool()        # 释放连接池


app = FastAPI(
    title="ReproJourney API",
    version="v0.1",
    lifespan=lifespan,
)

_PAGE_PREFIXES = ("/app", "/clinician-app", "/audit-app", "/portal", "/shared")

# Patient, clinician and auditor each get their own host name and only see their own pages and endpoints (see api/role_split.py).
app.middleware("http")(role_split)


@app.middleware("http")
async def pages_revalidate(request, call_next):
    """The web pages and their scripts are re-checked on every load (cheap 304 when unchanged), so an updated page
    never shows up half old and half new because the browser kept a stale copy."""
    response = await call_next(request)
    if request.url.path.startswith(_PAGE_PREFIXES):
        response.headers["Cache-Control"] = "no-cache"
    return response


# Batch 3A: doctor hand-off (patient + clinician roles) and the auditor's read-only audit API.
app.include_router(auth_routes.router)       # create a profile / log in / log out / sample profile
app.include_router(flow_routes.router)       # interpret / assess risk / is a check due
app.include_router(records_routes.router)   # "My records": list / correct / withdraw / restore
app.include_router(handoff_routes.patient)
app.include_router(handoff_routes.clinician)
app.include_router(audit_routes.router)
app.include_router(demo_routes.router)   # opt-in demo mode (DEMO_AUTOLOGIN=1), loopback only


# ============================================
# 请求模型
# ============================================
class ChatRequest(BaseModel):
    user_id: str
    message: str
    session_id: str | None = None


class ConfirmTargetRequest(BaseModel):
    user_id: str
    confirm_target: dict
    # False = save only (the patient app): the risk check is a separate step she agrees to. True keeps the one-shot behaviour for scripts.
    assess_risk: bool = True


class EditFieldRequest(BaseModel):
    user_id: str
    target_table: str
    target_record_id: str | None = None
    target_field: str
    new_value: str | int | float | bool | dict | list
    session_id: str | None = None


class AgentRunRequest(BaseModel):
    user_id: str
    task: str
    message: str | None = None
    context: dict = Field(default_factory=dict)
    session_id: str | None = None


@app.get("/", include_in_schema=False)
@app.get("/debug", include_in_schema=False)      # the developer page; with the role split on it is closed unless DEBUG_ROUTES=1
async def frontend():
    return FileResponse(Path(__file__).parent / "frontend" / "index.html")


@app.get("/agents", tags=["demo"])
async def list_agents():
    return {"agents": [
        {"id": "agent1", "name": "Journey Orchestrator", "task": "chat"},
        {"id": "agent2", "name": "Health Record", "task": "extract_from_message"},
        {"id": "agent3", "name": "Consultant", "task": "consult"},
        {"id": "agent4", "name": "Risk Assessment", "task": "assess_risk"},
        {"id": "agent5", "name": "Governance / Audit", "task": "query_audit"},
    ]}


@app.post("/agent/run", tags=["demo"])
async def run_agent(req: AgentRunRequest, request: Request):
    authorize(request, req.user_id)
    context = dict(req.context)
    if req.session_id:
        context.setdefault("session_id", req.session_id)
    result = orchestrator.run(
        user_id=req.user_id,
        task=req.task,
        user_message=req.message,
        context=context,
        requested_by="user",
    )
    return result.model_dump(mode="json")


#: Fields the read-only state API leaves out: internal file paths and the
#: free-form consultation context window. OCR raw text never enters the state.
_STATE_API_EXCLUDED_REPORT_FIELDS = {"source_file"}
_STATE_API_EXCLUDED_CONSULTATION_FIELDS = {"context_window"}


@app.get("/users/{user_id}/state", tags=["state"])
def get_user_state(user_id: str, request: Request):
    """Read-only snapshot of one user's SharedUserState for Dashboard/Timeline.

    - 400: user_id is not a UUID
    - 404: no such user
    - 503: a database read failed (never rendered as "no records / no risk")
    A sync ``def`` so FastAPI runs the blocking DB reads in its thread pool.
    """
    authorize(request, user_id)
    try:
        UUID(user_id)
    except ValueError:
        raise HTTPException(400, "user_id must be a UUID")
    try:
        state = get_shared_state(user_id, strict=True)
    except UserNotFoundError:
        raise HTTPException(404, "User not found")
    except Exception as exc:
        logger.exception("State read failed for %s", user_id)
        raise HTTPException(503, "Could not read user state from the database") from exc

    data = state.model_dump(mode="json")
    for report in data["reports"]:
        for name in _STATE_API_EXCLUDED_REPORT_FIELDS:
            report.pop(name, None)
    for item in data["consultation_history"]:
        for name in _STATE_API_EXCLUDED_CONSULTATION_FIELDS:
            item.pop(name, None)
    data["meta"] = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        # Reserved fields: present for a stable shape, not implemented yet.
        "not_implemented": ["mood", "appointments"],
    }
    return data


@app.get("/pending/{user_id}", tags=["demo"])
async def get_pending_updates(user_id: str, request: Request):
    authorize(request, user_id)
    try:
        return {"pending": PendingUpdateRepository().get_pending_by_user(user_id)}
    except Exception as exc:
        raise HTTPException(500, f"Could not load pending updates: {exc}") from exc


class PendingEdit(BaseModel):
    """What she may change on a card before saving it: a symptom's severity and words, or a report's numbers, name and date."""
    severity: Optional[Literal["mild", "moderate", "severe", "unknown"]] = None
    user_description: Optional[str] = Field(default=None, max_length=1000)
    values: Optional[dict[str, float]] = None
    title: Optional[str] = Field(default=None, max_length=120)
    report_date: Optional[str] = None


@app.put("/pending/{user_id}/{pending_id}", tags=["state"])
async def edit_pending(user_id: str, pending_id: str, body: PendingEdit, request: Request):
    """Before she confirms a card: correct it. Only her own pending proposals; reports take numbers/name/date, symptoms severity/words."""
    authorize(request, user_id)
    try:
        UUID(user_id), UUID(pending_id)
    except ValueError:
        raise HTTPException(400, "ids must be UUIDs")
    repo = PendingUpdateRepository()
    row = repo.get_by_id(pending_id)
    if row is None or str(row["user_id"]) != user_id or row["status"] != "pending":
        raise HTTPException(404, {"code": "proposal_not_found", "message": "I could not find that item waiting for your OK."})
    if row["target_table"] == "symptoms":
        words = body.user_description.strip() if body.user_description is not None else None
        row = repo.edit_symptom_proposal(pending_id, user_id, severity=body.severity, description=words or None)
    elif row["target_table"] == "reports" and body.values is not None:
        from services import pending_edit_service
        try:
            row = pending_edit_service.edit_report_proposal(user_id, pending_id, body.values, body.title, body.report_date)
        except pending_edit_service.RecordsError as exc:
            raise HTTPException(exc.status, {"code": exc.code, "message": exc.message}) from exc
    else:
        row = None
    if row is None:
        raise HTTPException(404, {"code": "proposal_not_found", "message": "I could not find that item waiting for your OK."})
    return {"pending_id": str(row["pending_id"]), "new_value": row["new_value"]}


# ============================================
# 入口 1：上传报告
# ============================================
@app.post("/upload")
async def upload_report(
    request: Request,
    user_id: str = Form(...),
    session_id: str = Form(...),
    report_type: str | None = Form(None),
    file: UploadFile = File(...),
):
    authorize(request, user_id)                          # before anything is written to disk
    name = Path(file.filename or "upload").name            # never let a filename pick the folder
    if Path(name).suffix.lower() not in UPLOAD_TYPES:
        raise HTTPException(415, {"code": "unsupported_file", "message": "Please upload a PDF or a picture (JPG, PNG, TIFF, BMP or WEBP)."})
    data = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, {"code": "file_too_large", "message": f"That file is larger than {MAX_UPLOAD_BYTES // (1024 * 1024)} MB."})
    file_path = UPLOAD_DIR / f"{uuid4().hex}_{name}"
    with open(file_path, "wb") as f:
        f.write(data)

    result = orchestrator.run(
        user_id=user_id,
        task="extract_report",
        context={
            "file_path": str(file_path),
            "report_type": report_type,
            "session_id": session_id,
        },
        requested_by="user",
    )
    return result.model_dump()


# ============================================
# 入口 2：chatbox
# ============================================
@app.post("/chat")
async def chat(req: ChatRequest, request: Request):
    authorize(request, req.user_id)
    return orchestrator.run_chat(
        user_id=req.user_id,
        user_message=req.message,
        session_id=req.session_id,
    )


# ============================================
# 确认 / 拒绝 / 取消
# ============================================
@app.post("/confirm")
async def confirm(req: ConfirmTargetRequest, request: Request):
    authorize(request, req.user_id)
    result = orchestrator.run(
        user_id=req.user_id,
        task="confirm_update",
        context={"confirm_target": req.confirm_target, "assess_risk": req.assess_risk},
        requested_by="user",
    )
    return result.model_dump()


@app.post("/reject")
async def reject(req: ConfirmTargetRequest, request: Request):
    authorize(request, req.user_id)
    result = orchestrator.run(
        user_id=req.user_id,
        task="reject_update",
        context={"confirm_target": req.confirm_target},
        requested_by="user",
    )
    return result.model_dump()


@app.post("/cancel")
async def cancel(req: ConfirmTargetRequest, request: Request):
    authorize(request, req.user_id)
    result = orchestrator.run(
        user_id=req.user_id,
        task="cancel_update",
        context={"confirm_target": req.confirm_target},
        requested_by="user",
    )
    return result.model_dump()


# ============================================
# 手动编辑 Profile 字段
# ============================================
@app.post("/profile/edit")
async def edit_profile_field(req: EditFieldRequest, request: Request):
    authorize(request, req.user_id)
    result = orchestrator.run(
        user_id=req.user_id,
        task="update_profile_field",
        context={
            "target_table": req.target_table,
            "target_record_id": req.target_record_id,
            "target_field": req.target_field,
            "new_value": req.new_value,
            "session_id": req.session_id,
        },
        requested_by="user",
    )
    return result.model_dump()


# ============================================
# 健康检查
# ============================================
@app.get("/health")
async def health():
    if not healthcheck():
        raise HTTPException(503, "DB unhealthy")
    return {"status": "ok"}


# ============================================
# Patient web app (static, no build step): http://127.0.0.1:8000/app/
# Mounted last so it never shadows an API route. The older debug page at "/" is unchanged.
# ============================================
app.mount("/app", StaticFiles(directory=Path(__file__).parent / "frontend" / "app", html=True), name="patient_app")

# Clinician console (separate page and role): http://127.0.0.1:8000/clinician-app/  (needs CLINICIAN_TOKEN)
app.mount("/clinician-app", StaticFiles(directory=Path(__file__).parent / "frontend" / "clinician", html=True), name="clinician_app")

# Portal (role chooser) and the small shared demo bar used by every page. Demo mode itself is opt-in (see api/demo_routes.py).
app.mount("/portal", StaticFiles(directory=Path(__file__).parent / "frontend" / "portal", html=True), name="portal")
app.mount("/shared", StaticFiles(directory=Path(__file__).parent / "frontend" / "shared"), name="shared")

# Audit console (separate page and role): http://127.0.0.1:8000/audit-app/  (needs AUDITOR_TOKEN)
app.mount("/audit-app", StaticFiles(directory=Path(__file__).parent / "frontend" / "audit", html=True), name="audit_app")

# ============================================
# 本地运行
# ============================================
if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)
