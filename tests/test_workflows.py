"""Runs live_check's scenarios against the service directly: no HTTP, no Gemini."""
import unittest
from datetime import datetime, timezone

import live_check
from service import SessionError, Support, prepare
from store.db import DB


class Workflows(unittest.TestCase):
    def setUp(self):
        self.db = DB()
        self.addCleanup(self.db.conn.close)
        prepare(self.db, True)
        self.app = Support(self.db, None, lambda phone, code: code)

    def test_wrong_number_can_be_retried_but_not_forever(self):
        tools, sid = self.app.tools, self.app.new_session()
        for phone in ("9000000009", "9000000001", "9000000002"):
            self.assertIn("message", tools.start_verification(sid, phone))
        self.assertEqual(tools.start_verification(sid, "9000000001")["error"], "too_many_codes")

    def test_all_scenarios(self):
        queue = []

        def llm(history, text, run):
            for name, args in queue:
                run(name, args)
            return "ok"
        self.app.llm = llm

        def script(sentence, calls):
            queue[:] = calls
            return sentence

        def post(path, body):
            if "messages" in body:
                return 422, {}
            try:
                if path == "/session":
                    return 200, {"session_id": self.app.new_session()}
                if path == "/chat/confirm":
                    return 200, self.app.confirm(body["session_id"], body["request_id"])
                return 200, self.app.turn(body["session_id"], body["message"])
            except SessionError:
                return 404, {}

        def admin(method, path, body=None, token="good"):
            if token != "good":
                return 401, {}
            if method == "GET":
                return 200, self.app.escalations()
            return 200, self.app.decide(path.rsplit("/", 1)[1], body["approve"], body["note"])

        results = live_check.scenarios(post, admin, script, self.db.all, False)
        self.assertEqual([r for r in results if r[0] != "PASS"], [])
