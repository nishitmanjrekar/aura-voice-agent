"""Gemini loop against a stand-in SDK: checks our code, not Google's API."""
import importlib
import inspect
import sys
import unittest
from types import SimpleNamespace as NS
from unittest import mock

from store.tools import OrderTools


class AgentTests(unittest.TestCase):
    def setUp(self):
        types = mock.MagicMock()
        types.Part.from_function_response = lambda name, response: (name, response)
        genai = NS(types=types, Client=mock.MagicMock())
        patch = mock.patch.dict(sys.modules, {"google": NS(genai=genai),
                                              "google.genai": genai, "google.genai.types": types})
        patch.start()
        self.addCleanup(patch.stop)
        sys.modules.pop("agent", None)
        self.agent = importlib.import_module("agent")

    def test_declarations_match_tools(self):
        self.assertEqual({d["name"] for d in self.agent.DECLARATIONS}, OrderTools.MODEL_TOOLS)
        for d in self.agent.DECLARATIONS:
            params = list(inspect.signature(getattr(OrderTools, d["name"])).parameters)[2:]
            self.assertEqual(set(d["parameters"]["properties"]), set(params), d["name"])

    def run_turn(self, replies):
        chat = mock.MagicMock()
        chat.send_message.side_effect = replies
        client = mock.MagicMock()
        client.chats.create.return_value = chat
        self.agent._client = client
        return self.agent.gemini_turn([], "hi", lambda n, a: {"ran": n}), chat

    def test_function_response_is_returned_to_model(self):
        call = NS(name="list_orders", args=None)
        text, chat = self.run_turn([NS(function_calls=[call]), NS(function_calls=None, text="done")])
        self.assertEqual(text, "done")
        self.assertEqual(chat.send_message.call_args.args[0],
                         [("list_orders", {"ran": "list_orders"})])

    def test_tool_loop_is_bounded(self):
        looping = NS(function_calls=[NS(name="x", args={})], text=None)
        text, chat = self.run_turn([looping] * 10)
        self.assertEqual(chat.send_message.call_count, 7)
        self.assertIn("rephrase", text)
