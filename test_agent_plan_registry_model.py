"""P0 batch 5: agent plan parsing, tool registry, model layer.

Pure logic only: fake transport injection, no network, no Qt.
"""
import threading
import unittest
from unittest.mock import Mock

import agent_plan
import task_engine
import task_history
import tools
from model_client import (
    ModelUnavailable, OllamaClient, OpenAICompatibleClient, select_client,
)

ALLOWED = {"calculate", "web_search", "desktop_launch", "mcp__srv__x"}


class PlanParseTests(unittest.TestCase):
    def test_valid_plan_with_null_tool_and_fence(self):
        steps = agent_plan.parse_plan(
            '```json\n{"steps":[{"title":"Search","tool":"web_search"},'
            '{"title":"Answer","tool":null}]}\n```', ALLOWED)
        self.assertEqual([s["tool"] for s in steps], ["web_search", None])

    def test_invalid_plans_raise_reason_categories(self):
        cases = [
            ("", "empty"),
            ("not json", "not_json"),
            ('{"steps":[]}', "bad_shape"),
            ('{"steps":[{"title":"x","tool":null,"extra":1}]}', "bad_shape"),
            ('{"steps":[' + ",".join(
                '{"title":"s","tool":null}' for _ in range(9)) + "]}",
             "too_many_steps"),
            ('{"steps":[{"title":"  ","tool":null}]}', "bad_title"),
            ('{"steps":[{"title":"' + "x" * 121 + '","tool":null}]}',
             "bad_title"),
            ('{"steps":[{"title":"x","tool":"rm_rf"}]}', "unknown_tool"),
            ('{"steps":[{"title":"x","tool":"web_fetch"}]}', "unknown_tool"),
        ]
        for text, reason in cases:
            with self.subTest(reason=reason):
                with self.assertRaises(agent_plan.PlanError) as caught:
                    agent_plan.parse_plan(text, ALLOWED)
                self.assertEqual(caught.exception.reason, reason)

    def test_tracker_progress_only_from_real_results(self):
        tracker = agent_plan.PlanTracker(
            [{"title": "Calc", "tool": "calculate"},
             {"title": "Search", "tool": "web_search"},
             {"title": "Answer", "tool": None}], chat_id="c1")
        self.assertEqual(tracker.progress(), (0, 3, "Calc"))
        tracker.begin("calculate")
        tracker.complete("calculate", ok=False)  # denied: no progress
        self.assertEqual(tracker.done, 0)
        tracker.begin("calculate")
        tracker.complete("calculate", ok=True)
        self.assertEqual(tracker.progress(), (1, 3, "Search"))
        self.assertEqual(tracker.event_detail(), "1of3")
        self.assertNotIn("Calc", tracker.event_detail())

    def test_plan_events_survive_history_whitelist(self):
        record = {"state": "COMPLETED", "calls": 1, "events": [
            {"t": 0.1, "kind": "plan", "detail": "0of2"},
            {"t": 0.2, "kind": "plan_step", "detail": "1of2"},
            {"t": 0.3, "kind": "plan_invalid", "detail": "unknown_tool"}]}
        cleaned = task_history.clean_record(record, started=10, ended=12)
        self.assertEqual(len(cleaned["events"]), 3)


