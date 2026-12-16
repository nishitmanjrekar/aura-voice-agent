import os
import unittest
from datetime import timedelta
from unittest import mock

try:
    import httpx  # noqa: F401  (needed by TestClient)
    from fastapi.testclient import TestClient
    from google import genai  # noqa: F401
    os.environ.update(DATABASE_URL=":memory:", DEMO_MODE="1", ADMIN_TOKEN="t" * 20)
    import main
except ImportError:
    main = None


@unittest.skipIf(main is None, "FastAPI, httpx or google-genai not installed")
class ApiTests(unittest.TestCase):
    def setUp(self):
        for limiter in main.limits.values():
            limiter.hits.clear()
        self.c = TestClient(main.app, raise_server_exceptions=False)
        main.support.llm = lambda history, text, run: "ok"
        self.sid = self.c.post("/session").json()["session_id"]

    def turn(self, **extra):
        return self.c.post("/chat/turn", json={"session_id": self.sid, "message": "hi", **extra})

    def test_chat_and_invalid_payloads(self):
        self.assertEqual(self.turn().json()["reply"], "ok")
        self.assertEqual(self.turn(messages=[]).status_code, 422)
        self.assertEqual(self.turn(message="").status_code, 422)

    def test_confirm_and_unauthorized(self):
        r = self.c.post("/chat/confirm", json={"session_id": self.sid, "request_id": "x"})
        self.assertEqual(r.json(), {"error": "nothing_to_confirm"})
        self.assertEqual(self.c.get("/admin/escalations").status_code, 401)
        ok = self.c.get("/admin/escalations", headers={"X-Admin-Token": "t" * 20})
        self.assertEqual(ok.status_code, 200)

    def test_demo_phone_gets_code_over_http(self):
        seen = {}

        def llm(history, text, run):
            seen.update(run("start_verification", {"phone": "9000000001"}) if text == "hi"
                        else run("verify_otp", {"code": text}))
            return "ok"
        main.support.llm = llm
        code = self.turn().json()["cards"][-1]["demo_otp"]
        self.assertRegex(code, r"^\d{6}$")
        self.turn(message=code)
        self.assertTrue(seen["verified"])

    def test_expired_and_unknown_session(self):
        clock = main.support.tools.clock
        with mock.patch.object(main.support.tools, "clock", lambda: clock() + timedelta(hours=1)):
            self.assertEqual(self.turn().status_code, 404)
        self.sid = "nope"
        self.assertEqual(self.turn().status_code, 404)

    def test_model_error_and_rate_limit(self):
        main.support.llm = mock.Mock(side_effect=RuntimeError("secret"))
        self.assertNotIn("secret", self.turn().text)
        codes = [self.turn().status_code for _ in range(25)]
        self.assertIn(429, codes)
