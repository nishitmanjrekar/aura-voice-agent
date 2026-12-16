"""Live-test failures: empty catalogue, escalation on demo phone, brittle search."""
import os
import tempfile
import unittest

from service import Support, demo_enabled, prepare
from store.db import DB


class Regressions(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = DB(os.path.join(folder.name, "t.db"))
        self.addCleanup(self.db.conn.close)  # runs before folder cleanup (needed on Windows)

    def app(self, demo, llm=None):
        app = Support(self.db, llm, lambda p, c: c if demo else None)
        app.tools.sms_available = demo
        return app

    def skus(self, app, **args):
        return [p["sku"] for p in app.tools.search_products("", **args)["products"]]

    def test_demo_turned_on_after_first_start_seeds_catalogue(self):
        self.assertEqual(prepare(self.db, False), 0)
        self.assertEqual(prepare(self.db, True), 5)
        self.assertEqual(prepare(self.db, True), 5)

    def test_demo_flag_values(self):
        self.assertTrue(all(map(demo_enabled, ["1", " 1 ", "true", "YES"])))
        self.assertFalse(any(map(demo_enabled, [None, "", "0", "false"])))

    def test_empty_catalogue_is_not_reported_as_no_product(self):
        prepare(self.db, False)
        app = self.app(False)
        self.assertEqual(app.tools.search_products("", "headphones")["error"], "catalog_empty")
        result = app.tools.start_verification(app.new_session(), "9000000001")
        self.assertEqual(result["error"], "verification_unavailable")
        self.assertNotIn("needs_human", result)

    def test_search_phrasings(self):
        prepare(self.db, True)
        app = self.app(True)
        self.assertEqual(self.skus(app, query="headphones"), ["HPH-01"])
        self.assertEqual(self.skus(app, category="headphones"), ["HPH-01"])
        self.assertEqual(self.skus(app, query="laptops"), ["LAP-01"])
        self.assertEqual(self.skus(app, query="best laptop"), ["LAP-01"])
        self.assertEqual(self.skus(app, category="computers"), ["LAP-01"])
        self.assertEqual(self.skus(app, query="wireless earbuds", max_price="₹3,000"), ["EAR-01"])
        self.assertEqual(self.skus(app, query="earbuds", max_price="2000"), [])
        self.assertEqual(self.skus(app, query="tablet"), [])  # not sold

    def test_exact_cases_from_windows_run(self):
        prepare(self.db, True)
        app = self.app(True)
        cases = {
            "headphones": ["HPH-01"], "headphone": ["HPH-01"],
            "earbuds": ["EAR-01"], "earbud": ["EAR-01"],
            "laptops": ["LAP-01"], "laptop": ["LAP-01"], "best laptop": ["LAP-01"],
            "computers": ["LAP-01"], "audio": ["EAR-01", "HPH-01"], "tablet": [],
            "wireless earbuds under ₹3,000": ["EAR-01"],
            "audio below Rs. 3k": ["EAR-01"],
            "wireless earbuds under 2000 rupees": [],
        }
        for query, expected in cases.items():
            with self.subTest(query):
                self.assertEqual(self.skus(app, query=query), expected)
        self.assertEqual(self.skus(app, category="audio", max_price="3000"), ["EAR-01"])

    def test_demo_phone_gets_code_and_verifies_without_escalation(self):
        prepare(self.db, True)
        seen = {}

        def llm(history, text, run):
            tool, args = (("start_verification", {"phone": text}) if len(text) == 10
                          else ("verify_otp", {"code": text}))
            seen.update(run(tool, args))
            return "ok"
        app = self.app(True, llm)
        sid = app.new_session()
        code = app.turn(sid, "9000000001")["cards"][-1]["demo_otp"]
        app.turn(sid, code)
        self.assertTrue(seen["verified"])
        self.assertEqual(app.escalations(), [])
