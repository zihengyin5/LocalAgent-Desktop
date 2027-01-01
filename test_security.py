"""Pure-logic security regression tests (no Qt, no network)."""
import gzip, json, os, tempfile, threading, unittest, zlib
from pathlib import Path
from unittest.mock import Mock, patch
import core, desktop, privacy, storage, tools, web


class LocalModels(unittest.TestCase):
    def test_oversized_loopback_json_is_rejected_before_parsing(self):
        with patch.object(core.requests, "Session") as session, patch.object(core, "MAX_REPLY", 16):
            client = session.return_value.__enter__.return_value
            reply = client.request.return_value.__enter__.return_value
            reply.status_code = 200
            reply.iter_content.return_value = [b'{"models":[]}', b' ' * 4]
            with self.assertRaisesRegex(ValueError, "Oversized"):
                core.models()
            self.assertTrue(client.request.call_args.kwargs["stream"])

    def test_duplicate_remote_metadata_keys_fail_closed(self):
        with patch.object(core.requests, "Session") as session:
            client = session.return_value.__enter__.return_value
            reply = client.request.return_value.__enter__.return_value
            reply.status_code = 200
            reply.iter_content.return_value = [
                b'{"models":[{"name":"demo","remote_host":"remote","remote_host":""}]}']
            with self.assertRaises(ValueError):
                core.require_local_model("demo")

    @patch.object(core, "local_request")
    def test_only_installed_local_tags_and_latest_alias(self, request):
        response = request.return_value.__enter__.return_value
        response.json.return_value = {"models": [
            {"name": "demo:latest"}, {"name": "demo:3b"},
            {"name": "host:latest", "remote_host": "remote"},
            {"name": "alias", "remote_model": "other"},
            {"name": "tag:CLOUD"}, {"name": "hidden", "model": "other:cloud"},
            {"name": "mixed"}, {"name": "mixed:latest", "remote_host": "remote"},
            {"name": "sized:7b-CLOUD"}, {"name": "hidden2", "model": "other:7b-cloud"},
            {"name": "copied"}, {"name": "registry.ollama.ai/library/Copied:latest",
                                 "remote_model": "remote"},
            {"name": "conflict"}, {"name": "different", "model": "conflict:latest",
                                   "remote_host": "remote"},
        ]}
        self.assertEqual(core.models(), ["demo:latest", "demo:3b"])
        for name in ("demo", "demo:latest", "demo:3b"):
            core.require_local_model(name)
        for name in ("missing", "demo:7b", "host", "host:latest", "alias", "hidden",
                     "tag:CLOUD", "mixed", "mixed:latest", "sized:7b-CLOUD",
                     "hidden2", "copied", "conflict", "", None):
            with self.subTest(name=name), self.assertRaises(ValueError):
                core.require_local_model(name)
        self.assertTrue(all(call.args == ("GET", "/api/tags") for call in request.call_args_list))

    def test_direct_chat_checks_model_before_transport(self):
        with patch.object(core, "models", return_value=["demo"]), patch.object(
                core, "_stream", return_value=[]) as send:
            for model in (None, "demo:cloud", "demo:7b-cloud", "missing"):
                with self.subTest(model=model), self.assertRaises(core.LocalModelError):
                    list(core.stream("/api/chat", {"model": model, "messages": ["private"]}))
            send.assert_not_called()
            list(core.stream("/api/chat", {"model": "demo:latest"}))
            send.assert_called_once()

    @patch.object(core, "local_request")
    def test_metadata_is_rechecked_and_fails_closed(self, request):
        response = request.return_value.__enter__.return_value
        response.json.side_effect = [{"models": [{"name": "demo"}]},
                                     {"models": [{"name": "demo", "remote_model": "remote"}]},
                                     {"models": [{}]}]
        core.require_local_model("demo")
        for _ in range(2):
            with self.assertRaises(ValueError):
                core.require_local_model("demo")