class RegistryTests(unittest.TestCase):
    def setUp(self):
        self.cancel = threading.Event()
        self.offered = tools.specs(
            web_enabled=True, desktop_enabled=True,
            mcp_specs=[{"type": "function", "function": {
                "name": "mcp__srv__x", "description": "x",
                "parameters": {"type": "object",
                               "required": ["path"],
                               "properties": {"path": {"type": "string"}}}}}])

    def test_registry_metadata_and_policy(self):
        registry = tools.registry(self.offered)
        self.assertEqual(registry["calculate"].risk, "low")
        self.assertEqual(registry["desktop_type"].risk, "high")
        self.assertEqual(registry["mcp__srv__x"].required, ("path",))
        self.assertTrue(all(m.approval for m in registry.values()))
        retryable = {n for n, m in registry.items() if m.retryable}
        self.assertEqual(retryable, set(task_engine.RETRYABLE))

    def test_unknown_tools_rejected_before_approval(self):
        approve = Mock(return_value=True)
        for name in ("rm_rf", "desktop_shell", "mcp__evil__x"):
            result, = tools.dispatch(
                [(name, {})], self.offered, 0, approve, self.cancel)
            self.assertIn("denied", result["content"], name)
        approve.assert_not_called()

    def test_known_but_not_offered_rejected(self):
        result, = tools.dispatch(
            [("web_search", {"query": "x"})], tools.specs(), 0,
            lambda *a: True, self.cancel)
        self.assertIn("denied", result["content"])

    def test_missing_required_argument_rejected_before_approval(self):
        approve = Mock(return_value=True)
        manager = Mock()
        manager.owns.return_value = True
        result, = tools.dispatch(
            [("mcp__srv__x", {})], self.offered, 0, approve,
            self.cancel, manager)
        self.assertIn("missing required", result["content"])
        approve.assert_not_called()
        manager.call.assert_not_called()

    def test_mcp_meta_requires_ownership_or_offer(self):
        self.assertIsNone(tools.meta_for("mcp__srv__x"))
        manager = Mock()
        manager.owns.return_value = True
        self.assertEqual(tools.meta_for("mcp__srv__x", manager=manager).risk,
                         "high")


class FakeTransport:
    def __init__(self):
        self.calls = []

    def chat_once(self, model, messages, tools=None, timeout=None,
                  options=None, deadline=None):
        self.calls.append(("chat", model, messages))
        return {"message": {"content": "hello"}}

    def stream_chat(self, payload, cancel=None, deadline=None):
        self.calls.append(("stream", payload["model"]))
        return iter([{"message": {"content": "hi"}}])

    def capabilities(self, model, timeout=5):
        return frozenset({"completion", "tools"})

    def embed(self, model, texts, deadline=None):
        return [[1.0, 0.0] for _ in texts]

    def generate(self, model, prompt, images=None, timeout=None, deadline=None):
        return '{"x":1}'

    def list_models(self):
        return ["qwen2.5:7b"]


class ModelLayerTests(unittest.TestCase):
    def test_ollama_contract_with_fake_transport(self):
        transport = FakeTransport()
        client = select_client("ollama", transport=transport)
        self.assertTrue(client.enabled and client.is_local)
        self.assertEqual(
            client.chat_once("qwen2.5:7b", [{"role": "user", "content": "x"}]),
            "hello")
        # Manual model selection passes through verbatim, never switched.
        self.assertEqual(transport.calls[0][1], "qwen2.5:7b")
        self.assertEqual(
            list(client.stream_chat({"model": "qwen2.5:7b"}))[0]
            ["message"]["content"], "hi")
        self.assertIn("tools", client.capabilities("qwen2.5:7b"))
        self.assertEqual(client.embed("nomic-embed-text", ["a", "b"]),
                         [[1.0, 0.0], [1.0, 0.0]])
        self.assertEqual(client.generate("llama3.2-vision", "p"), '{"x":1}')
        self.assertEqual(client.list_models(), ["qwen2.5:7b"])

    def test_invalid_inputs_send_nothing(self):
        transport = FakeTransport()
        client = OllamaClient(transport=transport)
        for call in (lambda: client.chat_once("", [{"role": "user"}]),
                     lambda: client.chat_once("m", []),
                     lambda: client.embed("m", []),
                     lambda: client.stream_chat({"messages": []})):
            with self.assertRaises(ModelUnavailable):
                call()
        self.assertEqual(transport.calls, [])

    def test_openai_compatible_reserved_not_enabled(self):
        client = select_client("openai-compatible")
        self.assertIsInstance(client, OpenAICompatibleClient)
        self.assertFalse(client.enabled)
        self.assertIn("not enabled", client.describe())
        for call in (lambda: client.chat_once("gpt-x", [{"role": "user"}]),
                     lambda: client.embed("m", ["x"]),
                     lambda: client.list_models()):
            with self.assertRaises(ModelUnavailable):
                call()

    def test_unknown_provider_fails_closed(self):
        with self.assertRaises(ModelUnavailable):
            select_client("some-cloud")


if __name__ == "__main__":
    unittest.main()
