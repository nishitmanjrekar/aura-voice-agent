"""Sessions, history and tool dispatch. Framework-free so it is testable offline."""
import json
import logging
import threading
import time
from datetime import datetime, timedelta, timezone

from store.seed import seed
from store.tools import OrderTools

log = logging.getLogger("uvicorn.error")
BUILD = "v6"


def demo_enabled(value):
    return (value or "").strip().lower() in ("1", "true", "yes")


def prepare(db, demo):
    """Migrate, seed demo data if asked, and report what the server will use."""
    db.create_schema()
    if demo and not db.one("SELECT 1 FROM customers"):
        seed(db, datetime.now(timezone.utc))
    count = db.one("SELECT COUNT(*) AS n FROM products")["n"]
    db.commit()
    log.info("Aura build %s. DEMO_MODE=%s, products in database: %s", BUILD, "on" if demo else "off", count)
    if not count:
        log.warning("Catalogue is empty. Set DEMO_MODE=1 and restart to load demo data.")
    return count


NEXT_STEP = ("Staff approval is needed, so create the request: call propose_request (ask which"
             " option first if there are several). Do not call escalate instead.")
BUSY_REPLY = ("The assistant is temporarily unavailable because it reached its request limit."
              " Please try again in a minute. Anything already on screen is kept.")
UNAVAILABLE_REPLY = ("The AI service is temporarily experiencing high demand."
                     " Please try again in a moment. Anything already on screen is kept.")
SHOWN = {"products", "items", "requests", "escalated", "request_id"}  # what the page renders


def rate_limited(error):
    return getattr(error, "code", None) == 429 or "RESOURCE_EXHAUSTED" in str(error)


def service_unavailable(error):
    code = getattr(error, "code", None)
    msg = str(error)
    return code in (502, 503, 504) or "UNAVAILABLE" in msg or "Service Unavailable" in msg


class SessionError(Exception):
    pass


class SessionBusy(Exception):
    pass


class Limiter:
    """In-memory sliding window, per process."""
    def __init__(self, limit, seconds=60, clock=time.monotonic):
        self.limit, self.seconds, self.clock = limit, seconds, clock
        self.hits, self.lock = {}, threading.Lock()

    def allow(self, key):
        with self.lock:
            now = self.clock()
            if len(self.hits) > 10000:
                self.hits = {k: v for k, v in self.hits.items() if now - v[-1] < self.seconds}
            recent = [t for t in self.hits.get(key, []) if now - t < self.seconds]
            ok = len(recent) < self.limit
            self.hits[key] = recent + [now] if ok else recent
            return ok

    def blocked(self, key):
        with self.lock:
            now = self.clock()
            recent = [t for t in self.hits.get(key, []) if now - t < self.seconds]
            return len(recent) >= self.limit


