"""Direct tests for the extracted background workers (workers.py).

Workers are driven synchronously via run() with mocked transports;
no network, no real threads, no widgets.
"""
import os
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from qt_test_support import require_qt

require_qt()
import workers


def fake_client(**methods):
    client = Mock()
    for name, value in methods.items():
        getattr(client, name).return_value = value
    return client


class ChatWorkerTests(unittest.TestCase):
    def run_worker(self, worker, client):
        failures, results = [], []
        worker.failed.connect(failures.append)
        worker.result.connect(results.append)
        with patch.object(workers.model_client, "select_client",
                          return_value=client):
            worker.run()
        return failures, results

    def test_chat_streams_content_thinking_and_tool_calls(self):
        client = fake_client(stream_chat=iter([
            {"message": {"thinking": "secret", "content": "Hel"}},
            {"message": {"content": "lo",
                         "tool_calls": [{"function": {"name": "calculate"}}]}},
        ]))
        worker = workers.Worker("chat", {"model": "m"})
        failures, _ = self.run_worker(worker, client)
        self.assertEqual(failures, [])
        self.assertEqual(worker.take_chunks(), "Hello")
        self.assertEqual(worker.take_thinking(), "secret")
        self.assertEqual(len(worker.calls), 1)
        self.assertEqual(worker.take_chunks(), "")

    def test_chat_rejects_invalid_and_oversized_events(self):
        for events in ([{"message": "nope"}],
                       [{"message": {"content": 3}}],
                       [{"message": {"tool_calls": [{}] * 5}}]):
            worker = workers.Worker("chat", {"model": "m"})
            failures, _ = self.run_worker(
                worker, fake_client(stream_chat=iter(events)))
            self.assertEqual(len(failures), 1, events)

    def test_chat_offline_and_cancelled_prepare(self):
        import requests
        worker = workers.Worker("chat", {"model": "m"})
        client = Mock()
        client.stream_chat.side_effect = requests.ConnectionError("down")
        failures, _ = self.run_worker(worker, client)
        self.assertEqual(failures, ["offline"])

        worker = workers.Worker("chat", {"model": "m"},
                                prepare=lambda cancel: cancel.set())
        failures, _ = self.run_worker(worker, fake_client(stream_chat=iter([])))
        self.assertEqual(failures, ["cancelled"])

    def test_refresh_and_delete(self):
        client = fake_client(list_models=["a", "b"])
        worker = workers.Worker("refresh", None)
        with patch.object(workers.core, "chat_models") as probe:
            failures, results = self.run_worker(worker, client)
        self.assertEqual((failures, results), ([], [["a", "b"]]))
        probe.assert_called_once_with(["a", "b"])

        client = fake_client()
        worker = workers.Worker("delete", "a")
        failures, _ = self.run_worker(worker, client)
        self.assertEqual(failures, [])
        client.delete_model.assert_called_once_with("a")


class ToolWorkerTests(unittest.TestCase):
    def make(self, engine=None):
        return workers.ToolWorker([], [], 0, None, None, engine=engine)

    def test_ask_approved_and_denied(self):
        worker = self.make()
        seen = []
        worker.needs.connect(lambda text, preview: (
            seen.append(text), setattr(worker, "approved", True),
            worker.decision.set()))
        self.assertTrue(worker.ask("run?", None))
        self.assertEqual(seen, ["run?"])

        worker = self.make()
        worker.needs.connect(lambda *_: worker.decision.set())
        self.assertFalse(worker.ask("run?", None))

    def test_ask_cancelled_never_prompts(self):
        worker = self.make()
        worker.cancel()
        self.assertFalse(worker.ask("run?", None))

    def test_run_dispatch_outcomes(self):
        worker = self.make()
        with patch.object(workers.toolreg, "dispatch", return_value=[{"ok": 1}]):
            worker.run()
        self.assertEqual(worker.results, [{"ok": 1}])
        self.assertEqual(worker.error, "")

        worker = self.make()
        with patch.object(workers.toolreg, "dispatch",
                          side_effect=workers.toolreg.ToolError("denied")):
            worker.run()
        self.assertTrue(worker.cancel_event.is_set())
        self.assertEqual(worker.error, "")

        worker = self.make()
        with patch.object(workers.toolreg, "dispatch",
                          side_effect=RuntimeError("boom")):
            worker.run()
        self.assertEqual(worker.error, "boom")


