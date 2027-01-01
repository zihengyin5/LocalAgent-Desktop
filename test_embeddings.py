import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import core
import embeddings
import knowledge
import memory
import storage


class RetrievalTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.embed = Mock(side_effect=lambda batch: [
            [0.0000123, 1] if "bus" in t else [1, 0] for t in batch])
        self.store = memory.MemoryStore(self.root, self.embed)
        self.store.remember("bus station", "1")
        self.store.remember("railway", "2")

    def test_default_off_disable_and_reopen(self):
        store = self.store
        self.assertFalse(store.retrieve("train"))
        self.embed.assert_not_called()
        store.set_semantic(True)
        self.assertEqual(store.retrieve("train")[0]["text"], "railway")
        self.assertEqual(store.vectors.mode, "Hybrid")
        self.assertEqual(self.embed.call_count, 2)
        reopened = memory.MemoryStore(self.root, self.embed)
        self.assertIn("railway", reopened.context("train"))
        self.assertEqual(self.embed.call_count, 3)
        reopened.set_enabled(False)
        self.assertFalse(reopened.context("train"))
        reopened.set_enabled(True)
        reopened.set_semantic(False)
        self.assertIn("station", reopened.context("bus"))
        self.assertEqual(self.embed.call_count, 3)

    def test_hash_change_prune_rounding_and_clear(self):
        store = self.store
        store.set_semantic(True)
        store.retrieve("train")
        path = self.root / "embeddings.json"
        # DPAPI envelope on Windows: read back through storage, not raw JSON.
        rows = storage.read_json(path)
        self.assertEqual(rows[0]["vector"], [0, 1])
        self.assertNotIn("station", path.read_text())
        store.edit(store.entries[0]["id"], "bus depot")
        self.assertEqual(len(storage.read_json(path)), 1)
        store.retrieve("bus")
        self.embed.assert_called_with(["bus depot"])
        store.delete(store.entries[0]["id"])
        self.assertEqual(len(storage.read_json(path)), 1)
        store.clear()
        self.assertEqual(storage.read_json(path), [])

    def test_dim_mismatch_offline_corruption_and_cancel(self):
        self.store.set_semantic(True)
        self.store.retrieve("bus")
        for bad in ([[0, 1, 2]], [[float("nan")]], [[0]], [[]], [], None):
            self.embed.side_effect = lambda batch: bad
            self.assertIn("station", self.store.context("bus"))
            self.assertEqual(self.store.vectors.mode, "TF-IDF")
        self.embed.side_effect = TimeoutError
        self.assertIn("station", self.store.context("bus"))
        self.embed.reset_mock()
        self.store.retrieve("bus", cancelled=lambda: True)
        self.embed.assert_not_called()

    def test_no_model_no_pull_and_real_api_shape(self):
        store = memory.MemoryStore(self.root)
        store.set_semantic(True)
        with patch.object(core, "local_request") as request:
            response = request.return_value.__enter__.return_value
            response.json.return_value = {"models": [{"name": embeddings.MODEL, "remote_host": "remote"}]}
            self.assertIn("station", store.context("bus"))
            self.assertEqual(request.call_count, 1)
            response.json.side_effect = [
                {"models": [{"name": "nomic-embed-text:latest"}]},
                {"embeddings": [[1, 0]]},
                {"models": [{"name": "nomic-embed-text:latest"}]},
                {"embeddings": [[0, 1], [1, 0]]}]
            self.assertIn("railway", store.context("train"))
            self.assertEqual(request.call_args.args, ("POST", "/api/embed"))
            self.assertEqual(request.call_args.kwargs["json"]["input"], ["bus station", "railway"])
            self.assertNotIn("/api/pull", str(request.call_args_list))

    def test_remote_switch_after_query_blocks_document_batch(self):
        store = memory.MemoryStore(self.root)
        store.set_semantic(True)
        with patch.object(core, "local_request") as request:
            response = request.return_value.__enter__.return_value
            response.json.side_effect = [
                {"models": [{"name": embeddings.MODEL}]},
                {"embeddings": [[1, 0]]},
                {"models": [{"name": embeddings.MODEL, "remote_host": "remote"}]},
            ]
            self.assertIn("station", store.context("bus"))
            self.assertEqual(store.vectors.mode, "TF-IDF")
            self.assertEqual([call.kwargs["json"]["input"] for call in request.call_args_list
                              if call.args[0] == "POST"], [["bus"]])

    def test_atomic_write_and_record_caps(self):
        path = self.root / "embeddings.json"
        self.store.set_semantic(True)
        self.store.retrieve("train")
        before = path.read_bytes()
        with patch.object(storage, "MAX_JSON", 10):
            with self.assertRaises(ValueError):
                self.store.vectors.file.commit(self.store.vectors.file.data)
        self.assertEqual(path.read_bytes(), before)
        with patch.dict(embeddings.LIMITS, memory=1):
            self.assertFalse(embeddings.valid_cache(self.store.vectors.file.data))
            self.assertIn("station", self.store.context("bus"))
            self.assertEqual(self.store.vectors.mode, "TF-IDF")

    def test_chunk_overlap_cap_and_shared_delete(self):
        body = "a"*550 + "\n\n" + "b"*800
        parts = list(knowledge.chunks(body))
        self.assertEqual(len(parts[0]), 552)
        self.assertEqual(parts[0][-120:], parts[1][:120])
        self.assertTrue(all(len(t) <= 800 for t in parts))
        folder = self.root / "files"
        folder.mkdir()
        note = folder / "note.md"
        note.write_text("railway")
        self.store.set_semantic(True)
        self.store.context("train")
        index = knowledge.KnowledgeIndex(self.root, self.store.vectors, True)
        index.rebuild(folder)
        self.assertEqual(index.search("train"), [("note.md", "railway")])
        self.store.clear()
        self.assertEqual([r["kind"] for r in self.store.vectors.file.data], ["chunk"])
        with patch.object(knowledge, "read_text", side_effect=AssertionError):
            index.rebuild()
        note.write_text("bus stop")
        index.rebuild()
        self.assertEqual(index.search("bus"), [("note.md", "bus stop")])
        self.embed.assert_called_with(["bus stop"])
        note.unlink()
        index.rebuild()
        self.assertEqual(self.store.vectors.file.data, [])
        note.write_text(body)
        index.rebuild()
        with patch.dict(embeddings.LIMITS, chunk=1):
            index.search("rail")
            self.assertEqual(len(self.store.vectors.file.data), 1)


