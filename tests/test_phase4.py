import unittest
from datetime import datetime, timezone
from types import SimpleNamespace as NS
from unittest import mock

import agent
import summary
from service import Support, prepare
from store.db import DB


class Phase4AiOrchestrationTests(unittest.TestCase):
    def setUp(self):
        self.db = DB()
        self.addCleanup(self.db.conn.close)
        prepare(self.db, True)
        self.codes, self.now = [], datetime.now(timezone.utc)
        self.app = Support(self.db, None, lambda p, c: self.codes.append(c) or c, lambda: self.now)

    def test_scalar_argument_coercion_from_model(self):
        sid = self.app.new_session()
        res = self.app.tools.call(sid, "search_products", {"query": "earbuds", "max_price": 3000})
        self.assertEqual([p["sku"] for p in res["products"]], ["EAR-01"])

        v = self.app.tools.call(sid, "start_verification", {"phone": 9000000001})
        self.assertIn("message", v)
        otp = self.app.tools.call(sid, "verify_otp", {"code": int(self.codes[-1])})
        self.assertTrue(otp["verified"])

    def test_policy_guidance_on_invalid_or_ineligible_proposal(self):
        sid = self.app.new_session()
        self.db.run("UPDATE sessions SET customer_id='c1' WHERE id=?", sid)
        self.db.commit()

        bad_kind = self.app.tools.call(sid, "propose_request", {"item_id": "i1", "kind": "exchange", "reason": "damaged"})
        self.assertEqual(bad_kind["error"], "invalid_kind")
        self.assertIn("replacement", bad_kind["valid_kinds"])

        ineligible = self.app.tools.call(sid, "propose_request", {"item_id": "i4", "kind": "return", "reason": "changed_mind"})
        self.assertEqual(ineligible["error"], "not_eligible")
        self.assertEqual(ineligible["why"], "not_delivered")
        self.assertEqual(ineligible["allowed_options"], [])

    def test_duplicate_read_tool_calls_in_same_turn_do_not_duplicate_cards(self):
        sid = self.app.new_session()

        def llm(history, text, run):
            r1 = run("search_products", {"query": "laptop"})
            r2 = run("search_products", {"query": "laptop"})
            self.assertEqual(r1, r2)
            return "Found the 14-inch Laptop."

        self.app.llm = llm
        turn = self.app.turn(sid, "Find laptops")
        self.assertEqual(len(turn["cards"]), 1)

    def test_agent_handles_response_text_exception_cleanly(self):
        class BrokenResponse:
            function_calls = None

            @property
            def text(self):
                raise ValueError("no text candidate")

        chat = mock.MagicMock()
        chat.send_message.return_value = BrokenResponse()
        fake_client = mock.MagicMock()
        fake_client.chats.create.return_value = chat
        with mock.patch.object(agent, "_client", fake_client):
            out = agent.gemini_turn([], "hello", lambda n, a: {})
        self.assertIn("rephrase", out)

    def test_structured_call_summary_normalizes_schema_and_fallback(self):
        transcript = [
            {"speaker": "Customer", "text": "Where is my order ORD-104?"},
            {"speaker": "Aria", "text": "It has shipped via DemoPost."},
        ]
        fake_client = mock.MagicMock()
        fake_client.models.generate_content.return_value = NS(
            text='{"customer_intent": "Track order", "order_id": "ORD-104", "resolution_status": "resolved", "call_summary": "Provided tracking for ORD-104."}'
        )
        with mock.patch.object(summary, "client", return_value=fake_client):
            ok = summary.generate_call_summary(transcript)
        self.assertEqual(ok["resolution_status"], "RESOLVED")
        self.assertEqual(ok["order_id"], "ORD-104")

        fake_client.models.generate_content.side_effect = RuntimeError("quota")
        with mock.patch.object(summary, "client", return_value=fake_client):
            fb = summary.generate_call_summary(transcript)
        self.assertEqual(fb["order_id"], "ORD-104")
        self.assertEqual(fb["resolution_status"], "UNRESOLVED")
        self.assertIn("customer_intent", fb)


if __name__ == "__main__":
    unittest.main()