class UpdateAndBootstrapWorkerTests(unittest.TestCase):
    def test_update_check_download_and_failure(self):
        worker = workers.UpdateWorker()
        done = []
        worker.done.connect(lambda value, error: done.append((value, error)))
        with patch.object(workers.updater, "fetch_latest", return_value={"tag": "v9"}):
            worker.run()
        self.assertEqual(done, [({"tag": "v9"}, "")])

        worker = workers.UpdateWorker(release={"tag": "v9"})
        done.clear()
        worker.done.connect(lambda value, error: done.append((value, error)))
        with patch.object(workers.updater, "download", return_value="/tmp/x.exe"):
            worker.run()
        self.assertEqual(done, [("/tmp/x.exe", "")])

        worker = workers.UpdateWorker()
        done.clear()
        worker.done.connect(lambda value, error: done.append((value, error)))
        with patch.object(workers.updater, "fetch_latest",
                          side_effect=OSError("offline")):
            worker.run()
        self.assertEqual(done, [(None, "offline")])

    def test_bootstrap_already_ready(self):
        worker = workers.BootstrapWorker()
        worker.models = ["qwen2.5:7b", "nomic-embed-text"]
        with patch.object(workers.bootstrap, "needs_setup", return_value=""):
            worker.run()
        self.assertEqual(worker.outcome, (True, "", "qwen2.5:7b"))

    def test_bootstrap_declined_and_approved(self):
        worker = workers.BootstrapWorker()
        worker.needs.connect(lambda _reason: worker.approve(False))
        with patch.object(workers.bootstrap, "needs_setup", return_value="install"):
            worker.run()
        self.assertEqual(worker.outcome, (False, "declined", ""))

        worker = workers.BootstrapWorker()
        worker.needs.connect(lambda _reason: worker.approve(True))
        progress = []
        worker.progress.connect(lambda *args: progress.append(args))
        with patch.object(workers.bootstrap, "needs_setup", return_value="install"), \
                patch.object(workers.bootstrap, "ensure_ready",
                             return_value="qwen2.5:7b") as ensure:
            worker.run()
        self.assertEqual(worker.outcome, (True, "", "qwen2.5:7b"))
        ensure.assert_called_once()

    def test_bootstrap_failure_is_reported(self):
        worker = workers.BootstrapWorker()
        with patch.object(workers.bootstrap, "needs_setup",
                          side_effect=RuntimeError("nope")):
            worker.run()
        self.assertEqual(worker.outcome, (False, "nope", ""))


class PanelWorkerTests(unittest.TestCase):
    def test_index_worker_search_and_rebuild(self):
        index = Mock()
        index.search.return_value = [("a.md", "hit")]
        index.last_search_skipped = 2
        worker = workers.IndexWorker(index, query="hit")
        worker.run()
        self.assertEqual(worker.results, [("a.md", "hit")])
        self.assertEqual(worker.skipped, 2)
        self.assertEqual(worker.error, "")

        index = Mock()
        index.rebuild.return_value = None
        worker = workers.IndexWorker(index, folder="/tmp")
        worker.run()
        self.assertTrue(worker.cancelled)

    def test_mcp_test_worker_success_and_failure(self):
        client = Mock()
        client.tools = [{"name": "echo"}]
        worker = workers.McpTestWorker(client)
        worker.run()
        self.assertEqual(worker.tools, ["echo"])
        client.close.assert_called_once()

        client = Mock()
        client.start.side_effect = RuntimeError("dead")
        worker = workers.McpTestWorker(client)
        worker.run()
        self.assertEqual((worker.tools, worker.error), ([], "dead"))
        client.close.assert_called_once()

    def test_compare_worker_outcomes(self):
        client = fake_client(chat_once="answer")
        worker = workers.CompareWorker(["a", "b"], "hi")
        done = []
        worker.done.connect(done.append)
        with patch.object(workers.model_client, "select_client",
                          return_value=client):
            worker.run()
        self.assertEqual(len(done), 1)
        self.assertTrue(all(row["status"] == "ok" for row in done[0]))

        worker = workers.CompareWorker(["a"], "hi")
        worker.cancel()
        done.clear()
        worker.done.connect(done.append)
        worker.run()
        self.assertEqual(done[0][0]["status"], "cancelled")

    def test_reexports_are_the_same_classes(self):
        import main
        import panels
        self.assertIs(main.Worker, workers.Worker)
        self.assertIs(main.ToolWorker, workers.ToolWorker)
        self.assertIs(main.UpdateWorker, workers.UpdateWorker)
        self.assertIs(main.BootstrapWorker, workers.BootstrapWorker)
        self.assertIs(panels.IndexWorker, workers.IndexWorker)
        self.assertIs(panels.McpTestWorker, workers.McpTestWorker)
        self.assertIs(panels.CompareWorker, workers.CompareWorker)


if __name__ == "__main__":
    unittest.main()