class LoopbackTest(unittest.TestCase):
    def test_tags_embed_chat_and_cache_without_download(self):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        import threading
        import tools

        requests = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                return

            def respond(self, data):
                body = (json.dumps(data) + "\n").encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                requests.append((self.path, None))
                self.respond({"models": [{"name": "nomic-embed-text:latest"}, {"name": "local"}]})

            def do_POST(self):
                payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                requests.append((self.path, payload))
                if self.path == "/api/embed":
                    self.respond({"embeddings": [[1, 0] for _ in payload["input"]]})
                else:
                    self.respond({"message": {"content": "ok"}, "done": True})

        try:
            local_server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        except PermissionError as exc:
            self.skipTest(f"Loopback sockets unavailable: {exc}")
        with local_server as server:
            worker = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
            worker.start()
            try:
                with tempfile.TemporaryDirectory() as folder, patch.object(
                        core, "BASE", f"http://127.0.0.1:{server.server_port}"):
                    store = memory.MemoryStore(Path(folder))
                    store.remember("railway", "a")
                    store.set_semantic(True)
                    messages = tools.chat_messages([dict(role="user", content="train")],
                                                   context=store.context("train"))
                    self.assertIn("railway", messages[-1]["content"])
                    result, = core.stream("/api/chat", {"model": "local", "messages": messages})
                    self.assertTrue(result["done"])
                    self.assertIn("railway", store.context("train"))
                    self.assertEqual([path for path, _ in requests],
                                     ["/api/tags", "/api/embed", "/api/tags", "/api/embed",
                                      "/api/tags", "/api/chat",
                                      "/api/tags", "/api/embed"])
            finally:
                server.shutdown()
                worker.join(1)