class Attachments(unittest.TestCase):
    def test_link_and_linked_directory_are_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d).resolve()
            folder = root / "folder"
            folder.mkdir()
            target = folder / "notes.txt"
            target.write_text("example")
            self.assertEqual(core.read_file(target), "example")
            try:
                (root / "link.txt").symlink_to(target)
                (root / "alias").symlink_to(folder, target_is_directory=True)
            except (NotImplementedError, OSError) as exc:
                self.skipTest(str(exc))
            for path in (root / "link.txt", root / "alias" / "notes.txt"):
                with self.assertRaises(ValueError):
                    core.read_file(path)

    def test_reparse_point_is_rejected_before_open(self):
        info = Mock(st_mode=0o100644, st_file_attributes=storage.REPARSE_POINT)
        with patch.object(Path, "lstat", return_value=info), patch.object(core.os, "open") as opened:
            with self.assertRaises(ValueError):
                core.read_file("notes.txt")
            opened.assert_not_called()

class WebHardening(unittest.TestCase):
    def test_encoded_url_and_direct_search_reject_credentials(self):
        with self.assertRaises(web.WebError):
            web.validate_url("https://example.com/?q=%73%6b%2D1234567890abcdefgh")
        resolver = Mock()
        with self.assertRaises(web.WebError):
            web.search("sk-1234567890abcdefgh", resolver=resolver)
        resolver.assert_not_called()

    def test_registered_web_app_rejects_private_dns(self):
        platform = Mock()
        platform.resolve.side_effect = lambda kind, value: value
        with tempfile.TemporaryDirectory() as directory, patch.object(
                web, "resolve_public", side_effect=web.WebError("private")) as resolve:
            computer = desktop.Desktop(platform, Path(directory))
            computer.enabled = True
            computer.dry_run = False
            with self.assertRaises(desktop.Denied):
                computer.run("launch", {"app": "youtube"}, lambda *_: True, threading.Event())
            resolve.assert_called_once_with("www.youtube.com")
            platform.open.assert_not_called()

    def test_registered_web_app_dns_failure_still_launches(self):
        platform = Mock()
        platform.resolve.side_effect = lambda kind, value: value
        platform.open.return_value = True
        with tempfile.TemporaryDirectory() as directory, patch.object(
                web, "resolve_public",
                side_effect=web.WebError("DNS lookup failed: offline")):
            computer = desktop.Desktop(platform, Path(directory))
            computer.enabled = True
            computer.dry_run = False
            computer.run("launch", {"app": "youtube"}, lambda *_: True, threading.Event())
            platform.open.assert_called()

    def test_gzip_bomb_capped(self):
        body = gzip.compress(b"A" * 50_000_000)
        out = web._decode(body, {"content-encoding": "gzip",
                                 "content-type": "text/plain"})
        self.assertLessEqual(len(out), web.MAX_BYTES * 4)
    def test_deflate_bomb_capped(self):
        body = zlib.compress(b"B" * 50_000_000)
        out = web._decode(body, {"content-encoding": "deflate",
                                 "content-type": "text/plain"})
        self.assertLessEqual(len(out), web.MAX_BYTES * 4)
    def test_localhost_variants_rejected(self):
        for u in ("https://localhost./", "https://x.localhost/",
                  "https://host.internal/", "https://exa mple.com/",
                  "https://example.com/\r\nX: 1", "https://[::1]/",
                  "https://[fe80::1]/"):
            with self.assertRaises(web.WebError, msg=u):
                web.validate_url(u)
    def test_public_ipv6_literal_allowed_by_validator(self):
        host, port, _ = web.validate_url("https://[2606:4700:4700::1111]/")
        self.assertEqual((host, port), ("2606:4700:4700::1111", 443))

