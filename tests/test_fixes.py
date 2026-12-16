import unittest
from datetime import datetime, timedelta, timezone

import live_check
from service import BUSY_REPLY, Support, prepare
from store.db import DB

A, B = "9000000001", "9000000002"


class Quota(Exception):
    code = 429


class Fixes(unittest.TestCase):
    def setUp(self):
        self.db = DB()
        self.addCleanup(self.db.conn.close)
        prepare(self.db, True)
        self.codes, self.now = [], datetime.now(timezone.utc)
        self.app = Support(self.db, None, lambda p, c: self.codes.append(c) or c,
                           lambda: self.now)
        self.tools = self.app.tools

    def login(self, phone):
        sid = self.app.new_session()
        self.tools.start_verification(sid, phone)
        self.assertTrue(self.tools.verify_otp(sid, self.codes[-1])["verified"])
        return sid

    def turn(self, sid, *calls, error=None):
        outputs = []

        def llm(history, text, run):
            outputs.extend(run(name, args) for name, args in calls)
            if error:
                raise error
            return "ok"
        self.app.llm = llm
        return self.app.turn(sid, "go"), outputs

    def count(self, table):
        return self.db.one(f"SELECT COUNT(*) AS n FROM {table}")["n"]

    # --- high value ---------------------------------------------------
    def test_escalate_is_refused_until_the_request_exists(self):
        sid = self.login(A)
        _, out = self.turn(
            sid, ("check_eligibility", {"item_id": "i2", "reason": "damaged"}),
            ("escalate", {"summary": "laptop"}), ("escalate", {"summary": "again"}))
        self.assertIn("propose_request", out[0]["next_step"])
        self.assertEqual([o.get("error") for o in out[1:]], ["create_request_first"] * 2)
        self.assertEqual(self.count("escalations"), 0)
        result, _ = self.turn(
            sid, ("check_eligibility", {"item_id": "i2", "reason": "damaged"}),
            ("propose_request", {"item_id": "i2", "kind": "replacement", "reason": "damaged"}))
        rid = result["cards"][-1]["request_id"]
        self.assertEqual(self.app.confirm(sid, rid)["status"], "needs_human")
        self.assertEqual(self.app.escalations()[0]["request_id"], rid)

    def test_ordinary_escalation_still_works(self):
        sid = self.login(A)
        for calls in ([], [("check_eligibility", {"item_id": "i1", "reason": "damaged"})],
                      [("check_eligibility", {"item_id": "i1", "reason": "unclear"})]):
            _, out = self.turn(sid, *calls, ("escalate", {"summary": "complaint"}))
            self.assertEqual(out[-1], {"escalated": True})

    # --- codes --------------------------------------------------------
    def test_same_number_keeps_the_code_and_attempts(self):
        sid = self.app.new_session()
        first = self.tools.start_verification(sid, A)
        self.assertFalse(self.tools.verify_otp(sid, "wrong")["verified"])
        for _ in range(5):
            self.assertEqual(self.tools.start_verification(sid, "+91 90000 00001"), first)
        self.assertEqual(len(self.codes), 1)
        self.assertEqual(self.db.one("SELECT otp_attempts AS n FROM sessions WHERE id=?", sid)["n"], 1)
        self.assertTrue(self.tools.verify_otp(sid, self.codes[0])["verified"])

    def test_expired_or_changed_number_gets_a_new_code_without_more_guesses(self):
        sid = self.app.new_session()
        self.tools.start_verification(sid, A)
        self.tools.verify_otp(sid, "wrong")
        self.now += timedelta(minutes=6)
        self.assertFalse(self.tools.verify_otp(sid, self.codes[-1])["verified"])  # expired
        self.tools.start_verification(sid, A)
        self.assertEqual(len(self.codes), 2)
        self.tools.verify_otp(sid, "wrong")  # third guess in this session
        for phone in (A, B):
            self.assertEqual(self.tools.start_verification(sid, phone)["error"], "verification_locked")
        self.assertFalse(self.tools.verify_otp(sid, self.codes[-1])["verified"])
        self.assertEqual(len(self.codes), 2)

    def test_repeat_or_failed_code_does_not_replace_screen_cards(self):
        sid = self.app.new_session()
        self.assertTrue(self.turn(sid, ("start_verification", {"phone": A}))[0]["cards"])
        result, _ = self.turn(sid, ("start_verification", {"phone": A}),
                              ("verify_otp", {"code": "wrong"}))
        self.assertEqual(result["cards"], [])

    # --- 429 ----------------------------------------------------------
    def test_quota_error_keeps_cards_and_confirmation(self):
        sid = self.login(A)
        result, _ = self.turn(
            sid, ("list_orders", {}),
            ("propose_request", {"item_id": "i1", "kind": "return", "reason": "damaged"}),
            error=Quota("RESOURCE_EXHAUSTED"))
        self.assertEqual((result["reply"], result["rate_limited"]), (BUSY_REPLY, True))
        self.assertTrue(result["cards"][0]["items"])
        self.assertEqual(self.app.confirm(sid, result["cards"][1]["request_id"])["status"], "approved")
        other, _ = self.turn(sid, error=ValueError("boom"))
        self.assertNotIn("rate_limited", other)
        self.assertNotEqual(other["reply"], BUSY_REPLY)

    # --- cross-customer -----------------------------------------------
    def test_customer_b_cannot_reach_customer_a(self):
        a, b = self.login(A), self.login(B)
        _, seen = self.turn(a, ("list_orders", {}))
        self.assertIn("ORD-102", str(seen))
        proposal = self.tools.propose_request(a, "i1", "return", "damaged")
        result, out = self.turn(
            b, ("list_orders", {"sid": a}), ("list_orders", {"customer_id": "c1"}),
            ("list_requests", {}),
            ("check_eligibility", {"item_id": "i2", "reason": "damaged"}),
            ("propose_request", {"item_id": "i2", "kind": "return", "reason": "damaged"}))
        self.assertEqual([o.get("error") for o in out[-2:]], ["item_not_found"] * 2)
        exposed = str(out) + str(result)
        for secret in ("ORD-10", "Laptop", "Router", "Charger", "Asha", A):
            self.assertNotIn(secret, exposed)
        self.assertEqual(self.app.confirm(b, proposal["request_id"]), {"error": "nothing_to_confirm"})
        self.assertEqual(self.app.confirm(a, proposal["request_id"])["status"], "approved")

    # --- the check script ---------------------------------------------
    def run_script(self, turn):
        def post(path, body):
            if path == "/session":
                return 200, {"session_id": self.app.new_session()}
            if path == "/chat/turn":
                return (422 if "messages" in body else 404 if body["session_id"] == "x"
                        else 200), ({} if body.get("session_id") == "x" else turn())
            return 200, {}

        def admin(method, path, body=None, token="good"):
            return (401, {}) if token != "good" else (200, [])
        return live_check.scenarios(post, admin, lambda s, c: s, self.db.all, True)

    def test_script_blocks_dependents_when_verification_fails(self):
        results = self.run_script(lambda: {"reply": "no", "cards": []})
        status = {name: s for s, name in results}
        self.assertEqual(status["code delivered " + A], "FAIL")
        for name in ("order tracking", "B sees only its own orders",
                     "B gets no data or proposal for A's order", "replacement: proposal"):
            self.assertEqual(status[name], "BLOCKED", name)

    def test_script_stops_at_first_429(self):
        turns = []
        results = self.run_script(
            lambda: turns.append(1) or {"reply": "busy", "cards": [], "rate_limited": True})
        self.assertEqual(len(turns), 1)
        self.assertNotIn("FAIL", [s for s, n in results if "admin" not in n and "queue" not in n
                                  and "rejected" not in n])
        self.assertIn(("BLOCKED", "cancel: proposal"), results)

    def test_pacer_spaces_requests(self):
        now, waits = [0.0], []
        pacer = live_check.Pacer(10, lambda: now[0],
                                 lambda s: (waits.append(s), now.__setitem__(0, now[0] + s)))
        send = pacer.wrap(lambda: 1)
        send(), send(), send()
        self.assertEqual((waits, pacer.calls), ([6.0, 6.0], 3))