class Support:
    def __init__(self, db, llm, send_otp, clock=None):
        self._outbox, self._busy = None, set()

        def send(phone, code):  # returns a code only in demo mode
            self._outbox = send_otp(phone, code)

        self.tools = OrderTools(db, send, **({"clock": clock} if clock else {}))
        self.db, self.llm = db, llm
        self.lock = threading.RLock()  # one shared connection: serialise access

    def _locked(self, fn, *args):
        with self.lock:
            self.db.ensure()
            try:
                result = fn(*args)
                self.db.commit()
                return result
            except Exception:
                self.db.rollback()
                raise

    def _history(self, sid):
        row = self.db.one("SELECT history, created_at FROM sessions WHERE id=?", sid)
        if row:
            created = row["created_at"]
            if isinstance(created, str):
                created = datetime.fromisoformat(created)
            if self.tools.clock() - created <= timedelta(minutes=30):
                return json.loads(row["history"])
        raise SessionError

    def new_session(self):
        return self._locked(self.tools.new_session)

    def turn(self, sid, text):
        with self.lock:
            if sid in self._busy:
                raise SessionBusy
            self._busy.add(sid)
        try:
            return self._turn(sid, text)
        finally:
            with self.lock:
                self._busy.discard(sid)

    def _turn(self, sid, text):
        history = self._locked(self._history, sid)
        cards = []
        unfiled = set()  # items needing staff approval with no request created yet
        read_cache = {}
        read_only_tools = {"search_products", "list_orders", "list_requests", "check_eligibility"}

        def call(name, args):
            self._outbox = None
            out = self.tools.call(sid, name, args)
            return out, self._outbox  # read under the same lock

        def run_tool(name, args):
            if name == "escalate" and unfiled:
                return {"error": "create_request_first", "next_step": NEXT_STEP,
                        "item_ids": sorted(unfiled)}
            cache_key = None
            if name in read_only_tools:
                cache_key = (name, json.dumps(args or {}, sort_keys=True, default=str))
                if cache_key in read_cache:
                    return read_cache[cache_key]
            try:
                out, code = self._locked(call, name, args)
            except Exception:
                log.exception("tool %s failed", name)
                return {"error": "tool_failed"}
            log.info("tool %s: %s", name, out.get("error", "ok"))
            if name == "check_eligibility" and out.get("needs_human") and out.get("options"):
                unfiled.add(args.get("item_id"))
                out = {**out, "next_step": NEXT_STEP}
            if name == "propose_request" and "request_id" in out:
                unfiled.discard(args.get("item_id"))
            if "error" not in out and SHOWN & out.keys():
                cards.append(out)
            if code:
                cards.append({"demo_otp": code})  # never sent to the model
            if cache_key is not None and "error" not in out:
                read_cache[cache_key] = out
            return out

        limited = False
        unavailable = False
        failed = False
        try:
            reply = self.llm(history, text, run_tool)
        except Exception as error:
            failed = True
            log.exception("model turn failed (%s)", type(error).__name__)
            limited = rate_limited(error)
            unavailable = not limited and service_unavailable(error)
            if limited:
                reply = BUSY_REPLY
            elif unavailable:
                reply = UNAVAILABLE_REPLY
            else:
                reply = "I couldn't finish that. Please check the cards or try again."
        if not failed:
            new = [{"role": "user", "text": text}, {"role": "model", "text": reply}]
            self._locked(self._append, sid, new)
        return {
            "reply": reply,
            "cards": cards,
            **({"rate_limited": True} if limited else {}),
            **({"unavailable": True} if unavailable else {}),
        }

    def _append(self, sid, new):
        for _ in range(5):  # compare-and-set, safe across processes too
            old = self.db.one("SELECT history FROM sessions WHERE id=?", sid)["history"]
            merged = json.dumps((json.loads(old) + new)[-40:])
            if self.db.run("UPDATE sessions SET history=? WHERE id=? AND history=?",
                           merged, sid, old).rowcount:
                return
            self.db.commit()
        raise SessionBusy

    def confirm(self, sid, request_id):
        self._locked(self._history, sid)
        try:
            return self._locked(self.tools.confirm_request, sid, request_id)
        except self.db.integrity_error:
            return {"error": "no_longer_eligible"}

    def catalog(self, query="", category="", max_price=""):
        return self._locked(self.tools.search_products, "", query, category, max_price)

    def escalations(self, status="open", q=""):
        return self._locked(self.tools.open_escalations, status, q)

    def escalation_info(self, escalation_id):
        return self._locked(self.tools.get_escalation, escalation_id)

    def decide(self, escalation_id, approve, note, actor="staff"):
        try:
            return self._locked(self.tools.decide, escalation_id, approve, note, actor)
        except self.db.integrity_error:
            return {"error": "cannot_apply"}

    def admin_overview(self):
        return self._locked(self.tools.admin_overview)

    def admin_customers(self, q=""):
        return self._locked(self.tools.admin_customers, q)

    def admin_orders(self, status="", q=""):
        return self._locked(self.tools.admin_orders, status, q)

    def admin_requests(self, status="", kind="", q=""):
        return self._locked(self.tools.admin_requests, status, kind, q)

    def process_refund(self, refund_id, note="", actor="staff"):
        return self._locked(self.tools.process_refund, refund_id, note, actor)

    def admin_audit_logs(self, action="", q="", limit=100):
        return self._locked(self.tools.admin_audit_logs, action, q, limit)

    def audit_staff_auth_fail(self, ip: str):
        self._locked(self.tools._log, "staff_auth", "admin_auth_failed", f"ip:{ip[:45]}")

    def transcript(self, sid):
        return [{"speaker": "Customer" if m["role"] == "user" else "Aria", "text": m["text"]}
                for m in self._locked(self._history, sid)]
