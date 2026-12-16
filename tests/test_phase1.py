import unittest
from datetime import datetime, timezone

from service import UNAVAILABLE_REPLY, Support, prepare
from store.db import DB


class Overload(Exception):
    code = 503


class Phase1Tests(unittest.TestCase):
    def setUp(self):
        self.db = DB()
        self.addCleanup(self.db.conn.close)
        prepare(self.db, True)
        self.codes, self.now = [], datetime.now(timezone.utc)
        self.app = Support(self.db, None, lambda p, c: self.codes.append(c) or c,
                           lambda: self.now)

    def login(self, phone="9000000001"):
        sid = self.app.new_session()
        self.app.tools.start_verification(sid, phone)
        self.assertTrue(self.app.tools.verify_otp(sid, self.codes[-1])["verified"])
        return sid

    def test_503_overload_keeps_cards_and_does_not_pollute_history(self):
        sid = self.login()

        def llm_503(history, text, run):
            run("list_orders", {})
            raise Overload("503 UNAVAILABLE")

        self.app.llm = llm_503
        res = self.app.turn(sid, "Where are my orders?")
        self.assertEqual(res["reply"], UNAVAILABLE_REPLY)
        self.assertTrue(res.get("unavailable"))
        self.assertNotIn("rate_limited", res)
        self.assertTrue(res["cards"][0]["items"])
        self.assertEqual(self.app.transcript(sid), [])

    def test_generic_error_does_not_pollute_history(self):
        sid = self.login()
        self.app.llm = lambda h, t, r: (_ for _ in ()).throw(RuntimeError("boom"))
        res = self.app.turn(sid, "Hi")
        self.assertIn("couldn't finish", res["reply"])
        self.assertEqual(self.app.transcript(sid), [])

    def test_staff_decision_works_even_if_customer_session_unverified(self):
        sid = self.login()
        rid = self.app.tools.propose_request(sid, "i2", "return", "damaged")["request_id"]
        self.assertEqual(self.app.confirm(sid, rid)["status"], "needs_human")
        # Simulate session reset/unverification before staff reviews the escalation
        self.db.run("UPDATE sessions SET customer_id=NULL WHERE id=?", sid)
        self.db.commit()
        eid = self.app.escalations()[0]["id"]
        self.assertEqual(self.app.decide(eid, True, "approved after check"), {"closed": True})
        self.assertEqual(self.db.one("SELECT COUNT(*) AS n FROM refunds")["n"], 1)


if __name__ == "__main__":
    unittest.main()
