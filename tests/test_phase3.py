import os
import unittest
from unittest import mock

try:
    import httpx  # noqa: F401
    from fastapi.testclient import TestClient
    from google import genai  # noqa: F401
    os.environ.update(DATABASE_URL=":memory:", DEMO_MODE="1", ADMIN_TOKEN="a" * 20)
    import main
except ImportError:
    main = None


@unittest.skipIf(main is None, "FastAPI, httpx or google-genai not installed")
class Phase3OperationsDeskTests(unittest.TestCase):
    def setUp(self):
        for limiter in main.limits.values():
            limiter.hits.clear()
        patcher = mock.patch.object(main, "ADMIN_TOKEN", "a" * 20)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.c = TestClient(main.app, raise_server_exceptions=False)
        self.admin_h = {"X-Admin-Token": "a" * 20}

    def test_overview_customers_orders_and_audit_endpoints(self):
        me = self.c.get("/admin/me", headers=self.admin_h)
        self.assertEqual(me.status_code, 200)
        self.assertEqual(me.json()["role"], "admin")

        ov = self.c.get("/admin/overview", headers=self.admin_h).json()
        self.assertGreaterEqual(ov["orders"]["total"], 6)
        self.assertEqual(ov["customers_count"], 2)

        custs = self.c.get("/admin/customers", params={"q": "Asha"}, headers=self.admin_h).json()
        self.assertEqual(len(custs), 1)
        self.assertEqual(custs[0]["phone"], "9000000001")

        ords = self.c.get("/admin/orders", params={"q": "ORD-104"}, headers=self.admin_h).json()
        self.assertEqual(len(ords), 1)
        self.assertEqual(ords[0]["tracking_no"], "DP-104")

        logs = self.c.get("/admin/audit-logs", headers=self.admin_h)
        self.assertEqual(logs.status_code, 200)

    def test_rbac_agent_cannot_approve_requests_or_process_refunds(self):
        # Create a high-value return escalation + a pending refund
        sid = main.support.new_session()
        main.support.tools.start_verification(sid, "9000000001")
        code = main.db.one("SELECT id FROM sessions WHERE id=?", sid)["id"]
        # Verify directly via customer c1 for clean test setup
        main.db.run("UPDATE sessions SET customer_id='c1' WHERE id=?", sid)
        main.db.commit()
        rid_hi = main.support.tools.propose_request(sid, "i2", "return", "damaged")["request_id"]
        self.assertEqual(main.support.confirm(sid, rid_hi)["status"], "needs_human")

        rid_lo = main.support.tools.propose_request(sid, "i1", "return", "damaged")["request_id"]
        self.assertEqual(main.support.confirm(sid, rid_lo)["status"], "approved")

        esc_id = main.support.escalations()[0]["id"]
        refund_row = main.db.one("SELECT id FROM refunds WHERE request_id=?", rid_lo)

        agent_token = "g" * 20
        with mock.patch.object(main, "STAFF_AGENT_TOKEN", agent_token):
            agent_h = {"X-Admin-Token": agent_token}
            self.assertEqual(self.c.get("/admin/me", headers=agent_h).json()["role"], "agent")
            # Agent cannot approve a request escalation
            denied = self.c.post(f"/admin/escalations/{esc_id}", json={"approve": True, "note": "try"}, headers=agent_h)
            self.assertEqual(denied.status_code, 403)
            # Agent cannot process a refund
            ref_denied = self.c.post(f"/admin/refunds/{refund_row['id']}/process", json={"note": "try"}, headers=agent_h)
            self.assertEqual(ref_denied.status_code, 403)

        # Admin can process the pending refund
        ok = self.c.post(f"/admin/refunds/{refund_row['id']}/process", json={"note": "paid"}, headers=self.admin_h)
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(ok.json()["processed"], True)


if __name__ == "__main__":
    unittest.main()