class StorageHardening(unittest.TestCase):
    def test_profile_parent_traversal_rejected_before_creating_directories(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "outside.json"
            target.write_text("{}")
            with self.assertRaises(ValueError):
                storage.write_json(root / "missing" / ".." / target.name, {"changed": True})
            self.assertFalse((root / "missing").exists())
            self.assertEqual(target.read_text(), "{}")
            with self.assertRaises(ValueError):
                storage.read_json(root / ".." / root.name / target.name)

    def test_history_size_limit_and_invalid_unicode_preserve_original(self):
        with tempfile.TemporaryDirectory() as d, patch.object(storage, "MAX_JSON", 96):
            path = Path(d) / "chat.json"
            core.save(path, [[]])
            before = path.read_bytes()
            with self.assertRaises(ValueError):
                core.save(path, [[dict(role="user", content="界" * 50)]])
            self.assertEqual(path.read_bytes(), before)
            for data in (b"[]" + b" " * 96, br'[{"role":"user","content":"\ud800"}]',
                         b'[{"role":"user","content":"x","no_memory":1}]'):
                path.write_bytes(data)
                states = []
                with self.assertRaises(ValueError):
                    core.load(path, states)
                self.assertEqual(states, [])
                self.assertEqual(path.read_bytes(), data)

    def test_oversized_profile_file_rejected_not_loaded(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "big.json"
            p.write_bytes(b" " * (32 * 1024 * 1024 + 1))
            f = storage.JsonFile(p, {"ok": True}, lambda x: True)
            self.assertTrue(f.error)
            self.assertEqual(f.data, {"ok": True})
    def test_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "x.json"
            f = storage.JsonFile(p, {}, lambda x: isinstance(x, dict))
            f.commit({"a": "记忆"})
            # On Windows the file is a DPAPI envelope, not plaintext
            # JSON: read back through storage, secret absent on disk.
            self.assertEqual(storage.read_json(p), {"a": "记忆"})
            if os.name == "nt":
                self.assertNotIn("记忆", p.read_text("utf8"))

    def test_write_through_symlinked_parent_refused(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            real = root / "real"
            real.mkdir()
            try:
                (root / "alias").symlink_to(real, target_is_directory=True)
            except (NotImplementedError, OSError) as exc:
                self.skipTest(str(exc))
            with self.assertRaises(ValueError):
                storage.write_json(root / "alias" / "mcp.json", {"secret": 1})
            self.assertEqual(list(real.iterdir()), [])

    def test_commit_snapshots_against_caller_mutation(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "x.json"
            f = storage.JsonFile(p, {}, lambda x: isinstance(x, dict))
            data = {"items": ["original"]}
            f.commit(data)
            data["items"][0] = "changed"
            self.assertEqual(f.data, {"items": ["original"]})


class PrivacyHardening(unittest.TestCase):
    def test_new_secret_shapes(self):
        for text in ("AIza" + "A" * 35,
                     "glpat-" + "a" * 20,
                     "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0."
                     "SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c",
                     "Authorization: Basic dXNlcjpwYXNz",
                     "密钥是 hunter2", "令牌: abc123"):
            self.assertTrue(privacy.sensitive(text), text)

    def test_encoding_and_lookalike_bypasses(self):
        self.assertTrue(privacy.sensitive("password%253Dhunter2"))
        self.assertTrue(privacy.sensitive("ｐａｓｓｗｏｒｄ hunter2"))
        self.assertTrue(privacy.sensitive("pass\u200bword hunter2"))
        self.assertFalse(privacy.sensitive("token economy trends"))

    def test_visible_escapes_bidi(self):
        out = privacy.visible("safe\u202eevil\u200b\nnext")
        self.assertNotIn("\u202e", out)
        self.assertIn("\\u202e", out)
        self.assertIn("\n", out)

    def test_history_call_redacts_secret_field_names(self):
        call = tools.history_call("mcp__x__y", {"auth": "hunter2",
                                                "nested": {"apiKey": "k"}})
        self.assertEqual(call["function"]["arguments"], {"redacted": True})
        call = tools.history_call("mcp__x__y", {"author": "someone",
                                                "keyboard": "us"})
        self.assertEqual(call["function"]["arguments"]["author"], "someone")

    def test_chat_messages_without_user_turn(self):
        messages = tools.chat_messages(
            [dict(role="assistant", content="hi")], "Trusted", "ctx")
        self.assertEqual(messages[-1]["content"], "hi")

class ToolHardening(unittest.TestCase):
    def test_approval_uses_snapshot_of_nested_arguments(self):
        name = "mcp__demo__save"
        args = {"items": ["original"]}
        manager = Mock()
        manager.call.return_value = "ok"
        cancel = threading.Event()

        def approve(*_):
            args["items"][0] = "changed"
            return True

        tools.dispatch([(name, args)], [{"function": {"name": name}}], 0, approve, cancel, manager)
        manager.call.assert_called_once_with(name, {"items": ["original"]}, cancel)

    def test_deeply_nested_args_rejected_cleanly(self):
        deep = '{"a":' * 5000 + "1" + "}" * 5000
        with self.assertRaises(tools.ToolError):
            tools.parse_call({"function": {"name": "x", "arguments": deep}})
    def test_oversized_name_rejected(self):
        with self.assertRaises(tools.ToolError):
            tools.parse_call({"function": {"name": "x" * 129, "arguments": {}}})

class ToolSupportFallback(unittest.TestCase):
    """Vision models (qwen2.5vl) have no tools capability; Ollama 400s."""

    def test_capabilities_read_from_show_and_cached(self):
        core._capabilities.pop("qwen2.5vl:7b", None)
        reply = Mock()
        reply.__enter__ = Mock(return_value=Mock(
            json=lambda: {"capabilities": ["completion", "vision"]}))
        reply.__exit__ = Mock(return_value=False)
        with patch.object(core, "require_local_model"), \
                patch.object(core, "local_request", return_value=reply) as request:
            self.assertEqual(core.model_capabilities("qwen2.5vl:7b"),
                             frozenset({"completion", "vision"}))
            self.assertEqual(core.model_capabilities("qwen2.5vl:7b"),
                             frozenset({"completion", "vision"}))
            request.assert_called_once()
        core._capabilities.pop("qwen2.5vl:7b", None)

    def test_unknown_capabilities_stay_unknown(self):
        core.forget_capabilities("old:1b")
        reply = Mock()
        reply.__enter__ = Mock(return_value=Mock(json=lambda: {}))
        reply.__exit__ = Mock(return_value=False)
        with patch.object(core, "require_local_model"), \
                patch.object(core, "local_request", return_value=reply) as request:
            self.assertIsNone(core.model_capabilities("old:1b"))
            # Unknown is cached briefly: no /api/show on every turn.
            self.assertIsNone(core.model_capabilities("old:1b"))
            request.assert_called_once()
        core.forget_capabilities("old:1b")

    def test_capabilities_alias_shared_and_forgettable(self):
        core.forget_capabilities("demo")
        reply = Mock()
        reply.__enter__ = Mock(return_value=Mock(
            json=lambda: {"capabilities": ["completion", "tools"]}))
        reply.__exit__ = Mock(return_value=False)
        with patch.object(core, "require_local_model"), \
                patch.object(core, "local_request", return_value=reply) as request:
            self.assertIn("tools", core.model_capabilities("demo"))
            # Implicit :latest is the same install, served from cache.
            self.assertIn("tools", core.model_capabilities("demo:latest"))
            request.assert_called_once()
            # After delete/re-pull the cached answer must not survive.
            core.forget_capabilities("demo:latest")
            self.assertIn("tools", core.model_capabilities("demo"))
            self.assertEqual(request.call_count, 2)
        core.forget_capabilities("demo")

    def test_400_does_not_support_tools_retries_plain_chat(self):
        payload = {"model": "qwen2.5vl:7b", "stream": True,
                   "tools": tools.specs(True),
                   "messages": [{"role": "user", "content": "make a game"},
                                {"role": "assistant", "content": "",
                                 "tool_calls": [{"function": {"name": "web_search",
                                                              "arguments": {}}}]},
                                {"role": "tool", "tool_name": "web_search",
                                 "content": "result"}]}
        attempts = []

        def fake_stream(endpoint, sent, cancel=None, deadline=600):
            attempts.append(sent)
            if "tools" in sent:
                raise RuntimeError(
                    "Ollama 400: registry.ollama.ai/library/qwen2.5vl:7b "
                    "does not support tools")
            yield {"message": {"content": "OK"}, "done": True}

        with patch.object(core, "require_local_model"), \
                patch.object(core, "_stream", side_effect=fake_stream):
            events = list(core.stream("/api/chat", payload))
        self.assertEqual(events[0]["message"]["content"], "OK")
        self.assertTrue(payload["tools_unsupported"])
        self.assertEqual(len(attempts), 2)
        retry = attempts[1]
        self.assertNotIn("tools", retry)
        self.assertNotIn("tools_unsupported", retry)
        self.assertEqual([m["role"] for m in retry["messages"]],
                         ["user", "assistant", "user"])
        self.assertNotIn("tool_calls", retry["messages"][1])

    def test_other_400_is_not_retried(self):
        payload = {"model": "demo", "tools": tools.specs(True), "messages": []}
        with patch.object(core, "require_local_model"), \
                patch.object(core, "_stream",
                             side_effect=RuntimeError("Ollama 400: bad request")):
            with self.assertRaisesRegex(RuntimeError, "bad request"):
                list(core.stream("/api/chat", payload))
        self.assertNotIn("tools_unsupported", payload)

    def test_ollama_error_body_is_surfaced(self):
        with patch.object(core.requests, "Session") as session:
            client = session.return_value.__enter__.return_value
            reply = client.request.return_value.__enter__.return_value
            reply.status_code = 400
            reply.iter_content.return_value = [
                b'{"error":"qwen2.5vl:7b does not support tools"}']
            with self.assertRaisesRegex(RuntimeError, "does not support tools"):
                with core.local_request("POST", "/api/chat", json={}):
                    pass


if __name__ == "__main__":
    unittest.main()

class DpapiEnvelopeTests(unittest.TestCase):
    def test_envelope_roundtrip_and_legacy(self):
        import storage, tempfile, pathlib
        orig = storage._dpapi
        storage._dpapi = lambda d, protect: d[::-1]  # fake DPAPI
        old_name = storage.os.name
        try:
            with tempfile.TemporaryDirectory() as td:
                path = pathlib.Path(td)/"x.json"
                storage.write_json(path, {"k": "secret"}, encrypt=False)
                self.assertEqual(storage.read_json(path), {"k": "secret"})
                # simulate envelope file
                import base64, json
                raw = json.dumps({"k": "s2"}).encode()
                path.write_text(json.dumps({storage._ENVELOPE: base64.b64encode(raw[::-1]).decode()}))
                self.assertEqual(storage.read_json(path), {"k": "s2"})
        finally:
            storage._dpapi = orig

    def test_envelope_overhead_does_not_break_size_limit(self):
        # Real DPAPI adds a fixed header/MAC (~150 bytes observed on
        # Windows CI: 97-byte document -> 358-byte file), so with a
        # small MAX_JSON the envelope exceeds both MAX_JSON and the old
        # 2*MAX_JSON writer cap, and read_json used to reject files
        # write_json had just written. Simulate that overhead here so
        # the size semantics are covered on non-Windows too.
        import base64

        def fake_dpapi(data, protect):
            return b"H" * 160 + data if protect else data[160:]

        with patch.object(storage, "_dpapi", fake_dpapi), \
                patch.object(storage, "MAX_JSON", 96), \
                tempfile.TemporaryDirectory() as d:
            path = Path(d) / "chat.json"
            storage.write_json(path, {"chats": [[]]}, encrypt=True)
            before = path.read_bytes()
            self.assertGreater(len(before), storage.MAX_JSON)
            self.assertLessEqual(len(before),
                                 storage._disk_limit(storage.MAX_JSON))
            self.assertEqual(storage.read_json(path), {"chats": [[]]})
            # Oversized logical document: rejected, original preserved.
            with self.assertRaises(storage.JsonTooLarge):
                storage.write_json(path, {"x": "界" * 50}, encrypt=True)
            self.assertEqual(path.read_bytes(), before)
            # Oversized plaintext file: still rejected, envelope or not.
            path.write_bytes(b"[]" + b" " * 96)
            with self.assertRaises(storage.JsonTooLarge):
                storage.read_json(path)
            # Envelope whose decrypted plaintext exceeds the limit.
            big = json.dumps({"x": "y" * 200}).encode()
            path.write_text(json.dumps(
                {storage._ENVELOPE: base64.b64encode(fake_dpapi(big, True)).decode()}))
            with self.assertRaises(storage.JsonTooLarge):
                storage.read_json(path)
            # Envelope-looking file beyond the on-disk cap.
            path.write_bytes(b'{"' + storage._ENVELOPE.encode() + b'":"'
                             + b"A" * storage._disk_limit(96) + b'"}')
            with self.assertRaises(storage.JsonTooLarge):
                storage.read_json(path)
