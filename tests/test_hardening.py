import inspect
import sys
import threading
import types
import unittest
from unittest import mock

from service import Limiter, SessionBusy, Support
from store.db import DB
from store.tools import OrderTools
from tests import test_tools as base


class Hardening(base.ToolTests):
    def app(self, llm=None):
        return Support(self.db, llm, lambda p, c: c, lambda: self.now)

    def propose(self, item, kind, reason="damaged"):
        self.login()
        return self.t.propose_request(self.s, item, kind, reason)["request_id"]

    def count(self, table):
        return self.db.one(f"SELECT COUNT(*) AS n FROM {table}")["n"]

    def test_parallel_confirm_applies_once(self):
        rid, app, out = self.propose("i1", "return"), self.app(), []
        threads = [threading.Thread(target=lambda: out.append(app.confirm(self.s, rid)))
                   for _ in range(8)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual([r["status"] for r in out], ["approved"] * 8)
        self.assertEqual(self.count("refunds"), 1)

    def test_second_turn_is_refused_and_history_kept(self):
        def llm(history, text, run):
            if text == "one":
                self.assertRaises(SessionBusy, app.turn, sid, "two")
            return "ok"
        app = self.app(llm)
        sid = app.new_session()
        app.turn(sid, "one")
        app.turn(sid, "three")
        self.assertEqual([m["text"] for m in app.transcript(sid)], ["one", "ok", "three", "ok"])

    def test_demo_code_stays_with_its_session(self):
        outputs = []
        def llm(history, text, run):
            outputs.append(run("start_verification", {"phone": text}))
            return "ok"
        app = self.app(llm)
        a, b = app.new_session(), app.new_session()
        code = app.turn(a, "9000000001")["cards"][-1]["demo_otp"]
        self.assertFalse(any("demo_otp" in c for c in app.turn(b, "9999999999")["cards"]))
        self.assertNotIn(code, str(outputs))

    def test_replacement_stock_and_staff_decision(self):
        rid = self.propose("i1", "replacement")
        self.db.run("UPDATE products SET stock=0 WHERE sku='EAR-01'")
        self.assertEqual(self.t.confirm_request(self.s, rid)["status"], "needs_human")
        app = self.app()
        eid = app.escalations()[0]["id"]
        self.assertEqual(app.decide(eid, True, "ok"), {"error": "cannot_apply"})
        self.assertEqual(app.decide(eid, False, "no stock"), {"closed": True})
        self.assertEqual(app.decide(eid, False, "again"), {"error": "not_open"})
        self.assertEqual(self.t.list_requests(self.s)["requests"][0]["status"], "rejected")

    def test_staff_approval_creates_one_pending_refund(self):
        self.t.confirm_request(self.s, self.propose("i2", "return"))
        self.assertEqual(self.count("refunds"), 0)
        app = self.app()
        app.decide(app.escalations()[0]["id"], True, "inspected")
        self.assertEqual(self.count("refunds"), 1)

    def test_limiter(self):
        now = [0]
        lim = Limiter(2, 60, lambda: now[0])
        self.assertEqual([lim.allow("a") for _ in range(3)], [True, True, False])
        now[0] = 61
        self.assertTrue(lim.allow("a"))

    def test_migrates_first_release_database(self):
        if self.db.postgres:
            self.skipTest("SQLite only")
        db = DB()
        self.addCleanup(db.conn.close)
        import store.db
        db.conn.executescript(store.db.SCHEMA)
        db.create_schema()
        db.create_schema()
        db.run("SELECT status FROM escalations")


def load_tests(loader, tests, pattern):
    return unittest.TestSuite(Hardening(n) for n in vars(Hardening) if n.startswith("test_"))
