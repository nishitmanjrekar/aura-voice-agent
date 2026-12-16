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
          "admin": Limiter(20), "catalog": Limiter(60)}


def limit(name, request: Request):
    if not limits[name].allow(request.client.host if request.client else "?"):
        raise HTTPException(429, "rate_limited")


app = FastAPI(title="Aura Voice Agent API")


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


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    approve: bool
    note: str = Field(min_length=1, max_length=500)


def staff(request, token):
    limit("admin", request)
    if len(ADMIN_TOKEN) < 16 or not hmac.compare_digest(token.encode(), ADMIN_TOKEN.encode()):
        raise HTTPException(401, "unauthorized")


@app.get("/admin")
def admin_page():
    return FileResponse(Path(__file__).parent / "static" / "admin.html")


@app.get("/admin/escalations")
def escalations(request: Request, x_admin_token: str = Header("")):
    staff(request, x_admin_token)
    return support.escalations()


@app.post("/admin/escalations/{escalation_id}")
def decide(escalation_id: str, body: Decision, request: Request, x_admin_token: str = Header("")):
    staff(request, x_admin_token)
    return support.decide(escalation_id, body.approve, body.note)
