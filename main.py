import os
from pathlib import Path

from dotenv import load_dotenv
import hmac

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field

# utf-8-sig: Windows editors may add a byte-order mark that would hide the first key
load_dotenv(Path(__file__).parent / ".env", encoding="utf-8-sig")

from agent import gemini_turn
from service import Limiter, SessionBusy, SessionError, Support, demo_enabled, prepare
from store.db import DB
from summary import generate_call_summary

DEMO = demo_enabled(os.getenv("DEMO_MODE"))
db = DB(os.getenv("DATABASE_URL", "aura.db"))
prepare(db, DEMO)


def send_otp(phone, code):
    return code if DEMO else None


support = Support(db, gemini_turn, send_otp)
support.tools.sms_available = DEMO  # no SMS provider is wired in
ADMIN_TOKEN = os.getenv("ADMIN_TOKEN", "")
limits = {"session": Limiter(10), "turn": Limiter(20), "confirm": Limiter(10),
          "admin": Limiter(20), "admin_fail": Limiter(5), "catalog": Limiter(60)}


def client_ip(request: Request) -> str:
    if demo_enabled(os.getenv("TRUST_PROXY")):
        xff = request.headers.get("x-forwarded-for", "")
        if xff:
            return xff.split(",")[0].strip()
    return request.client.host if request.client else "?"


def limit(name, request: Request):
    if not limits[name].allow(client_ip(request)):
        raise HTTPException(429, "rate_limited")


app = FastAPI(title="Aura Voice Agent API")


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Permissions-Policy"] = "camera=(), geolocation=()"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; "
        "script-src 'self' 'unsafe-inline'; "
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
        "font-src 'self' https://fonts.gstatic.com; "
        "img-src 'self' data:; "
        "connect-src 'self'; "
        "frame-ancestors 'none'"
    )
    return response


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")
    session_id: str = Field(max_length=64)


class Turn(Strict):
    message: str = Field(min_length=1, max_length=1000)


class Confirm(Strict):
    request_id: str = Field(max_length=64)


def guard(fn, *args):
    try:
        return fn(*args)
    except SessionError:
        raise HTTPException(404, "session_expired")
    except SessionBusy:
        raise HTTPException(409, "session_busy")


@app.get("/")
def home():
    return FileResponse(Path(__file__).parent / "static" / "index.html")


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/products")
def products(request: Request, query: str = "", category: str = "", max_price: str = ""):
    limit("catalog", request)
    return support.catalog(query=query, category=category, max_price=max_price)


@app.post("/session")
def session(request: Request):
    limit("session", request)
    return {"session_id": support.new_session()}


@app.post("/chat/turn")
def turn(body: Turn, request: Request):
    limit("turn", request)
    return guard(support.turn, body.session_id, body.message)


@app.post("/chat/confirm")
def confirm(body: Confirm, request: Request):
    limit("confirm", request)
    return guard(support.confirm, body.session_id, body.request_id)


@app.post("/chat/end")
def end(body: Strict, request: Request):
    limit("turn", request)
    transcript = guard(support.transcript, body.session_id)
    return {"transcript": transcript, "structured_summary": generate_call_summary(transcript)}


STAFF_MANAGER_TOKEN = os.getenv("STAFF_MANAGER_TOKEN", "")
STAFF_AGENT_TOKEN = os.getenv("STAFF_AGENT_TOKEN", "")

ROLE_PERMISSIONS = {
    "admin": ["view_all", "close_messages", "decide_requests", "process_refunds"],
    "manager": ["view_all", "close_messages", "decide_requests", "process_refunds"],
    "agent": ["view_all", "close_messages"],
}


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    approve: bool
    note: str = Field(min_length=1, max_length=500)


class RefundAction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    note: str = Field(default="", max_length=300)


def staff(request: Request, token: str, allowed_roles=None) -> str:
    limit("admin", request)
    ip = client_ip(request)
    if limits["admin_fail"].blocked(ip):
        raise HTTPException(429, "too_many_failed_attempts")
    candidates = [
        ("admin", ADMIN_TOKEN or os.getenv("ADMIN_TOKEN", "")),
        ("manager", STAFF_MANAGER_TOKEN or os.getenv("STAFF_MANAGER_TOKEN", "")),
        ("agent", STAFF_AGENT_TOKEN or os.getenv("STAFF_AGENT_TOKEN", "")),
    ]
    matched_role = None
    for role, configured in candidates:
        if len(configured) >= 16 and hmac.compare_digest(token.encode(), configured.encode()):
            matched_role = role
    if not matched_role:
        limits["admin_fail"].allow(ip)
        support.audit_staff_auth_fail(ip)
        raise HTTPException(401, "unauthorized")
    if allowed_roles and matched_role not in allowed_roles:
        raise HTTPException(403, "forbidden_for_role")
    return matched_role


@app.get("/admin")
def admin_page():
    return FileResponse(Path(__file__).parent / "static" / "admin.html")


@app.get("/admin/me")
def admin_me(request: Request, x_admin_token: str = Header("")):
    role = staff(request, x_admin_token)
    return {"role": role, "permissions": ROLE_PERMISSIONS[role]}


@app.get("/admin/overview")
def admin_overview(request: Request, x_admin_token: str = Header("")):
    staff(request, x_admin_token)
    return support.admin_overview()


@app.get("/admin/escalations")
def escalations(request: Request, status: str = "open", q: str = "", x_admin_token: str = Header("")):
    staff(request, x_admin_token)
    return support.escalations(status=status, q=q)


@app.post("/admin/escalations/{escalation_id}")
def decide(escalation_id: str, body: Decision, request: Request, x_admin_token: str = Header("")):
    role = staff(request, x_admin_token)
    info = support.escalation_info(escalation_id)
    if info and info.get("request_id") and role not in ("admin", "manager"):
        raise HTTPException(403, "forbidden_for_role")
    return support.decide(escalation_id, body.approve, body.note, actor=f"staff:{role}")


@app.get("/admin/requests")
def admin_requests(request: Request, status: str = "", kind: str = "", q: str = "", x_admin_token: str = Header("")):
    staff(request, x_admin_token)
    return support.admin_requests(status=status, kind=kind, q=q)


@app.post("/admin/refunds/{refund_id}/process")
def admin_process_refund(refund_id: str, body: RefundAction, request: Request, x_admin_token: str = Header("")):
    role = staff(request, x_admin_token, allowed_roles={"admin", "manager"})
    return support.process_refund(refund_id, body.note, actor=f"staff:{role}")


@app.get("/admin/orders")
def admin_orders(request: Request, status: str = "", q: str = "", x_admin_token: str = Header("")):
    staff(request, x_admin_token)
    return support.admin_orders(status=status, q=q)


@app.get("/admin/customers")
def admin_customers(request: Request, q: str = "", x_admin_token: str = Header("")):
    staff(request, x_admin_token)
    return support.admin_customers(q=q)


@app.get("/admin/audit-logs")
def admin_audit_logs(request: Request, action: str = "", q: str = "", x_admin_token: str = Header("")):
    staff(request, x_admin_token)
    return support.admin_audit_logs(action=action, q=q)
