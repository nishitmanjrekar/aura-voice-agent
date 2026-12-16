import os
import unittest
from datetime import datetime, timedelta, timezone

from store.db import DB
from store.policy import evaluate
from store.seed import seed
from store.tools import OrderTools

NOW = datetime(2026, 12, 13, 6, 0, tzinfo=timezone.utc)


class ToolTests(unittest.TestCase):
    def setUp(self):
        url = os.getenv("TEST_DATABASE_URL")  # a disposable PostgreSQL database
        self.db, self.sent, self.now = DB(url or ":memory:"), [], NOW
        self.addCleanup(self.db.conn.close)
        if url:
            for sql in ("DROP SCHEMA IF EXISTS aura_test CASCADE",
                        "CREATE SCHEMA aura_test", "SET search_path TO aura_test"):
                self.db.run(sql)
            self.db.commit()
        self.db.create_schema()
        seed(self.db, NOW)
        self.t = OrderTools(self.db, lambda p, c: self.sent.append(c), lambda: self.now)
        self.s = self.t.new_session()

    def login(self):
        self.t.start_verification(self.s, "+91 90000 00001")
        self.assertTrue(self.t.verify_otp(self.s, self.sent[-1])["verified"])

    def test_nothing_visible_before_verification(self):
        self.assertEqual(self.t.list_orders(self.s), {"error": "not_verified"})
        self.assertIn("error", self.t.check_eligibility(self.s, "i1", "defective"))

    def test_cannot_touch_another_customers_item(self):
        self.login()
        self.assertEqual(self.t.check_eligibility(self.s, "i5", "defective"),
                         {"error": "item_not_found"})

    def test_otp_locks_after_three_tries_and_expires(self):
        self.t.start_verification(self.s, "9000000001")
        wrong = "000000" if self.sent[-1] != "000000" else "111111"
        for _ in range(3):
            self.assertFalse(self.t.verify_otp(self.s, wrong)["verified"])
        self.assertFalse(self.t.verify_otp(self.s, self.sent[-1])["verified"])
        self.s = self.t.new_session()
        self.t.start_verification(self.s, "9000000001")
        self.now += timedelta(minutes=6)
        self.assertFalse(self.t.verify_otp(self.s, self.sent[-1])["verified"])

    def test_confirm_flow_and_no_duplicates(self):
        self.login()
        rid = self.t.propose_request(self.s, "i1", "replacement", "defective")["request_id"]
        self.assertEqual(self.t.confirm_request(self.s, rid)["status"], "approved")
        self.assertEqual(self.t.check_eligibility(self.s, "i1", "defective")["error"],
                         "request_already_open")

    def test_high_value_goes_to_human(self):
        self.login()
        rid = self.t.propose_request(self.s, "i2", "return", "damaged")["request_id"]
        self.assertEqual(self.t.confirm_request(self.s, rid)["status"], "needs_human")
        self.assertEqual(len(self.db.all("SELECT * FROM escalations")), 1)

    def test_old_and_undelivered_items(self):
        self.login()
        self.assertEqual(self.t.check_eligibility(self.s, "i3", "defective")["options"],
                         ["warranty"])
        self.assertEqual(self.t.check_eligibility(self.s, "i3", "changed_mind")["options"], [])
        self.assertEqual(self.t.check_eligibility(self.s, "i4", "damaged")["why"],
                         "not_delivered")

    def test_model_cannot_confirm(self):
        self.assertEqual(self.t.call(self.s, "confirm_request", {}),
                         {"error": "unknown_tool"})

    def test_return_window_boundary(self):
        def options(days):
            return evaluate(status="delivered", delivered_at=NOW - timedelta(days=days),
                            price_paise=100, return_window_days=7, warranty_months=0,
                            reason="changed_mind", now=NOW)["options"]
        self.assertEqual(options(7), ["return"])
        self.assertEqual(options(8), [])


if __name__ == "__main__":
    unittest.main()
