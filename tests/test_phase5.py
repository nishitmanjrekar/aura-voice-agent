import os
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

from service import Support, prepare
from store.db import DB

try:
    import httpx  # noqa: F401
    from fastapi.testclient import TestClient
    from google import genai  # noqa: F401
    os.environ.update(DATABASE_URL=":memory:", DEMO_MODE="1", ADMIN_TOKEN="s" * 20)
    import main
except ImportError:
    main = None


class Phase5SessionAndOtpSecurityTests(unittest.TestCase):
    def setUp(self):
        self.db = DB()
        self.addCleanup(self.db.conn.close)
        prepare(self.db, True)
        self.codes, self.now = [], datetime.now(timezone.utc)
        self.app = Support(self.db, None, lambda p, c: self.codes.append(c) or c, lambda: self.now)

    def test_otp_cannot_be_replayed_and_clears_pending_id(self):
        sid = self.app.new_session()
        self.app.tools.start_verification(sid, "9000000001")
        code = self.codes[-1]
        self.assertTrue(self.app.tools.verify_otp(sid, code)["verified"])
        row = self.db.one("SELECT customer_id, pending_customer_id, otp_hash FROM sessions WHERE id=?", sid)
        self.assertEqual(row["customer_id"], "c1")
        self.assertIsNone(row["pending_customer_id"])
        self.assertIsNone(row["otp_hash"])
        # Replaying the exact same OTP must fail
        self.assertFalse(self.app.tools.verify_otp(sid, code)["verified"])

    def test_expired_unverified_sessions_pruned_without_deleting_escalated_ones(self):
        s_stale = self.app.new_session()
        s_escalated = self.app.new_session()
        self.app.tools.escalate(s_escalated, "Need human assistance")

        self.now += timedelta(minutes=35)
        s_fresh = self.app.new_session()

        ids = {r["id"] for r in self.db.all("SELECT id FROM sessions")}
        self.assertNotIn(s_stale, ids)
        self.assertIn(s_escalated, ids)
        self.assertIn(s_fresh, ids)


@unittest.skipIf(main is None, "FastAPI, httpx or google-genai not installed")
class Phase5HttpSecurityTests(unittest.TestCase):
    def setUp(self):
        for limiter in main.limits.values():
            limiter.hits.clear()
        patcher = mock.patch.object(main, "ADMIN_TOKEN", "s" * 20)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.c = TestClient(main.app, raise_server_exceptions=False)

    def test_security_headers_present(self):
        for path in ("/", "/admin", "/health"):
            res = self.c.get(path)
            self.assertEqual(res.status_code, 200)
            self.assertEqual(res.headers.get("x-content-type-options"), "nosniff")
            self.assertEqual(res.headers.get("x-frame-options"), "DENY")
            self.assertEqual(res.headers.get("referrer-policy"), "no-referrer")
            self.assertIn("default-src 'self'", res.headers.get("content-security-policy", ""))

    def test_admin_failed_login_lockout_and_safe_audit_log(self):
        bad_secret = "wrong-token-attempt-99999"
        for _ in range(5):
            r = self.c.get("/admin/escalations", headers={"X-Admin-Token": bad_secret})
            self.assertEqual(r.status_code, 401)
        # 6th attempt is locked out with 429
        locked = self.c.get("/admin/escalations", headers={"X-Admin-Token": bad_secret})
        self.assertEqual(locked.status_code, 429)

        logs = self.c.get("/admin/audit-logs", params={"action": "admin_auth_failed"},
                          headers={"X-Admin-Token": "s" * 20}).json()
        self.assertGreaterEqual(len(logs), 5)
        self.assertNotIn(bad_secret, str(logs))

    def test_trust_proxy_isolates_rate_limits_per_forwarded_ip(self):
        with mock.patch.dict(os.environ, {"TRUST_PROXY": "1"}):
            for _ in range(10):
                self.assertEqual(self.c.post("/session", headers={"X-Forwarded-For": "203.0.113.10"}).status_code, 200)
            self.assertEqual(self.c.post("/session", headers={"X-Forwarded-For": "203.0.113.10"}).status_code, 429)
            # Different forwarded client IP is unaffected
            self.assertEqual(self.c.post("/session", headers={"X-Forwarded-For": "203.0.113.11"}).status_code, 200)


if __name__ == "__main__":
    unittest.main()
