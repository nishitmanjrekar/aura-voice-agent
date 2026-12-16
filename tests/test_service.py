from datetime import timedelta

from service import SessionError, Support
from tests import test_tools as base


class ServiceTests(base.ToolTests):
    def test_cancel_creates_pending_refund_once(self):
        self.login()
        rid = self.t.propose_request(self.s, "i6", "cancel", "changed_mind")["request_id"]
        self.assertEqual(self.t.confirm_request(self.s, rid)["status"], "approved")
        self.assertEqual(self.t.list_requests(self.s)["requests"][0]["refund_status"], "pending")
        self.assertEqual(self.t.confirm_request(self.s, rid)["status"], "approved")
        self.assertEqual(len(self.db.all("SELECT * FROM refunds")), 1)

    def test_code_requests_are_rate_limited(self):
        for _ in range(3):
            self.t.start_verification(self.t.new_session(), "9000000001")
        self.assertEqual(self.t.start_verification(self.s, "9000000001")["error"], "too_many_codes")

    def test_agent_tools_history_and_expiry(self):
        def llm(history, text, run):
            self.assertEqual(run("list_orders", {}), {"error": "not_verified"})
            self.assertIn("error", run("search_products", {"bogus": 1}))
            run("search_products", {"query": "usb"})
            return "ok"
        app = Support(self.db, llm, lambda *a: None, lambda: self.now)
        sid = app.new_session()
        self.assertTrue(app.turn(sid, "hi")["cards"][0]["products"])
        self.assertEqual(len(app.transcript(sid)), 2)
        self.now += timedelta(minutes=31)
        self.assertRaises(SessionError, app.turn, sid, "hi")


def load_tests(loader, tests, pattern):
    import unittest
    return unittest.TestSuite(ServiceTests(n) for n in vars(ServiceTests) if n.startswith("test_"))
