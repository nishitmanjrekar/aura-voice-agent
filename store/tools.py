"""Order tools. `session_id` is supplied by the server, never by the model."""
import hashlib
import re
import hmac
import secrets
import uuid
from datetime import datetime, timedelta, timezone

from .policy import evaluate


def _id():
    return uuid.uuid4().hex


def _dt(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    return value


def _hash(session_id, code):
    return hashlib.sha256(f"{session_id}:{code}".encode()).hexdigest()


FILLER = {"a", "an", "the", "and", "or", "me", "my", "your", "any", "all", "best", "good",
          "cheap", "recommend", "compare", "option", "options", "product", "products"}

# "under ₹3,000", "below Rs. 3k" (commas are removed first)
BUDGET = re.compile(r"(?:under|below|within|less than|up ?to|max(?:imum)?(?: of)?)\s*"
                    r"(?:₹|rs\.?|inr)?\s*(\d{3,}(?:\.\d+)?|\d+(?:\.\d+)?(?=\s*k\b))"
                    r"\s*(k\b)?(?:\s*rupees)?")


class OrderTools:
    # Only these names can be called by the model. confirm_request is NOT here.
    MODEL_TOOLS = {"start_verification", "verify_otp", "list_orders",
                   "check_eligibility", "propose_request", "escalate",
                   "search_products", "list_requests"}

    def __init__(self, db, send_otp, clock=lambda: datetime.now(timezone.utc)):
        self.db, self.send_otp, self.clock = db, send_otp, clock
        self.sms_available = True

    def new_session(self):
        sid = _id()
        self.db.run("INSERT INTO sessions (id, created_at) VALUES (?,?)",
                    sid, self.clock().isoformat())
        self.db.commit()
        return sid

    def _log(self, sid, action, detail=""):
        self.db.run("INSERT INTO audit_log VALUES (?,?,?,?,?)",
                    _id(), sid, action, detail, self.clock().isoformat())

    def _customer(self, sid):
        row = self.db.one("SELECT customer_id FROM sessions WHERE id=?", sid)
        return row["customer_id"] if row else None

    def _item_by_id(self, item_id):
        """Internal lookup without session filter (used by staff decisions)."""
        return self.db.one(
            "SELECT i.id, i.price_paise, o.status, o.delivered_at, o.order_number, o.payment_method, i.sku, p.name,"
            " p.return_window_days, p.warranty_months FROM order_items i"
            " JOIN orders o ON o.order_number=i.order_number"
            " JOIN products p ON p.sku=i.sku"
            " WHERE i.id=?", item_id)

    def _item(self, sid, item_id):
        """Returns the item only if it belongs to the verified customer."""
        cid = self._customer(sid)
        if not cid:
            return None
        return self.db.one(
            "SELECT i.id, i.price_paise, o.status, o.delivered_at, o.order_number, o.payment_method, i.sku, p.name,"
            " p.return_window_days, p.warranty_months FROM order_items i"
            " JOIN orders o ON o.order_number=i.order_number"
            " JOIN products p ON p.sku=i.sku"
            " WHERE i.id=? AND o.customer_id=?", item_id, cid)

    # --- verification -------------------------------------------------
    def start_verification(self, sid, phone: str):
        if not self.sms_available:
            return {"error": "verification_unavailable",
                    "message": "Verification is not set up on this server. Do not escalate"
                               " unless the customer asks for a person."}
        session = self.db.one("SELECT * FROM sessions WHERE id=?", sid)
        if session is None or session["customer_id"]:
            return {"error": "already_verified"}
        digits = "".join(c for c in phone if c.isdigit())[-10:]
        phone_key = hashlib.sha256(digits.encode()).hexdigest()
        sent_message = {"message": "If that number is registered, a code has been sent."}
        # Three wrong guesses lock the session; a new code never resets the count.
        if session["otp_attempts"] >= 3:
            return {"error": "verification_locked", "needs_human": True}
        # Same number while its code is still good: keep that code.
        if (session["otp_hash"] and session["otp_hash"].startswith(phone_key + ":")
                and self.clock() <= _dt(session["otp_expires_at"])):
            return sent_message
        if self.db.one("SELECT COUNT(*) AS n FROM audit_log WHERE action='otp_requested'"
                       " AND session_id=?", sid)["n"] >= 3:
            return {"error": "too_many_codes", "needs_human": True}
        customer = self.db.one("SELECT id FROM customers WHERE phone=?", digits)
        since = (self.clock() - timedelta(minutes=15)).isoformat()
        sent = self.db.one("SELECT COUNT(*) AS n FROM audit_log WHERE action='otp_requested'"
                           " AND detail=? AND created_at>?", phone_key, since)["n"]
        if sent >= 3:
            return {"error": "too_many_codes", "needs_human": True}
        code = f"{secrets.randbelow(10**6):06d}"
        self.db.run(
            "UPDATE sessions SET pending_customer_id=?, otp_hash=?, otp_expires_at=?"
            " WHERE id=?", customer["id"] if customer else None, f"{phone_key}:{_hash(sid, code)}",
            (self.clock() + timedelta(minutes=5)).isoformat(), sid)
        self._log(sid, "otp_requested", phone_key)
        self.db.commit()
        if customer:
            self.send_otp(digits, code)
        # Same answer either way, so callers cannot discover who is a customer.
        return sent_message

    def verify_otp(self, sid, code: str):
        s = self.db.one("SELECT * FROM sessions WHERE id=?", sid)
        if not s or not s["otp_hash"] or s["otp_attempts"] >= 3:
            return {"verified": False, "needs_human": True}
        if self.db.run("UPDATE sessions SET otp_attempts=otp_attempts+1"
                       " WHERE id=? AND otp_attempts<3", sid).rowcount != 1:
            return {"verified": False, "needs_human": True}
        ok = (s["pending_customer_id"] is not None
              and self.clock() <= _dt(s["otp_expires_at"])
              and hmac.compare_digest(s["otp_hash"].split(":")[-1], _hash(sid, code.strip())))
        if ok:
            self.db.run("UPDATE sessions SET customer_id=pending_customer_id,"
                        " otp_hash=NULL WHERE id=?", sid)
        self._log(sid, "otp_passed" if ok else "otp_failed")
        self.db.commit()
        return {"verified": ok}

    # --- orders and requests ------------------------------------------
    def list_orders(self, sid):
        if not self._customer(sid):
            return {"error": "not_verified"}
        rows = self.db.all(
            "SELECT o.order_number, o.status, i.id AS item_id, p.name AS product,"
            " i.price_paise, o.payment_method, o.carrier, o.tracking_no, o.eta,"
            " o.placed_at, o.delivered_at"
            " FROM orders o JOIN order_items i ON i.order_number=o.order_number"
            " JOIN products p ON p.sku=i.sku WHERE o.customer_id=?"
            " ORDER BY o.placed_at DESC", self._customer(sid))
        items = [dict(r) for r in rows]
        for item in items:  # dates only; PostgreSQL returns datetime objects
            for key in ("placed_at", "delivered_at"):
                item[key] = str(item[key])[:10] if item[key] else None
        return {"items": items}

    def search_products(self, sid, query: str = "", category: str = "", max_price: str = ""):
        rows = [dict(r) for r in self.db.all(
            "SELECT sku, name, category, price_paise, stock, specs, warranty_months,"
            " return_window_days FROM products ORDER BY price_paise")]
        if not rows:
            return {"error": "catalog_empty",
                    "message": "The product catalogue is not loaded. Say it is unavailable,"
                               " not that the product does not exist."}
        categories = sorted({r["category"] for r in rows})
        text = query.lower().replace(",", "")
        limits = [float(m[1]) * (1000 if m[2] else 1) for m in BUDGET.finditer(text)]
        given = re.search(r"(\d+(?:\.\d+)?)\s*(k\b)?", max_price.lower().replace(",", ""))
        if given:
            limits.append(float(given[1]) * (1000 if given[2] else 1))
        words = re.findall(r"[a-z0-9]+", BUDGET.sub(" ", text))
        if category.lower() in categories:
            rows = [r for r in rows if r["category"] == category.lower()]
        else:  # e.g. category="headphones": treat it as a search word
            words += re.findall(r"[a-z0-9]+", category.lower())
        terms = [w[:-1] if len(w) > 3 and w.endswith("s") else w
                 for w in words if w not in FILLER]
        rows = [r for r in rows if all(
            t in f"{r['name']} {r['category']} {r['specs']}".lower() for t in terms)]
        if limits:
            rows = [r for r in rows if r["price_paise"] <= min(limits) * 100]
        return {"products": rows[:8], "available_categories": categories}

    def list_requests(self, sid):
        if not self._customer(sid):
            return {"error": "not_verified"}
        rows = self.db.all(
            "SELECT r.id, r.kind, CASE r.status WHEN 'cancelled' THEN 'rejected'"
            " ELSE r.status END AS status, p.name AS product, f.status AS refund_status,"
            " f.amount_paise AS refund_paise FROM service_requests r"
            " JOIN order_items i ON i.id=r.item_id JOIN orders o ON o.order_number=i.order_number"
            " JOIN products p ON p.sku=i.sku LEFT JOIN refunds f ON f.request_id=r.id"
            " WHERE o.customer_id=? AND (r.status IN ('approved','needs_human') OR"
            " (r.status='cancelled' AND r.confirmed_at IS NOT NULL))", self._customer(sid))
        return {"requests": [dict(r) for r in rows]}

    def check_eligibility(self, sid, item_id: str, reason: str):
        item = self._item(sid, item_id)
        if not item:
            return {"error": "item_not_found"}
        live = self.db.one("SELECT r.status FROM service_requests r JOIN order_items i"
                           " ON i.id=r.item_id WHERE (i.id=? OR (r.kind='cancel' AND i.order_number=?))"
                           " AND r.status IN ('approved','needs_human')", item_id, item["order_number"])
        if live:
            return {"error": "request_already_open", "status": live["status"]}
        return evaluate(
            status=item["status"], delivered_at=_dt(item["delivered_at"]),
            price_paise=item["price_paise"] if item["status"] != "processing" else self.db.one(
                "SELECT SUM(price_paise) AS n FROM order_items WHERE order_number=?",
                item["order_number"])["n"], reason=reason, now=self.clock(),
            return_window_days=item["return_window_days"],
            warranty_months=item["warranty_months"])

    def propose_request(self, sid, item_id: str, kind: str, reason: str):
        verdict = self.check_eligibility(sid, item_id, reason)
        if "error" in verdict:
            return verdict
        if kind not in verdict["options"]:
            return {"error": "not_eligible", "why": verdict["why"]}
        rid = _id()
        # A newer proposal replaces older unconfirmed ones in this session.
        self.db.run("UPDATE service_requests SET status='cancelled'"
                    " WHERE session_id=? AND status='proposed'", sid)
        self.db.run("INSERT INTO service_requests VALUES (?,?,?,?,?,?,?,NULL)",
                    rid, item_id, sid, kind, reason, "proposed",
                    self.clock().isoformat())
        self._log(sid, "request_proposed", rid)
        self.db.commit()
        return {"request_id": rid, "kind": kind, "product": self._item(sid, item_id)["name"], "ask_customer_to_confirm": True,
                "needs_human": verdict["needs_human"]}

    def confirm_request(self, sid, request_id: str):
        """Server-only. Atomic and idempotent: repeats return the first result."""
        claimed = self.db.run(
            "UPDATE service_requests SET confirmed_at=? WHERE id=? AND session_id=?"
            " AND status='proposed' AND confirmed_at IS NULL",
            self.clock().isoformat(), request_id, sid).rowcount
        req = self.db.one("SELECT * FROM service_requests WHERE id=? AND session_id=?",
                          request_id, sid)
        if not claimed:
            if req and req["status"] in ("approved", "needs_human"):
                return {"request_id": request_id, "status": req["status"]}
            return {"error": "nothing_to_confirm"}
        verdict = self.check_eligibility(sid, req["item_id"], req["reason"])
        if "error" in verdict or req["kind"] not in verdict["options"]:
            self.db.rollback()
            return {"error": "no_longer_eligible"}
        item = self._item(sid, req["item_id"])
        human = verdict["needs_human"]
        if not human and not self._fulfil(req, item):
            if req["kind"] != "replacement":
                self.db.rollback()
                return {"error": "no_longer_eligible"}
            human = True  # out of stock
        status = "needs_human" if human else "approved"
        self.db.run("UPDATE service_requests SET status=? WHERE id=?", status, request_id)
        if human:
            self._add_escalation(sid, request_id,
                f"{req['kind']} of {item['name']}, reason {req['reason']},"
                f" rule {verdict['why']}, Rs {item['price_paise'] / 100:.2f}.")
        self._log(sid, f"request_{status}", request_id)
        self.db.commit()
        return {"request_id": request_id, "status": status}

    def _fulfil(self, req, item):
        """Effects of an approval. False means it cannot be applied."""
        if req["kind"] == "replacement":
            return self.db.run("UPDATE products SET stock=stock-1 WHERE sku=? AND stock>0",
                               item["sku"]).rowcount == 1
        if req["kind"] not in ("return", "cancel"):
            return True
        amount = item["price_paise"]
        if req["kind"] == "cancel":  # whole order
            if not self.db.run("UPDATE orders SET status='cancelled' WHERE order_number=?"
                               " AND status='processing'", item["order_number"]).rowcount:
                return False
            amount = self.db.one("SELECT SUM(price_paise) AS n FROM order_items"
                                 " WHERE order_number=?", item["order_number"])["n"]
        if item["payment_method"] == "prepaid" or req["kind"] == "return":
            # Only ever 'pending': this app never moves money.
            self.db.run("INSERT INTO refunds VALUES (?,?,?,'pending')",
                        _id(), req["id"], amount)
        return True

    # --- staff (never exposed to the model) ---------------------------
    def open_escalations(self):
        return [dict(r) for r in self.db.all(
            "SELECT id, request_id, summary FROM escalations WHERE status='open'"
            " ORDER BY created_at LIMIT 100")]

    def decide(self, escalation_id, approve: bool, note: str):
        if not self.db.run("UPDATE escalations SET status='closed', note=?"
                           " WHERE id=? AND status='open'", note, escalation_id).rowcount:
            return {"error": "not_open"}
        req = self.db.one("SELECT r.* FROM service_requests r JOIN escalations e"
                          " ON e.request_id=r.id WHERE e.id=?", escalation_id)
        if req:
            item = self._item_by_id(req["item_id"])
            if approve and (not item or not self._fulfil(req, item)):
                self.db.rollback()
                return {"error": "cannot_apply"}
            self.db.run("UPDATE service_requests SET status=? WHERE id=?",
                        "approved" if approve else "cancelled", req["id"])
        self._log("staff", ("approved" if approve else "rejected") if req else "closed", escalation_id)
        self.db.commit()
        return {"closed": True}

    def _add_escalation(self, sid, request_id, summary):
        self.db.run("INSERT INTO escalations (id, session_id, request_id, summary, created_at)"
                    " VALUES (?,?,?,?,?)",
                    _id(), sid, request_id, summary, self.clock().isoformat())

    def escalate(self, sid, summary: str):
        """Allowed even when unverified: a locked-out caller still needs a human."""
        note = "verified" if self._customer(sid) else "NOT verified"
        self._add_escalation(sid, None, f"[{note}] {summary[:1000]}")
        self._log(sid, "escalated")
        self.db.commit()
        return {"escalated": True}

    def call(self, sid, name: str, args: dict):
        """Single entry point for Gemini function calls."""
        if name not in self.MODEL_TOOLS:
            return {"error": "unknown_tool"}
        args = {k: v for k, v in args.items() if k != "sid"}
        try:
            return getattr(self, name)(sid, **args)
        except (TypeError, AttributeError):
            self.db.rollback()
            return {"error": "bad_arguments"}
