"""Coverage-focused regression tests for stable, previously thin branches.

These tests deliberately avoid interfaces that are being changed in
parallel (task pause waiting and updater download/install).  They cover
malformed-input, refusal, cancellation/deadline and recovery paths in
task_engine, storage, writeguard, branches, knowledge, core, web and
the updater's release-metadata parsing.
"""
import base64
import copy
import hashlib
import io
import json
import os
import queue
import socket
import stat
import tempfile
import threading
import time
import unittest
import zipfile
import zlib
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import Mock, patch

import branches
import core
import knowledge
import storage
import task_engine
import updater
import web
import writeguard
from embeddings import digest as vector_digest


def public_resolver(host, port, proto=0):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "",
             ("93.184.216.34", port))]


class TempDirCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)

    def symlink(self, target, link):
        try:
            link.symlink_to(target, target_is_directory=Path(target).is_dir())
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"symlinks unavailable: {exc}")


# ---------------------------------------------------------------- task engine

class TaskEngineCoverageTests(unittest.TestCase):
    def test_invalid_deadline_and_call_budget(self):
        for deadline in (0, -1, 3601):
            with self.assertRaises(task_engine.TaskError):
                task_engine.TaskEngine(deadline_seconds=deadline)
        for budget in (0, -1, task_engine.MAX_CALLS + 1):
            with self.assertRaises(task_engine.TaskError):
                task_engine.TaskEngine(max_calls=budget)
        # Boundary values are accepted.
        task_engine.TaskEngine(deadline_seconds=3600, max_calls=1)

    def test_fingerprint_falls_back_for_unserialisable_args(self):
        recursive = []
        recursive.append(recursive)
        values = [
            task_engine.fingerprint("calculate", {"x": float("nan")}),
            task_engine.fingerprint("calculate", {"x": {1, 2}}),
            task_engine.fingerprint("calculate", recursive),
            task_engine.fingerprint("calculate", object()),
        ]
        for value in values:
            self.assertEqual(len(value), 64)
            int(value, 16)  # hex digest, never the raw arguments
        # The fallback is stable for the same shape and name-sensitive.
        self.assertEqual(values[0], task_engine.fingerprint(
            "calculate", {"y": float("inf")}))
        self.assertNotEqual(values[0], task_engine.fingerprint(
            "web_search", {"x": float("nan")}))

    def test_same_state_transition_and_pause_refusals(self):
        engine = task_engine.TaskEngine()
        self.assertEqual(engine.transition("QUEUED"), "QUEUED")
        self.assertFalse(engine.pause())          # QUEUED cannot pause
        engine.transition("RUNNING")
        engine.finish()
        self.assertFalse(engine.pause())          # terminal cannot pause
        self.assertEqual(engine.transition("COMPLETED"), "COMPLETED")

    def test_terminal_and_not_running_admission_refusals(self):
        engine = task_engine.TaskEngine()
        allowed, reason, _fp = engine.admit("calculate", {"expression": "1"})
        self.assertEqual((allowed, reason), (False, "task not running"))
        self.assertEqual(engine.admit_retry("calculate"),
                         (False, "task not running"))
        engine.transition("RUNNING")
        engine.finish()
        allowed, reason, _fp = engine.admit("calculate", {"expression": "1"})
        self.assertEqual((allowed, reason), (False, "task finished"))
        self.assertEqual(engine.admit_retry("calculate"),
                         (False, "task finished"))
        blocked = engine.blocked
        engine.note_blocked("calculate")          # late note: no rewrite
        self.assertEqual(engine.blocked, blocked)

    def test_admit_retry_deadline_refusal(self):
        now = [100.0]
        engine = task_engine.TaskEngine(deadline_seconds=10,
                                        clock=lambda: now[0])
        engine.transition("RUNNING")
        now[0] += 11
        self.assertEqual(engine.admit_retry("calculate"),
                         (False, "task deadline exceeded"))
        self.assertEqual(engine.calls_made, 0)
        self.assertIn("deadline", [e["kind"] for e in engine.events])

    def test_finish_from_each_non_terminal_state(self):
        queued = task_engine.TaskEngine()
        self.assertEqual(queued.finish(), "COMPLETED")

        planning = task_engine.TaskEngine()
        planning.transition("PLANNING")
        self.assertEqual(planning.finish(ok=False), "FAILED")

        waiting = task_engine.TaskEngine()
        waiting.transition("RUNNING")
        waiting.transition("WAITING_APPROVAL")
        self.assertEqual(waiting.finish(), "COMPLETED")

        paused = task_engine.TaskEngine()
        paused.transition("RUNNING")
        self.assertTrue(paused.pause())
        self.assertEqual(paused.finish(), "COMPLETED")
        self.assertTrue(paused.pause_event.is_set())

        cancelling = task_engine.TaskEngine()
        cancelling.transition("RUNNING")
        cancelling.transition("CANCELLING")
        # A late success must not resurrect a cancelling task.
        self.assertEqual(cancelling.finish(ok=True), "CANCELLED")

        cancelling_partial = task_engine.TaskEngine()
        cancelling_partial.transition("RUNNING")
        cancelling_partial.note_result("calculate", "ok")
        cancelling_partial.transition("CANCELLING")
        self.assertEqual(
            cancelling_partial.finish(ok=True, partial=True), "PARTIAL")

    def test_finish_is_idempotent_once_terminal(self):
        engine = task_engine.TaskEngine()
        engine.transition("RUNNING")
        self.assertEqual(engine.finish(cancelled=True), "CANCELLED")
        self.assertEqual(engine.finish(ok=True), "CANCELLED")
        self.assertEqual(engine.record()["state"], "CANCELLED")


# --------------------------------------------------------------------- storage

class StorageCoverageTests(TempDirCase):
    def test_invalid_envelope_payloads(self):
        path = self.path / "profile.json"
        for payload in ({"__localagent_dpapi_v1__": "!!!not-base64!!!"},
                        {"__localagent_dpapi_v2__": 123}):
            path.write_text(json.dumps(payload), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "envelope"):
                storage.read_json(path)
        # Well-formed base64 that is not a DPAPI blob for this user.
        path.write_text(json.dumps(
            {"__localagent_dpapi_v1__":
             base64.b64encode(b"not a dpapi blob").decode()}),
            encoding="utf-8")
        with self.assertRaises((ValueError, OSError)):
            storage.read_json(path)

    def test_regular_file_and_decode_rejections(self):
        with self.assertRaisesRegex(ValueError, "Regular files only"):
            storage.regular_file_info(self.path)
        with self.assertRaisesRegex(ValueError, "Expected UTF-8 JSON"):
            storage.decode_json(123)
        with self.assertRaisesRegex(ValueError, "nested too deeply"):
            storage.decode_json("[" * 10000 + "]" * 10000)
        self.assertFalse(storage.valid_text("\ud800", 10))
        self.assertFalse(storage.valid_text("   ", 10))
        self.assertTrue(storage.valid_text(" ok ", 10))

    def test_read_json_hardlink_and_changed_size(self):
        path = self.path / "data.json"
        path.write_text('{"a": 1}', encoding="utf-8")
        os.link(path, self.path / "alias.json")
        with self.assertRaisesRegex(ValueError, "Unsafe or replaced"):
            storage.read_json(path)

        other = self.path / "other.json"
        other.write_text('{"a": 1}', encoding="utf-8")
        info = list(other.stat())
        info[6] += 10                       # claim a larger size
        fake = os.stat_result(info)
        with patch.object(storage, "regular_file_info", return_value=fake):
            with self.assertRaisesRegex(ValueError, "changed while reading"):
                storage.read_json(other)

    def test_write_json_refusals_leave_no_file(self):
        target = self.path / "small.json"
        with self.assertRaises(storage.JsonTooLarge):
            storage.write_json(target, {"payload": "x" * 100}, limit=10)
        self.assertFalse(target.exists())

        blocker = self.path / "blocker"
        blocker.write_text("file, not a folder", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "not a directory"):
            storage.write_json(blocker / "data.json", {})

        linked = self.path / "linked.json"
        linked.write_text("{}", encoding="utf-8")
        os.link(linked, self.path / "linked-alias.json")
        with self.assertRaisesRegex(ValueError, "Linked profile file"):
            storage.write_json(linked, {"a": 1})
        self.assertEqual(linked.read_text(encoding="utf-8"), "{}")

    def test_quarantine_missing_directory_and_links(self):
        self.assertIsNone(storage.quarantine(self.path / "missing.json"))
        self.assertIsNone(storage.quarantine(self.path))
        real = self.path / "real.json"
        real.write_text("{broken", encoding="utf-8")
        link = self.path / "link.json"
        self.symlink(real, link)
        self.assertIsNone(storage.quarantine(link))
        self.assertTrue(real.exists())

    def test_quarantine_hardlink_layouts(self):
        # Two links with no corrupt-* twin: not ours to touch.
        path = self.path / "a.json"
        path.write_text("{broken", encoding="utf-8")
        os.link(path, self.path / "a-alias.json")
        self.assertIsNone(storage.quarantine(path))
        self.assertTrue(path.exists())

        # Three links: also refused.
        os.link(path, self.path / "a-third.json")
        self.assertIsNone(storage.quarantine(path))

        # Interrupted quarantine: exactly one corrupt twin shares the
        # inode, so recovery completes the move.
        other = self.path / "b.json"
        other.write_text("{broken", encoding="utf-8")
        twin = self.path / "b.json.corrupt-20260101-000000-1"
        os.link(other, twin)
        self.assertEqual(storage.quarantine(other), twin)
        self.assertFalse(other.exists())
        self.assertEqual(twin.read_text(encoding="utf-8"), "{broken")

    def test_quarantine_os_errors_are_reported_as_none(self):
        path = self.path / "c.json"
        path.write_text("{broken", encoding="utf-8")
        os.link(path, self.path / "c.json.corrupt-x")
        with patch.object(Path, "glob", side_effect=OSError("denied")):
            self.assertIsNone(storage.quarantine(path))
        with patch.object(Path, "unlink", side_effect=OSError("denied")):
            self.assertIsNone(storage.quarantine(path))
        self.assertTrue(path.exists())

        plain = self.path / "d.json"
        plain.write_text("{broken", encoding="utf-8")
        with patch("os.link", side_effect=PermissionError("denied")):
            self.assertIsNone(storage.quarantine(plain))
        self.assertTrue(plain.exists())

    def test_quarantine_unlink_failure_removes_backup(self):
        path = self.path / "e.json"
        path.write_text("{broken", encoding="utf-8")
        real_unlink = Path.unlink

        def flaky_unlink(self, missing_ok=False):
            if self == path:
                raise OSError("denied")
            return real_unlink(self, missing_ok=missing_ok)

        with patch.object(Path, "unlink", flaky_unlink):
            self.assertIsNone(storage.quarantine(path))
        self.assertTrue(path.exists())
        self.assertEqual(list(self.path.glob("e.json.corrupt-*")), [])

    def test_quarantine_gives_up_after_backup_name_collisions(self):
        path = self.path / "f.json"
        path.write_text("{broken", encoding="utf-8")
        # Pre-create every candidate name for one frozen stamp, so
        # the loop exhausts its suffixes without overwriting any.
        # (A live clock flakes: creating 100 files can cross into a
        # second whose names were not pre-created.)
        stamp = "20270102-000000"
        base = f"f.json.corrupt-{stamp}-{os.getpid()}"
        (self.path / base).write_text("keep", encoding="utf-8")
        for suffix in range(1, 100):
            (self.path / f"{base}-{suffix}").write_text(
                "keep", encoding="utf-8")
        with patch.object(storage.time, "strftime",
                          return_value=stamp):
            self.assertIsNone(storage.quarantine(path))
        self.assertEqual(path.read_text(encoding="utf-8"), "{broken")

    def test_json_file_commit_rejects_invalid_data(self):
        path = self.path / "state.json"
        store = storage.JsonFile(path, {}, lambda data: isinstance(data, dict))
        with self.assertRaisesRegex(ValueError, "Invalid data"):
            store.commit(["not", "a", "dict"])
        self.assertEqual(store.data, {})
        self.assertFalse(path.exists())


# ------------------------------------------------------------------ writeguard

class WriteGuardCoverageTests(TempDirCase):
    def test_validate_target_refusals(self):
        with self.assertRaisesRegex(writeguard.WriteError, "No file name"):
            writeguard.validate_target("/")
        with self.assertRaisesRegex(writeguard.WriteError,
                                    "Folder does not exist"):
            writeguard.validate_target(self.path / "nope" / "out.txt")
        blocker = self.path / "blocker"
        blocker.write_text("x", encoding="utf-8")
        with self.assertRaisesRegex(writeguard.WriteError,
                                    "Folder does not exist"):
            writeguard.validate_target(blocker / "out.txt")
        target = self.path / "out.txt"
        target.write_text("old", encoding="utf-8")
        with patch.object(Path, "lstat", side_effect=PermissionError("no")):
            with self.assertRaisesRegex(writeguard.WriteError, "no"):
                writeguard.validate_target(target)

    def test_read_existing_detects_swap_and_size_change(self):
        target = self.path / "out.txt"
        target.write_text("hello", encoding="utf-8")
        info = list(target.stat())
        swapped = list(info)
        swapped[1] += 1                     # different inode
        with patch.object(writeguard, "validate_target",
                          return_value=(target, os.stat_result(swapped))):
            with self.assertRaisesRegex(writeguard.WriteError,
                                        "changed while opening"):
                writeguard.read_existing(target)
        grown = list(info)
        grown[6] += 10                      # same inode, larger size
        with patch.object(writeguard, "validate_target",
                          return_value=(target, os.stat_result(grown))):
            with self.assertRaisesRegex(writeguard.WriteError,
                                        "changed while reading"):
                writeguard.read_existing(target)

    def test_preview_binary_and_truncated_diff(self):
        result = writeguard.preview(b"\xff\xfe\x00binary", "new text")
        self.assertTrue(result["binary"])
        self.assertEqual(result["diff"], "")

        old = "\n".join(f"line {i}" for i in range(50)).encode()
        new = "\n".join(f"changed {i}" for i in range(50))
        result = writeguard.preview(old, new, max_lines=5, max_chars=40)
        self.assertTrue(result["truncated"])
        self.assertLessEqual(len(result["diff"]), 40)
        self.assertEqual(result["added"], 50)
        self.assertEqual(result["removed"], 50)

    def test_snapshot_folder_and_content_change_refused(self):
        target = self.path / "out.txt"
        target.write_text("aaaa", encoding="utf-8")
        expected = writeguard.snapshot(target)

        moved = dict(expected, parent=(0, 0))
        with self.assertRaisesRegex(writeguard.WriteError, "Folder changed"):
            writeguard.write_text(target, "bbbb", expected=moved)

        # Same size and mtime, different bytes: the hash must catch it.
        before = target.stat()
        target.write_text("zzzz", encoding="utf-8")
        os.utime(target, ns=(before.st_atime_ns, before.st_mtime_ns))
        with self.assertRaisesRegex(writeguard.WriteError, "File changed"):
            writeguard.write_text(target, "bbbb", expected=expected)
        self.assertEqual(target.read_text(encoding="utf-8"), "zzzz")

    def test_fsync_dir_tolerates_missing_directory(self):
        writeguard._fsync_dir(self.path / "missing")   # must not raise
        writeguard._fsync_dir(self.path)

    def test_oversized_existing_file_and_backup_refused(self):
        target = self.path / "big.txt"
        with open(target, "wb") as handle:
            handle.truncate(writeguard.MAX_RESTORE_BYTES + 1)
        with self.assertRaisesRegex(writeguard.WriteError, "too large"):
            writeguard.write_text(target, "small")
        self.assertEqual(target.stat().st_size,
                         writeguard.MAX_RESTORE_BYTES + 1)

        small = self.path / "small.txt"
        small.write_text("current", encoding="utf-8")
        backup = self.path / "small.txt.bak-20260101-000000-abcdef"
        with open(backup, "wb") as handle:
            handle.truncate(writeguard.MAX_RESTORE_BYTES + 1)
        with self.assertRaisesRegex(writeguard.WriteError, "too large"):
            writeguard.restore(small, backup)
        self.assertEqual(small.read_text(encoding="utf-8"), "current")

    def test_restore_missing_backup_refused(self):
        target = self.path / "out.txt"
        target.write_text("current", encoding="utf-8")
        missing = self.path / "out.txt.bak-20260101-000000-abcdef"
        with self.assertRaisesRegex(writeguard.WriteError, "no longer exists"):
            writeguard.restore(target, missing)
        self.assertEqual(target.read_text(encoding="utf-8"), "current")


# -------------------------------------------------------------------- branches

def branch_point(at, variants=None, active=0):
    if variants is None:
        variants = [
            {"messages": [{"role": "user", "content": f"old {at}"}],
             "branches": []},
            {"messages": [{"role": "user", "content": f"new {at}"}],
             "branches": []},
        ]
    return {"at": at, "active": active, "variants": variants}


class BranchesCoverageTests(unittest.TestCase):
    def test_valid_message_rejections(self):
        bad = [
            "not a dict",
            {"role": "system", "content": "x"},
            {"role": "user", "content": 123},
            {"role": "user", "content": "\ud800"},
            {"role": "user", "content": "x", "attachment": "yes"},
            {"role": "user", "content": "x", "no_memory": 1},
            {"role": "tool", "content": "x", "tool_name": "  "},
            {"role": "tool", "content": "x", "tool_name": "t" * 129},
            {"role": "user", "content": "x", "tool_calls": []},
            {"role": "assistant", "content": "x",
             "tool_calls": [{}] * 5},
            {"role": "assistant", "content": "x", "tool_calls": ["no"]},
        ]
        for message in bad:
            self.assertFalse(branches.valid_message(message), repr(message))
        self.assertTrue(branches.valid_message(
            {"role": "assistant", "content": "x", "tool_calls": [{}]}))

    def test_valid_branches_rejections(self):
        self.assertFalse(branches.valid_branches([], depth=branches.MAX_DEPTH + 1))
        self.assertFalse(branches.valid_branches("nope"))
        self.assertFalse(branches.valid_branches([branch_point(0)] * 51))

        cases = []
        point = branch_point(0); point["extra"] = 1; cases.append([point])
        cases.append(["not a dict"])
        cases.append([branch_point(True)])                    # bool is not int
        cases.append([branch_point(2), branch_point(2)])      # not increasing
        cases.append([branch_point(branches.MAX_MESSAGES + 1)])
        point = branch_point(0); point["variants"] = point["variants"][:1]
        cases.append([point])                                 # too few variants
        point = branch_point(0); point["active"] = 2; cases.append([point])
        point = branch_point(0); point["active"] = True; cases.append([point])
        point = branch_point(0); point["variants"][0] = "nope"; cases.append([point])
        point = branch_point(0); point["variants"][0]["extra"] = 1
        cases.append([point])
        point = branch_point(0)
        point["variants"][0]["messages"] = [{"role": "bad", "content": "x"}]
        cases.append([point])
        point = branch_point(0)
        point["variants"][0]["branches"] = [branch_point(5)]  # outside tail
        cases.append([point])
        point = branch_point(0)
        point["variants"][0]["messages"] = []
        point["variants"][0]["branches"] = [branch_point(0)]
        cases.append([point])                                 # nested in empty
        point = branch_point(0)
        point["variants"][0]["branches"] = [{"at": "x"}]      # nested malformed
        cases.append([point])
        for points in cases:
            self.assertFalse(branches.valid_branches(points), repr(points)[:120])
        self.assertTrue(branches.valid_branches([branch_point(0)]))

    def test_edit_with_non_list_branches_state(self):
        chat = [{"role": "user", "content": "hello"}]
        state = {"branches": {}}
        branches.edit_user(chat, state, 0, "edited")
        self.assertEqual(chat[0]["content"], "edited")
        self.assertEqual(len(state["branches"][0]["variants"]), 2)

    def test_fork_out_of_range_rolls_back(self):
        chat = [{"role": "user", "content": "hello"}]
        state = {}
        with self.assertRaisesRegex(branches.BranchError, "No such message"):
            branches._fork(chat, state, 5, [])
        self.assertEqual(chat, [{"role": "user", "content": "hello"}])
        self.assertEqual(state, {})

    def test_fork_limit_violations_roll_back(self):
        # Existing point, but the tree is already structurally invalid
        # (duplicate sibling): appending a variant must roll back.
        chat = [{"role": "user", "content": "a"},
                {"role": "assistant", "content": "b"}]
        state = {"branches": [branch_point(0), branch_point(0)]}
        before_chat, before_state = copy.deepcopy(chat), copy.deepcopy(state)
        with self.assertRaisesRegex(branches.BranchError, "limit"):
            branches.edit_user(chat, state, 0, "edited")
        self.assertEqual(chat, before_chat)
        self.assertEqual(state, before_state)

        # New point capturing duplicate later points also rolls back.
        state = {"branches": [branch_point(2), branch_point(2)]}
        chat = [{"role": "user", "content": str(i)} for i in range(4)]
        before_chat, before_state = copy.deepcopy(chat), copy.deepcopy(state)
        with self.assertRaisesRegex(branches.BranchError, "limit"):
            branches.edit_user(chat, state, 0, "edited")
        self.assertEqual(chat, before_chat)
        self.assertEqual(state, before_state)

    def test_too_many_branch_points(self):
        chat = [{"role": "user", "content": str(i)} for i in range(60)]
        state = {"branches": [branch_point(at) for at in range(10, 60)]}
        self.assertEqual(len(state["branches"]), branches.MAX_POINTS)
        with self.assertRaisesRegex(branches.BranchError, "Too many"):
            branches.edit_user(chat, state, 0, "edited")
        self.assertEqual(chat[0]["content"], "0")

    def test_switch_refusals_roll_back(self):
        chat = [{"role": "user", "content": "old 0"}]
        state = {"branches": [branch_point(0)]}
        with self.assertRaisesRegex(branches.BranchError, "No such branch"):
            branches.switch(chat, state, (), delta=1)
        with self.assertRaisesRegex(branches.BranchError, "No variant chosen"):
            branches.switch(chat, state, (0,))
        for index in (2, -1, True, "1"):
            with self.assertRaisesRegex(branches.BranchError, "No such version"):
                branches.switch(chat, state, (0,), index=index)
        self.assertEqual(chat[0]["content"], "old 0")
        self.assertEqual(state["branches"][0]["active"], 0)

    def test_switch_into_invalid_tree_rolls_back(self):
        chat = [{"role": "user", "content": "old 0"},
                {"role": "assistant", "content": "reply"}]
        state = {"branches": [branch_point(0), branch_point(0)]}
        before_chat, before_state = copy.deepcopy(chat), copy.deepcopy(state)
        with self.assertRaisesRegex(branches.BranchError, "limit"):
            branches.switch(chat, state, (0,), index=1)
        self.assertEqual(chat, before_chat)
        self.assertEqual(state, before_state)

    def test_sanitize_tool_calls_failure(self):
        state = {"branches": [branch_point(0, variants=[
            {"messages": [{"role": "assistant", "content": "x",
                           "tool_calls": [{"bad": 1}]}], "branches": []},
            {"messages": [{"role": "assistant", "content": "y"}],
             "branches": []},
        ])]}
        def convert(call):
            raise ValueError("unparseable")
        self.assertFalse(branches.sanitize_tool_calls(state, convert))
        self.assertFalse(branches.sanitize({}))
        self.assertFalse(branches.sanitize("not a dict"))
        self.assertTrue(branches.sanitize({"branches": [branch_point(0)]}))
        self.assertTrue(branches.sanitize_tool_calls(
            {"branches": []}, convert))


# ------------------------------------------------- updater (metadata only)

class FakeUpdateResponse:
    def __init__(self, body=b"", status=200, headers=None):
        self.body = body
        self.status_code = status
        self.headers = headers or {}
        self.closed = False

    def iter_content(self, _size):
        if isinstance(self.body, list):
            yield from self.body
        elif self.body:
            yield self.body

    def close(self):
        self.closed = True


def release_payload(**overrides):
    payload = {
        "tag_name": "v9.9.9",
        "name": "LocalAgent 9.9.9",
        "body": "notes",
        "draft": False,
        "prerelease": False,
        "html_url": ("https://github.com/zihengyin5/LocalAgent-Desktop"
                     "/releases/tag/v9.9.9"),
        "assets": [],
    }
    payload.update(overrides)
    return payload


class UpdaterCoverageTests(TempDirCase):
    def test_parse_version_and_is_newer_malformed(self):
        for value in (None, 123, "", "v1.2", "1.2.3.4", "v" + "9" * 40,
                      "v1.2.x", "release-1.2.3"):
            self.assertIsNone(updater.parse_version(value), repr(value))
        self.assertFalse(updater.is_newer("garbage", "1.0.0"))
        self.assertFalse(updater.is_newer("2.0.0", "garbage"))
        self.assertTrue(updater.is_newer(" v2.0.0 ", "1.9.9"))

    def test_parse_release_malformed_payloads(self):
        for payload in (None, [], "text", 42):
            with self.assertRaisesRegex(updater.UpdateError, "Unexpected"):
                updater.parse_release(payload)
        for payload in (release_payload(draft=True),
                        release_payload(prerelease=True)):
            with self.assertRaisesRegex(updater.UpdateError, "stable"):
                updater.parse_release(payload)
        for tag in (None, "", "latest", "v9.9", 999):
            with self.assertRaisesRegex(updater.UpdateError, "version tag"):
                updater.parse_release(release_payload(tag_name=tag))

    def test_parse_release_hostile_page_url_falls_back(self):
        hostile = [
            123,
            "https://evil.example/zihengyin5/LocalAgent-Desktop"
            "/releases/tag/v9.9.9",
            "http://github.com/zihengyin5/LocalAgent-Desktop"
            "/releases/tag/v9.9.9",
            "https://github.com@evil.example/releases/tag/v9.9.9",
            "https://github.com/zihengyin5/LocalAgent-Desktop"
            "/releases/tag/v1.0.0",                       # wrong release
            "https://github.com/zihengyin5/LocalAgent-Desktop"
            "/releases/tag/%2e%2e/v9.9.9",                # encoded dot segment
            "https://github.com/zihengyin5/LocalAgent-Desktop"
            "/releases/tag/v9.9.9?next=evil",
            "https://github.com/zihengyin5/LocalAgent-Desktop"
            "/releases/tag/v9.9.9#fragment",
            "https://github.com\\@evil.example/releases/tag/v9.9.9",
        ]
        for url in hostile:
            release = updater.parse_release(release_payload(html_url=url))
            self.assertEqual(release.page_url, updater.RELEASES_URL, url)
            self.assertEqual(release.version, "9.9.9")

    def test_parse_release_name_and_notes_sanitised(self):
        release = updater.parse_release(release_payload(
            name=123, body=None, assets="not-a-list"))
        self.assertEqual(release.name, "v9.9.9")
        self.assertEqual(release.notes, "")
        release = updater.parse_release(release_payload(
            name="n" * 500, body="b" * 9000,
            assets=[123, None, {"name": "x.exe"}]))
        self.assertEqual(len(release.name), 200)
        self.assertEqual(len(release.notes), 4000)

    def test_fetch_latest_http_and_body_errors(self):
        with self.assertRaisesRegex(updater.UpdateError, "HTTP 500"):
            updater.fetch_latest(
                get=lambda *a, **k: FakeUpdateResponse(b"err", status=500))
        with self.assertRaisesRegex(updater.UpdateError, "too large"):
            updater.fetch_latest(get=lambda *a, **k: FakeUpdateResponse(
                [b"x" * 600000, b"y" * 600000]))
        for body in (b"not json", b"\xff\xfe invalid utf8", b"[1, 2]"):
            with self.assertRaises(updater.UpdateError):
                updater.fetch_latest(
                    get=lambda *a, _b=body, **k: FakeUpdateResponse(_b))

    def test_fetch_latest_redirect_loop_and_hostile_redirect(self):
        def loop(url, **kwargs):
            return FakeUpdateResponse(
                status=302,
                headers={"Location": "https://api.github.com/again"})
        with self.assertRaisesRegex(updater.UpdateError, "Too many"):
            updater.fetch_latest(get=loop)

        for location in ("http://api.github.com/x",
                         "https://evil.example/x",
                         "https://user@api.github.com/x",
                         "https://api.github.com\\@evil.example/x"):
            def hostile(url, _loc=location, **kwargs):
                return FakeUpdateResponse(status=302,
                                          headers={"Location": _loc})
            with self.assertRaisesRegex(updater.UpdateError, "Refused",
                                        msg=location):
                updater.fetch_latest(get=hostile)

    def test_fetch_latest_rate_limit_fallback_rejections(self):
        def make(location):
            def get(url, **kwargs):
                if "api.github.com" in url:
                    return FakeUpdateResponse(b"rate", status=429)
                return FakeUpdateResponse(
                    status=302, headers={"Location": location})
            return get
        for location in ("", "https://evil.example/releases/tag/v9.9.9",
                         "https://github.com/other/repo/releases/tag/v9.9.9",
                         "https://github.com/zihengyin5/LocalAgent-Desktop"
                         "/releases/tag/not-a-version"):
            with self.assertRaisesRegex(updater.UpdateError,
                                        "latest release tag", msg=location):
                updater.fetch_latest(get=make(location))

    def test_default_get_closes_session_on_error(self):
        session = Mock()
        session.get.side_effect = RuntimeError("network down")
        with patch.object(updater.requests, "Session", return_value=session):
            with self.assertRaisesRegex(RuntimeError, "network down"):
                updater._default_get("https://api.github.com/x")
        self.assertFalse(session.trust_env)
        session.close.assert_called_once()

    def test_update_state_broken_file_never_blocks(self):
        state = updater.UpdateState(self.path)
        state.file.error = "update.json: broken"
        state.record(now=123456, skipped="9.9.9")   # must not raise
        self.assertFalse(state.skipped("9.9.9"))

        # A malformed state file on disk loads as defaults, not a crash.
        (self.path / "update.json").write_text(
            json.dumps({"last_check": "soon", "skipped": "not-a-version"}),
            encoding="utf-8")
        reopened = updater.UpdateState(self.path)
        self.assertTrue(reopened.file.error)
        self.assertTrue(reopened.due(now=2000000000))


# ------------------------------------------------------------------------- web

class WebCoverageTests(unittest.TestCase):
    def test_public_ip_classification(self):
        self.assertFalse(web._public_ip("not-an-ip"))
        self.assertFalse(web._public_ip("999.1.1.1"))
        self.assertTrue(web._public_ip("93.184.216.34"))
        self.assertTrue(web._public_ip("2606:4700:4700::1111"))
        for ip in ("10.0.0.1", "127.0.0.1", "192.0.0.1", "224.0.0.1",
                   "::1", "fe80::1", "2002:7f00:1::1", "2001::1",
                   "3fff::1"):
            self.assertFalse(web._public_ip(ip), ip)

    def test_validate_url_malformed(self):
        for url in (None, 123, "https://example.com:99999/",
                    "https://example.com:abc/",
                    "https://example.com:0443/",       # authority mismatch
                    "https://example.com:8443/",
                    "https://exa mple.com/",
                    "https://-bad-.example.com/",
                    "https://example..com/",
                    "https://intranet/",
                    "https://host.local/",
                    "https://host.internal/",
                    "https://" + "a" * 250 + ".com/"):
            with self.assertRaises(web.WebError, msg=repr(url)):
                web.validate_url(url)

    def test_resolve_public_dns_failure_empty_and_cap(self):
        def boom(host, port, proto=0):
            raise OSError("no such host")
        with self.assertRaisesRegex(web.WebError, "DNS lookup failed"):
            web.resolve_public("example.com", resolver=boom)
        with self.assertRaisesRegex(web.WebError, "non-public"):
            web.resolve_public("example.com", resolver=lambda *a, **k: [])

        def many(host, port, proto=0):
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "",
                     (f"93.184.216.{i}", port)) for i in range(1, 30)]
        ips = web.resolve_public("example.com", resolver=many)
        self.assertEqual(len(ips), 16)

    def test_fetch_redirect_refusals_and_http_errors(self):
        def redirect(location):
            return lambda ip, host, port, path: (
                302, {"location": location}, b"")
        for location in ("http://example.com/", "https://127.0.0.1/admin",
                         "https://10.0.0.5/", "https://user:pw@example.com/",
                         "https://example.com:8443/"):
            with self.assertRaises(web.WebError, msg=location):
                web.fetch("https://example.com/", public_resolver,
                          redirect(location))
        with self.assertRaisesRegex(web.WebError, "without location"):
            web.fetch("https://example.com/", public_resolver,
                      lambda *a: (302, {}, b""))
        with self.assertRaisesRegex(web.WebError, "HTTP 404"):
            web.fetch("https://example.com/", public_resolver,
                      lambda *a: (404, {}, b"nope"))
        with self.assertRaisesRegex(web.WebError, "Too many redirects"):
            web.fetch("https://example.com/", public_resolver,
                      redirect("https://example.com/loop"))

    def test_fetch_redirect_followed_to_public_page(self):
        calls = []
        def connector(ip, host, port, path):
            calls.append(path)
            if len(calls) == 1:
                return 301, {"location": "/final"}, b""
            return 200, {"content-type": "text/plain"}, b"landed"
        url, _title, text = web.fetch("https://example.com/start",
                                      public_resolver, connector)
        self.assertEqual(url, "https://example.com/final")
        self.assertEqual(text, "landed")

    def test_fetch_connection_failure_and_pinned_path(self):
        def refused(ip, host, port, path):
            raise ConnectionRefusedError("refused")
        with self.assertRaisesRegex(web.WebError, "Connection failed"):
            web.fetch("https://example.com/", public_resolver, refused)

        with patch.object(web, "_pinned_get",
                          return_value=(200, {"content-type": "text/plain"},
                                        b"pinned")) as pinned:
            _url, _title, text = web.fetch("https://example.com/x",
                                           public_resolver, connector=None)
        self.assertEqual(text, "pinned")
        self.assertEqual(pinned.call_args.args[:4],
                         ("93.184.216.34", "example.com", 443, "/x"))

    def test_fetch_cancelled_before_connect(self):
        cancel = threading.Event()
        cancel.set()
        connector = Mock()
        with self.assertRaisesRegex(web.WebError, "stopped"):
            web.fetch("https://example.com/", public_resolver, connector,
                      cancel=cancel)
        connector.assert_not_called()

    def test_decode_truncation_and_bad_encoding(self):
        text, truncated = web._decode_flagged(b"x" * (web.MAX_BYTES + 5), {})
        self.assertTrue(truncated)
        self.assertEqual(len(text), web.MAX_BYTES)

        bomb = zlib.compress(b"y" * (web.MAX_BYTES * 4 + 100))
        text, truncated = web._decode_flagged(
            bomb, {"content-encoding": "deflate"})
        self.assertTrue(truncated)
        self.assertEqual(len(text), web.MAX_BYTES * 4)

        with self.assertRaisesRegex(web.WebError, "Could not decode"):
            web._decode_flagged(b"not gzip", {"content-encoding": "gzip"})
        with self.assertRaisesRegex(web.WebError, "Unsupported"):
            web._decode_flagged(b"data", {"content-encoding": "br"})

    def test_html_and_search_parser_failures_are_tolerated(self):
        class BrokenText:
            def __init__(self):
                self.title = "T"
                self.parts = ["body"]
            def feed(self, markup):
                raise ValueError("broken markup")
        with patch.object(web, "_Text", BrokenText):
            self.assertEqual(web.html_to_text("<p>x"), ("T", "body"))

        class BrokenResults:
            def __init__(self):
                self.results = []
            def feed(self, markup):
                raise ValueError("broken markup")
        with patch.object(web, "_Results", BrokenResults):
            self.assertEqual(web.parse_search("<h2>x"), [])

    def test_parse_search_limit_and_bad_bing_link(self):
        markup = "".join(
            f'<h2><a href="https://example{i}.com/">Title {i}</a></h2>'
            for i in range(5))
        self.assertEqual(len(web.parse_search(markup, limit=2)), 2)
        bad = ('<h2><a href="https://www.bing.com/ck/a?u=a1__8">T</a></h2>')
        self.assertEqual(web.parse_search(bad), [])

    def _search_connector(self, ddg, bing):
        def connector(ip, host, port, path):
            return ddg if "duckduckgo" in host else bing
        return connector

    def test_search_redirect_outside_provider_falls_through(self):
        ddg = (302, {"location": "https://example.com/evil"}, b"")
        bing = (200, {"content-type": "text/html"},
                b'<h2><a href="https://example.com/page">Found</a></h2>')
        results = web.search("query", public_resolver,
                             self._search_connector(ddg, bing))
        self.assertEqual(results[0]["url"], "https://example.com/page")

    def test_search_provider_errors(self):
        with self.assertRaisesRegex(web.WebError, "Search HTTP 503"):
            web.search("query", public_resolver, self._search_connector(
                (503, {}, b""), (503, {}, b"")))
        loop_ddg = (302, {"location": "https://html.duckduckgo.com/loop"},
                    b"")
        loop_bing = (302, {"location": "https://www.bing.com/loop"}, b"")
        with self.assertRaisesRegex(web.WebError, "Too many redirects"):
            web.search("query", public_resolver,
                       self._search_connector(loop_ddg, loop_bing))
        empty = (200, {"content-type": "text/html"}, b"<html></html>")
        with self.assertRaisesRegex(web.WebError, "no results"):
            web.search("query", public_resolver,
                       self._search_connector(empty, empty))

    def test_pinned_get_cancel_interrupts_tls(self):
        cancel = threading.Event()
        tls = Mock()
        raw = Mock()
        context = Mock()
        context.wrap_socket.return_value = tls

        class SlowConnection:
            def __init__(self, *args, **kwargs):
                self.sock = None
            def request(self, *args, **kwargs):
                time.sleep(0.45)
                raise ConnectionResetError("interrupted")
            def close(self):
                pass

        threading.Timer(0.05, cancel.set).start()
        with patch.object(web.socket, "create_connection", return_value=raw), \
                patch.object(web.ssl, "create_default_context",
                             return_value=context), \
                patch.object(web.http.client, "HTTPConnection",
                             SlowConnection):
            with self.assertRaises(ConnectionResetError):
                web._pinned_get("93.184.216.34", "example.com", 443, "/",
                                cancel, time.monotonic() + 10)
        tls.shutdown.assert_called()


# ------------------------------------------------------------------------ core

@contextmanager
def fake_local_response(lines):
    response = Mock()
    response.headers = {}
    response.raw = object()          # no urllib3 internals to wake
    response.iter_content.return_value = lines
    yield response


class CoreCoverageTests(TempDirCase):
    def tearDown(self):
        core.forget_capabilities()

    def test_hardware_without_nvidia_smi(self):
        with patch.object(core.shutil, "which", return_value=None), \
                patch.object(core.subprocess, "check_output",
                             side_effect=OSError("missing")):
            info = core.hardware()
        self.assertEqual(info["gpu"], "—")
        self.assertEqual(info["vram"], 0)

    def test_local_model_names_malformed_entries(self):
        bad = [
            {"models": ["not-a-dict"]},
            {"models": [{"name": "demo:latest", "remote_host": 123}]},
            {"models": [{"name": "demo:latest", "remote_model": ["x"]}]},
            {"models": [{"name": "demo:latest", "model": "other:latest"}]},
        ]
        for data in bad:
            with self.assertRaises(ValueError, msg=repr(data)):
                core.local_model_names(data)

    def test_capability_cache_clear_and_unknown_names(self):
        core._capabilities["demo:latest"] = frozenset({"completion"})
        core._capabilities_unknown_until["demo:latest"] = 9999999999
        core.forget_capabilities()
        self.assertEqual(core._capabilities, {})
        self.assertEqual(core._capabilities_unknown_until, {})
        self.assertIsNone(core.cached_capabilities(123))
        self.assertIsNone(core.cached_capabilities(None))

    def test_chat_models_keeps_model_when_probe_fails(self):
        with patch.object(core, "model_capabilities",
                          side_effect=RuntimeError("ollama down")):
            self.assertEqual(core.chat_models(["custom-xyz"]),
                             ["custom-xyz"])

    def test_response_parts_with_broken_headers(self):
        class BadHeaders:
            def get(self, *args):
                raise AttributeError("broken headers")

        class Reply:
            headers = BadHeaders()
            raw = None
            def iter_content(self, chunk_size=1):
                yield b"one"
                yield b"two"
        self.assertEqual(list(core._response_parts(Reply())),
                         [b"one", b"two"])

    def test_records_total_size_cap(self):
        piece = b"x" * 999999 + b"\n"
        reply = Mock()
        reply.headers = {}
        reply.raw = None
        reply.iter_content.return_value = [piece] * 135
        with self.assertRaisesRegex(ValueError, "Oversized Ollama response"):
            for _line in core.records(reply, threading.Event()):
                pass

    def test_without_tools_preserves_non_dict_messages(self):
        payload = {"model": "demo", "tools": [{}], "messages": [
            "raw",
            {"role": "tool", "content": "out", "tool_name": "calculate"},
            {"role": "assistant", "content": "hi",
             "tool_calls": [{"function": {"name": "calculate"}}]},
        ]}
        plain = core._without_tools(payload)
        self.assertNotIn("tools", plain)
        self.assertEqual(plain["messages"][0], "raw")
        self.assertEqual(plain["messages"][1],
                         {"role": "user", "content": "out"})
        self.assertNotIn("tool_calls", plain["messages"][2])

    def test_stream_endpoint_and_model_refusals(self):
        with self.assertRaises(core.LocalModelError):
            list(core.stream("/api/chat", {"model": "nomic-embed-text"}))
        with self.assertRaisesRegex(core.LocalModelError, "Cloud models"):
            list(core.stream("/api/pull", {"model": "demo:cloud"}))
        with self.assertRaisesRegex(ValueError, "Unsupported"):
            list(core.stream("/api/generate", {"model": "demo"}))

    def test_stream_tools_retry_rechecks_model_and_deadline(self):
        def becomes_embedding(endpoint, payload, cancel=None, deadline=600):
            payload["model"] = "nomic-embed-text"
            raise RuntimeError("model does not support tools")
            yield  # pragma: no cover - generator marker
        payload = {"model": "demo", "tools": [{}], "messages": []}
        with patch.object(core, "require_local_model", return_value=None), \
                patch.object(core, "_stream", side_effect=becomes_embedding):
            with self.assertRaises(core.LocalModelError):
                list(core.stream("/api/chat", payload))

        def slow_failure(endpoint, payload, cancel=None, deadline=600):
            time.sleep(0.05)
            raise RuntimeError("model does not support tools")
            yield  # pragma: no cover - generator marker
        payload = {"model": "demo", "tools": [{}], "messages": []}
        with patch.object(core, "require_local_model", return_value=None), \
                patch.object(core, "_stream", side_effect=slow_failure):
            with self.assertRaisesRegex(RuntimeError, "timed out"):
                list(core.stream("/api/chat", payload, deadline=0.01))

    def _acquire_all_readers(self):
        acquired = 0
        try:
            while core._readers.acquire(timeout=0.05):
                acquired += 1
                if acquired == 4:
                    break
        except Exception:
            pass
        self.addCleanup(self._release_readers, acquired)
        return acquired

    @staticmethod
    def _release_readers(count):
        for _ in range(count):
            try:
                core._readers.release()
            except ValueError:
                break

    def test_stream_cancel_and_deadline_while_readers_busy(self):
        self.assertEqual(self._acquire_all_readers(), 4)
        cancel = threading.Event()
        threading.Timer(0.15, cancel.set).start()
        with self.assertRaises(core.StreamCancelled):
            list(core._stream("/api/chat", {}, cancel=cancel, deadline=5))
        with self.assertRaisesRegex(RuntimeError, "timed out"):
            list(core._stream("/api/chat", {}, deadline=0.25))

    def test_stream_previous_requests_still_closing(self):
        self.assertEqual(self._acquire_all_readers(), 4)
        started = time.monotonic()
        with self.assertRaisesRegex(RuntimeError, "still closing"):
            list(core._stream("/api/chat", {}, deadline=30))
        self.assertGreaterEqual(time.monotonic() - started, 1.8)

    def test_stream_reader_thread_start_failure_releases_slot(self):
        class BrokenThread:
            def __init__(self, target=None, daemon=None):
                self.target = target
            def start(self):
                raise RuntimeError("cannot start thread")
        with patch.object(core.threading, "Thread", BrokenThread):
            with self.assertRaisesRegex(RuntimeError, "cannot start"):
                list(core._stream("/api/chat", {}))
        # The reader slot taken before start() must have been returned.
        self.assertTrue(core._readers.acquire(timeout=1))
        core._readers.release()

    def test_stream_preset_cancel_refused(self):
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(core.StreamCancelled):
            list(core._stream("/api/chat", {}, cancel=cancel))

    def test_stream_blank_invalid_and_error_events(self):
        lines = [b"\n", b'{"done": true}\n']
        with patch.object(core, "local_request",
                          lambda *a, **k: fake_local_response(lines)):
            self.assertEqual(list(core._stream("/api/chat", {})),
                             [{"done": True}])
        with patch.object(core, "local_request",
                          lambda *a, **k: fake_local_response([b"[]\n"])):
            with self.assertRaisesRegex(ValueError, "Invalid Ollama"):
                list(core._stream("/api/chat", {}))
        with patch.object(core, "local_request",
                          lambda *a, **k: fake_local_response(
                              [b'{"error": "model exploded"}\n'])):
            with self.assertRaisesRegex(RuntimeError, "model exploded"):
                list(core._stream("/api/chat", {}))

    def test_stream_cancel_after_line_received(self):
        cancel = threading.Event()
        real_queue = queue.Queue

        class CancellingQueue:
            def __init__(self, maxsize=0):
                self.inner = real_queue(maxsize)
            def put(self, item, timeout=None):
                self.inner.put(item, timeout=timeout)
            def get(self, timeout=None):
                item = self.inner.get(timeout=timeout)
                if isinstance(item, (bytes, bytearray)) and item.strip():
                    cancel.set()
                return item

        lines = [b'{"done": false}\n', b'{"done": true}\n']
        with patch.object(core.queue, "Queue", CancellingQueue), \
                patch.object(core, "local_request",
                             lambda *a, **k: fake_local_response(lines)):
            with self.assertRaises(core.StreamCancelled):
                list(core._stream("/api/chat", {}, cancel=cancel))

    def test_stream_publish_survives_full_queue(self):
        real_queue = queue.Queue
        lines = [b'{"done": false}\n'] * 10
        with patch.object(core.queue, "Queue",
                          lambda maxsize=0: real_queue(1)), \
                patch.object(core, "local_request",
                             lambda *a, **k: fake_local_response(lines)):
            stream = core._stream("/api/chat", {})
            self.assertEqual(next(stream), {"done": False})
            time.sleep(0.35)         # reader blocks on the full queue
            stream.close()
        # Reader slot is returned once the blocked publisher notices.
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            if core._readers.acquire(timeout=0.1):
                core._readers.release()
                break
        else:
            self.fail("reader slot was not released")

    def test_stream_reader_stopped_before_headers(self):
        cancel = threading.Event()
        release = threading.Event()

        @contextmanager
        def slow_request(*args, **kwargs):
            release.wait(5)
            with fake_local_response([b'{"done": true}\n']) as response:
                yield response

        threading.Timer(0.15, cancel.set).start()
        with patch.object(core, "local_request", slow_request):
            with self.assertRaises(core.StreamCancelled):
                list(core._stream("/api/chat", {}, cancel=cancel))
            release.set()
            time.sleep(0.3)          # reader wakes, sees stopped, exits
        self.assertTrue(core._readers.acquire(timeout=2))
        core._readers.release()

    def test_stream_close_tolerates_unwakeable_response(self):
        release = threading.Event()

        def lines():
            yield b'{"done": false}\n'
            release.wait(5)
            yield b'{"done": true}\n'

        response = Mock()
        response.headers = {}
        response.raw = object()
        response.iter_content.return_value = lines()

        @contextmanager
        def request(*args, **kwargs):
            yield response

        with patch.object(core, "local_request", request):
            stream = core._stream("/api/chat", {})
            self.assertEqual(next(stream), {"done": False})
            stream.close()           # raw has no socket to shut down
            release.set()
            time.sleep(0.2)

    def test_local_request_error_body_is_bounded(self):
        with patch.object(core.requests, "Session") as factory:
            client = factory.return_value.__enter__.return_value
            response = client.request.return_value.__enter__.return_value
            response.status_code = 500
            response.iter_content.return_value = [
                b"x" * 5000, b"y" * 5000, b"z" * 5000]
            with self.assertRaisesRegex(RuntimeError, "Ollama 500"):
                with core.local_request("POST", "/api/chat", json={}):
                    pass

    def test_pull_progress_malformed(self):
        with self.assertRaisesRegex(ValueError, "Invalid pull response"):
            core.pull_progress("not a dict")
        with self.assertRaisesRegex(ValueError, "download failed"):
            core.pull_progress({"error": "download failed"})

    def test_trim_overflow_and_trim_messages_edges(self):
        assistant_only = [{"role": "assistant", "content": "x" * 100},
                          {"role": "assistant", "content": "y" * 100},
                          {"role": "assistant", "content": "z" * 100}]
        self.assertTrue(core.trim_overflow(assistant_only, budget=50))
        self.assertFalse(core.trim_overflow(assistant_only, budget=500))
        self.assertIs(core.trim_messages(assistant_only, budget=50),
                      assistant_only)

        single_turn = [{"role": "user", "content": "x" * 100},
                       {"role": "assistant", "content": "y" * 100},
                       {"role": "assistant", "content": "z" * 100}]
        # Nothing before the latest (only) user turn can be dropped.
        self.assertIs(core.trim_messages(single_turn, budget=50), single_turn)

    def test_tool_result_calculator_paths(self):
        call = {"function": {"name": "calculate",
                             "arguments": {"expression": "2+3"}}}
        self.assertEqual(core.tool_result(call, lambda expr: True), "5")
        self.assertEqual(core.tool_result(call, lambda expr: False),
                         "Permission denied")
        bad = {"function": {"name": "calculate",
                            "arguments": {"expression": "1/0"}}}
        self.assertEqual(core.tool_result(bad, lambda expr: True),
                         "Invalid expression")
        unknown = {"function": {"name": "web_search", "arguments": {}}}
        with self.assertRaisesRegex(ValueError, "Unknown tool"):
            core.tool_result(unknown, lambda expr: True)

    def _write_history(self, data):
        path = self.path / "history.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    def test_load_malformed_histories(self):
        with self.assertRaisesRegex(ValueError, "Invalid history"):
            core.load(self._write_history(123))
        with self.assertRaisesRegex(ValueError, "Invalid conversation"):
            core.load(self._write_history({"chats": [123]}))
        with self.assertRaisesRegex(ValueError, "Invalid tool name"):
            core.load(self._write_history({"chats": [[
                {"role": "tool", "content": "x", "tool_name": ""}]]}))
        with self.assertRaisesRegex(ValueError, "Invalid tool history"):
            core.load(self._write_history({"chats": [[
                {"role": "user", "content": "x", "tool_calls": []}]]}))
        with self.assertRaisesRegex(ValueError, "Invalid tool history"):
            core.load(self._write_history({"chats": [[
                {"role": "assistant", "content": "x",
                 "tool_calls": [{}] * 5}]]}))

    def test_load_drops_branches_with_unparseable_tool_calls(self):
        state = core.conversation()
        state["branches"] = [branch_point(0, variants=[
            {"messages": [{"role": "assistant", "content": "old",
                           "tool_calls": [{"bad": 1}]}], "branches": []},
            {"messages": [{"role": "assistant", "content": "new"}],
             "branches": []},
        ])]
        path = self._write_history({
            "chats": [[{"role": "user", "content": "hi"}]],
            "states": [state],
        })
        states = []
        chats = core.load(path, states)
        self.assertEqual(chats[0][0]["content"], "hi")
        self.assertNotIn("branches", states[0])

    def test_load_recovering_reraises_when_quarantine_impossible(self):
        path = self.path / "history.json"
        path.write_text("{broken", encoding="utf-8")
        os.link(path, self.path / "history-alias.json")   # nlink=2, no twin
        with self.assertRaises(ValueError):
            core.load_recovering(path)
        self.assertTrue(path.exists())


# ------------------------------------------------------------------- knowledge

def make_library(**overrides):
    lib = {"id": "default", "name": "Default", "root": "",
           "files": {}, "mtimes": {}, "hashes": {},
           "limited": False, "errors": {}}
    lib.update(overrides)
    return lib


def make_index_document(libraries, active="default"):
    return {"version": 2, "active": active, "libraries": libraries,
            "root": "", "files": {}, "mtimes": {}, "limited": False}


def zip_bytes(parts, compression=zipfile.ZIP_DEFLATED):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression) as archive:
        for name, data in parts.items():
            archive.writestr(name, data)
    return buffer.getvalue()


def docx_bytes(body_xml):
    document = ('<?xml version="1.0"?>'
                '<w:document xmlns:w="http://schemas.openxmlformats.org/'
                'wordprocessingml/2006/main"><w:body>'
                + body_xml + "</w:body></w:document>")
    return zip_bytes({"word/document.xml": document})


def xlsx_bytes(sheets, shared=None, rels=None, extra_parts=None):
    """sheets: list of (name, rid, sheet_xml_or_None)."""
    sheet_tags = "".join(
        f'<sheet name="{name}" sheetId="{i + 1}" r:id="{rid}"/>'
        for i, (name, rid, _xml) in enumerate(sheets))
    workbook = ('<?xml version="1.0"?>'
                '<workbook xmlns="http://schemas.openxmlformats.org/'
                'spreadsheetml/2006/main" '
                'xmlns:r="http://schemas.openxmlformats.org/officeDocument/'
                '2006/relationships"><sheets>' + sheet_tags +
                "</sheets></workbook>")
    parts = {"xl/workbook.xml": workbook}
    if rels is not None:
        rel_tags = "".join(
            f'<Relationship Id="{rid}" Target="{target}"/>'
            for rid, target in rels.items())
        parts["xl/_rels/workbook.xml.rels"] = (
            '<?xml version="1.0"?><Relationships xmlns="http://schemas.'
            'openxmlformats.org/package/2006/relationships">'
            + rel_tags + "</Relationships>")
    if shared is not None:
        parts["xl/sharedStrings.xml"] = (
            '<?xml version="1.0"?><sst xmlns="http://schemas.openxmlformats.'
            'org/spreadsheetml/2006/main">' + shared + "</sst>")
    for i, (_name, _rid, sheet_xml) in enumerate(sheets):
        if sheet_xml is not None:
            parts[f"xl/worksheets/sheet{i + 1}.xml"] = (
                '<?xml version="1.0"?><worksheet xmlns="http://schemas.'
                'openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
                + sheet_xml + "</sheetData></worksheet>")
    if extra_parts:
        parts.update(extra_parts)
    return zip_bytes(parts)


def pdf_bytes(content, prefix=b""):
    return (b"%PDF-1.4\n" + prefix + b"stream\n" + content +
            b"\nendstream\n%%EOF")


class KnowledgeValidationTests(TempDirCase):
    def test_valid_index_malformed_libraries(self):
        root = str(self.path)
        cases = [
            "not a dict",
            {"version": 1, "libraries": [make_library()], "active": "default"},
            {"version": 2, "libraries": [], "active": "default"},
            {"version": 2, "libraries": "nope", "active": "default"},
            make_index_document([make_library(id="BAD ID!")]),
            make_index_document([make_library(name="")]),
            make_index_document([make_library(name="bad\x01name")]),
            make_index_document([make_library(root="relative/path")]),
            make_index_document([make_library(limited="no")]),
            make_index_document([make_library(
                files={"a.txt": 1}, mtimes={"a.txt": 0})]),   # root empty
            make_index_document([make_library(), make_library()]),  # dup ids
            make_index_document([make_library()], active="missing"),
            {"root": root, "limited": False, "files": []},    # legacy shape
        ]
        for data in cases:
            self.assertFalse(knowledge.valid_index(data), repr(data)[:140])
        self.assertTrue(knowledge.valid_index(
            make_index_document([make_library()])))

    def test_valid_index_malformed_files(self):
        root = str(self.path)
        def lib(**kw):
            base = dict(root=root, files={"a.txt": 3},
                        mtimes={"a.txt": 0})
            base.update(kw)
            return make_index_document([make_library(**base)])

        cases = [
            lib(files="nope", mtimes={}),
            lib(files={f"f{i}.txt": 0 for i in range(1001)},
                mtimes={f"f{i}.txt": 0 for i in range(1001)}),
            lib(mtimes={}),                                   # key mismatch
            lib(mtimes={"a.txt": 1.5}),
            lib(mtimes={"a.txt": True}),
            lib(hashes={"other.txt": "a" * 64}),
            lib(hashes={"a.txt": "not-a-hash"}),
            lib(errors="nope"),
            lib(errors={"a.txt": "unknown_code"}),
            lib(errors={"../evil.txt": "binary"}),
        ]
        for data in cases:
            self.assertFalse(knowledge.valid_index(data), repr(data)[:140])
        self.assertTrue(knowledge.valid_index(lib(
            hashes={"a.txt": "a" * 64}, errors={"b.txt": "binary"})))

    def test_read_bytes_refusals(self):
        root = self.path / "docs"
        root.mkdir()
        (root / "a.txt").write_bytes(b"hello")
        self.assertIsNone(knowledge._read_bytes(root, "../a.txt", 5))
        self.assertIsNone(knowledge._read_bytes(root, ".hidden.txt", 5))
        self.assertIsNone(knowledge._read_bytes(root, "a.exe", 5))
        self.assertIsNone(knowledge._read_bytes(root, "a.txt", 999))
        (root / "dir.txt").mkdir()
        self.assertIsNone(knowledge._read_bytes(root, "dir.txt", 0))

        linked = root / "linked.txt"
        (root / "target.txt").write_text("hello", encoding="utf-8")
        self.symlink(root / "target.txt", linked)
        self.assertIsNone(knowledge._read_bytes(root, "linked.txt", 5))

        hard = root / "hard.txt"
        hard.write_text("hello", encoding="utf-8")
        os.link(hard, root / "hard-alias.txt")
        self.assertIsNone(knowledge._read_bytes(root, "hard.txt", 5))
        self.assertEqual(knowledge._read_bytes(root, "a.txt", 5), b"hello")

    def test_read_bytes_root_symlink_escape(self):
        real = self.path / "real"
        real.mkdir()
        (real / "a.txt").write_text("hello", encoding="utf-8")
        link_root = self.path / "link-root"
        self.symlink(real, link_root)
        self.assertIsNone(knowledge._read_bytes(link_root, "a.txt", 5))


class KnowledgeExtractTests(unittest.TestCase):
    def assert_code(self, code, name, raw, **kwargs):
        with self.assertRaises(knowledge.KnowledgeError) as caught:
            knowledge.extract_document(name, raw, **kwargs)
        self.assertEqual(caught.exception.code, code)

    def test_text_and_csv_malformed(self):
        self.assert_code("binary", "a.txt", b"a\x00b")
        self.assert_code("parse_error", "a.txt", b"\xff\xff\xff")
        self.assert_code("too_large", "a.txt", b"x" * 600000)
        segments = knowledge.extract_document("a.md", b"# Title\nbody")
        self.assertIn("Title", segments[0].text)

        self.assert_code("binary", "a.csv", b"a,b\x00c")
        self.assert_code("parse_error", "a.csv", b"\xff\xff\xff")
        self.assert_code("parse_error", "a.csv", b"a," + b"x" * 200000)
        self.assert_code("parse_error", "a.exe", b"MZ....")

    def test_segment_budget_cap(self):
        budget = knowledge._Budget()
        for i in range(knowledge.MAX_SEGMENTS):
            budget.add("", "x")
        with self.assertRaises(knowledge.KnowledgeError) as caught:
            budget.add("", "one too many")
        self.assertEqual(caught.exception.code, "too_many_entries")

    def test_zip_container_caps(self):
        many = {f"part{i}.xml": "x" for i in range(513)}
        self.assert_code("too_many_entries", "a.docx", zip_bytes(many))
        bomb = {"word/document.xml": b"\x00" * (17 * 1024 * 1024)}
        self.assert_code("zip_bomb", "a.docx", zip_bytes(bomb))
        big_part = {"word/document.xml": b"\x00" * (9 * 1024 * 1024)}
        self.assert_code("too_large", "a.docx", zip_bytes(big_part))
        self.assert_code("parse_error", "a.docx", b"not a zip at all")
        self.assert_code("parse_error", "a.docx",
                         zip_bytes({"other.xml": "<root/>"}))

    def test_zip_read_corrupt_and_lying_size(self):
        info = Mock(compress_type=zipfile.ZIP_DEFLATED, file_size=10,
                    compress_size=10)
        archive = Mock()
        archive.getinfo.return_value = info
        archive.open.side_effect = RuntimeError("encrypted")
        with self.assertRaises(knowledge.KnowledgeError) as caught:
            knowledge._zip_read(archive, "word/document.xml")
        self.assertEqual(caught.exception.code, "parse_error")

        archive = Mock()
        archive.getinfo.return_value = info
        archive.open.return_value = io.BytesIO(
            b"x" * (knowledge.MAX_ZIP_PART + 1))
        with self.assertRaises(knowledge.KnowledgeError) as caught:
            knowledge._zip_read(archive, "word/document.xml")
        self.assertEqual(caught.exception.code, "too_large")

    def test_xml_wide_encodings_and_dtd(self):
        self.assert_code("parse_error", "a.docx", zip_bytes(
            {"word/document.xml":
             "<!DOCTYPE x><root/>".encode("utf-32")}))
        with self.assertRaises(knowledge.KnowledgeError):
            knowledge._xml(b"\xff\xfe\x00\x00\xff")       # truncated utf-32
        with self.assertRaises(knowledge.KnowledgeError):
            knowledge._xml(b"<root><unclosed>")
        with self.assertRaises(knowledge.KnowledgeError):
            knowledge._xml(
                b'<?xml version="1.0" encoding="nope"?><root/>')
        # Wide encodings are recognised for the DTD scan; UTF-16 forms
        # then parse, UTF-32 forms are rejected by the XML parser.
        for encoding in ("utf-16-le", "utf-16-be", "utf-16"):
            root = knowledge._xml(
                f'<?xml version="1.0"?><root a="{encoding}"/>'
                .encode(encoding))
            self.assertEqual(root.get("a"), encoding)
        for encoding in ("utf-32-le", "utf-32-be", "utf-32"):
            with self.assertRaises(knowledge.KnowledgeError, msg=encoding):
                knowledge._xml(
                    f'<?xml version="1.0"?><root a="{encoding}"/>'
                    .encode(encoding))

    def test_docx_tab_break_and_caps(self):
        body = ("<w:p><w:r><w:t>alpha</w:t><w:tab/><w:t>beta</w:t>"
                "<w:br/><w:t>gamma</w:t><w:cr/><w:t>delta</w:t></w:r></w:p>")
        segments = knowledge.extract_document("a.docx", docx_bytes(body))
        self.assertEqual(segments[0].location, "¶1")
        self.assertIn("alpha beta", segments[0].text)
        self.assertIn("gamma", segments[0].text)

        many = "<w:p><w:r><w:t>x</w:t></w:r></w:p>" * 5001
        self.assert_code("too_many_entries", "a.docx", docx_bytes(many))
        huge = "<w:p><w:r><w:t>" + "x" * 600000 + "</w:t></w:r></w:p>"
        self.assert_code("too_large", "a.docx", docx_bytes(huge))

    def test_xlsx_sheet_resolution(self):
        row = '<row r="1"><c><v>hello</v></c></row>'
        # Absolute relationship target.
        raw = xlsx_bytes([("Data", "rId1", None)],
                         rels={"rId1": "/xl/worksheets/sheet1.xml"},
                         extra_parts={"xl/worksheets/sheet1.xml":
                                      '<?xml version="1.0"?><worksheet '
                                      'xmlns="http://schemas.openxmlformats.'
                                      'org/spreadsheetml/2006/main">'
                                      f"<sheetData>{row}</sheetData>"
                                      "</worksheet>"})
        segments = knowledge.extract_document("a.xlsx", raw)
        self.assertEqual(segments[0].text, "hello")
        self.assertEqual(segments[0].location, "Data row 1")

        # No relationships part: fall back to sheetN.xml naming.
        raw = xlsx_bytes([("Data", "rId1", row)])
        segments = knowledge.extract_document("a.xlsx", raw)
        self.assertEqual(segments[0].text, "hello")

        # Missing sheet part is skipped, the other sheet still reads.
        raw = xlsx_bytes([("Gone", "rId1", None), ("Here", "rId2", row)],
                         rels={"rId1": "worksheets/missing.xml",
                               "rId2": "worksheets/sheet2.xml"})
        segments = knowledge.extract_document("a.xlsx", raw)
        self.assertEqual([s.text for s in segments], ["hello"])

        self.assert_code("parse_error", "a.xlsx", xlsx_bytes([]))
        many = [(f"S{i}", f"rId{i}", row) for i in range(33)]
        self.assert_code("too_many_entries", "a.xlsx", xlsx_bytes(many))

    def test_xlsx_shared_strings_and_rows(self):
        shared = "<si><t>shared value</t></si>"
        row = ('<row><c t="s"><v>0</v></c><c t="s"><v>99</v></c>'
               '<c t="s"><v>junk</v></c><x>ignored</x>'
               '<c><v>plain</v></c></row>')
        raw = xlsx_bytes([("Data", "rId1", row)], shared=shared)
        segments = knowledge.extract_document("a.xlsx", raw)
        self.assertIn("shared value", segments[0].text)
        self.assertIn("plain", segments[0].text)
        self.assertEqual(segments[0].location, "Data row 1")  # r missing

        bad_row_number = '<row r="not-a-number"><c><v>x</v></c></row>'
        raw = xlsx_bytes([("Data", "rId1", bad_row_number)])
        segments = knowledge.extract_document("a.xlsx", raw)
        self.assertEqual(segments[0].location, "Data row 1")

        huge_shared = "".join(
            f"<si><t>{'x' * 2000}</t></si>" for _ in range(300))
        raw = xlsx_bytes([("Data", "rId1", row)], shared=huge_shared)
        self.assert_code("too_large", "a.xlsx", raw)

        many_shared = "<si><t>x</t></si>" * 20001
        raw = xlsx_bytes([("Data", "rId1", row)], shared=many_shared)
        self.assert_code("too_many_entries", "a.xlsx", raw)

        many_rows = '<row><c><v>x</v></c></row>' * 5001
        raw = xlsx_bytes([("Data", "rId1", many_rows)])
        self.assert_code("too_many_entries", "a.xlsx", raw)

    def test_pdf_text_operators_and_escapes(self):
        segments = knowledge.extract_document(
            "a.pdf", pdf_bytes(rb"(a\nb\101\(c\)\\d) Tj"))
        self.assertIn("a bA(c)", segments[0].text)

        segments = knowledge.extract_document(
            "a.pdf", pdf_bytes(b"[<4869> 10 (x)] TJ"))
        self.assertEqual(segments[0].text, "Hix")

        segments = knowledge.extract_document(
            "a.pdf", pdf_bytes(b"<48656C6C6F2> Tj"))      # odd hex digits
        self.assertEqual(segments[0].text, "Hello")

        segments = knowledge.extract_document(
            "a.pdf", pdf_bytes(b"((nested)) Tj"))
        self.assertEqual(segments[0].text, "(nested)")

        utf16 = "héllo".encode("utf-16-be")
        segments = knowledge.extract_document(
            "a.pdf", pdf_bytes(b"<FEFF" + utf16.hex().upper().encode()
                               + b"> Tj"))
        self.assertEqual(segments[0].text, "héllo")

        segments = knowledge.extract_document(
            "a.pdf", pdf_bytes(b"(caf\xe9) Tj"))          # cp1252 fallback
        self.assertEqual(segments[0].text, "café")

    def test_pdf_malformed_streams(self):
        self.assert_code("pdf_no_text", "a.pdf",
                         b"%PDF-1.4\nstream\n(hello) Tj\n")  # no endstream
        self.assert_code("pdf_no_text", "a.pdf",
                         pdf_bytes(b"<ZZZZ> Tj"))           # invalid hex
        self.assert_code("pdf_no_text", "a.pdf",
                         pdf_bytes(b"<48656C6C6F Tj"))      # unclosed hex
        many = b"%PDF-1.4\n" + b"stream\n(x) Tj\nendstream\n" * 201
        self.assert_code("too_many_entries", "a.pdf", many)
        # 'endstream' and 'streamX' decoys before the real stream, and a
        # CRLF stream delimiter.
        raw = (b"%PDF-1.4\nendstream streamX\n"
               b"stream\r\n(real) Tj\r\nendstream\n%%EOF")
        segments = knowledge.extract_document("a.pdf", raw)
        self.assertEqual(segments[0].text, "real")

    def test_pdf_caps_and_deadlines(self):
        big = zlib.compress(b" " * (knowledge.MAX_PDF_STREAM_BYTES + 1))
        self.assert_code("too_large", "a.pdf", pdf_bytes(big))

        past = time.monotonic() - 1
        with self.assertRaises(knowledge.KnowledgeError) as caught:
            knowledge._pdf_pieces(b" " * 9000, past)
        self.assertEqual(caught.exception.code, "parse_timeout")
        with self.assertRaises(knowledge.KnowledgeError) as caught:
            knowledge._pdf_pieces(b"[" + b" " * 9000 + b"]", past)
        self.assertEqual(caught.exception.code, "parse_timeout")

    def test_read_document_and_chunks(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.pdf").write_bytes(pdf_bytes(b"(hi) Tj"))
            with self.assertRaises(knowledge.KnowledgeError) as caught:
                knowledge.read_document(root, "a.pdf", 9999)  # size mismatch
            self.assertEqual(caught.exception.code, "unreadable")
            (root / "b.txt").write_bytes(b"a\x00b")
            with self.assertRaises(knowledge.KnowledgeError) as caught:
                knowledge.read_document(root, "b.txt", 3)
            self.assertEqual(caught.exception.code, "unreadable")

        chunks = list(knowledge.chunks("x" * 500 + "\n" + "y" * 500))
        self.assertEqual(len(chunks[0]), 501)   # split at the newline
        self.assertGreater(len(chunks), 1)


class KnowledgeIndexCoverageTests(TempDirCase):
    def make_index(self, semantic=False):
        profile = self.path / "profile"
        profile.mkdir(exist_ok=True)
        return knowledge.KnowledgeIndex(profile, semantic=semantic)

    def make_docs(self, files):
        docs = self.path / "docs"
        docs.mkdir(exist_ok=True)
        for name, text in files.items():
            target = docs / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
        return docs

    def test_library_name_and_unknown_refusals(self):
        index = self.make_index()
        for name in ("", "   ", "bad\x01name", "x" * 61, None, 123):
            with self.assertRaisesRegex(ValueError, "Invalid library name"):
                index.create_library(name)
        with self.assertRaisesRegex(ValueError, "Unknown library"):
            index.rename_library("missing", "New name")
        with self.assertRaisesRegex(ValueError, "Unknown library"):
            index.select_library("missing")
        other = index.create_library("Other")
        with self.assertRaisesRegex(ValueError, "Unknown library"):
            index.delete_library("missing")
        self.assertFalse(index.has_root())
        self.assertFalse(index.has_root("all"))
        index.delete_library(other)

    def test_library_operations_on_broken_index_file(self):
        profile = self.path / "profile"
        profile.mkdir()
        (profile / "knowledge.json").write_text("{broken", encoding="utf-8")
        index = knowledge.KnowledgeIndex(profile)
        self.assertTrue(index.file.error)
        for operation in (lambda: index.create_library("Work"),
                          lambda: index.rename_library("default", "Work"),
                          lambda: index.select_library("default"),
                          lambda: index.delete_library("default")):
            with self.assertRaises(ValueError):
                operation()

    def test_create_library_cap_and_id_collision(self):
        index = self.make_index()
        libraries = [make_library(id=f"lib-{i}", name=f"Lib {i}")
                     for i in range(knowledge.MAX_LIBRARIES)]
        index.file.data = make_index_document(libraries, active="lib-0")
        with self.assertRaisesRegex(ValueError, "Too many libraries"):
            index.create_library("One more")

        index = self.make_index()
        first = index.create_library("First")
        existing = first.removeprefix("lib-")
        ids = iter([Mock(hex=existing + "0" * 24),
                    Mock(hex="abcdef0123456789" * 2)])
        with patch.object(knowledge.uuid, "uuid4", side_effect=lambda: next(ids)):
            second = index.create_library("Second")
        self.assertEqual(second, "lib-abcdef01")
        self.assertNotEqual(second, first)

    def test_delete_library_prunes_vectors_and_tolerates_failure(self):
        docs = self.make_docs({"a.txt": "alpha beta gamma"})
        index = self.make_index()
        index.rebuild(docs)
        other = index.create_library("Other")     # becomes active
        index.select_library("default")
        prefix = vector_digest(str(docs.resolve() / "a.txt"))
        row = {"id": prefix + ":0", "kind": "chunk",
               "text_hash": "a" * 64, "model": "nomic-embed-text",
               "dim": 2, "vector": [1.0, 0.0]}
        keep_row = dict(row, id="other-prefix:0")
        index.vectors.file.data = [row, keep_row]
        index.delete_library("default")           # active library removed
        self.assertEqual(index.active_id, other)
        self.assertEqual(index.vectors.file.data, [keep_row])

        # A failing vector-cache commit must not fail the deletion.
        index2 = knowledge.KnowledgeIndex(self.path / "profile2")
        docs2 = self.make_docs({"b.txt": "delta epsilon"})
        index2.rebuild(docs2)
        index2.create_library("Spare")
        index2.select_library("default")
        prefix2 = vector_digest(str(docs2.resolve() / "b.txt"))
        index2.vectors.file.data = [dict(row, id=prefix2 + ":0")]
        with patch.object(index2.vectors.file, "commit",
                          side_effect=OSError("disk full")):
            index2.delete_library("default")      # must not raise
        self.assertEqual(len(index2.libraries()), 1)

    def test_rebuild_folder_refusals(self):
        index = self.make_index()
        with self.assertRaises((ValueError, FileNotFoundError)):
            index.rebuild(self.path / "missing")
        docs = self.make_docs({"a.txt": "alpha"})
        link = self.path / "docs-link"
        self.symlink(docs, link)
        with self.assertRaisesRegex(ValueError, "without links"):
            index.rebuild(link)
        file_target = self.path / "file.txt"
        file_target.write_text("x", encoding="utf-8")
        with self.assertRaises(NotADirectoryError):
            index.rebuild(file_target)
        with self.assertRaisesRegex(ValueError, "Select a folder again"):
            index.rebuild()                       # no root indexed yet

        # Root that is now a plain file.
        index.file.data = make_index_document(
            [make_library(root=str(file_target))])
        with self.assertRaisesRegex(ValueError, "Select a folder again"):
            index.rebuild()

    def test_rebuild_replaces_vanished_previous_root(self):
        docs = self.make_docs({"a.txt": "alpha beta"})
        index = self.make_index()
        index.file.data = make_index_document([make_library(
            root=str(self.path / "vanished"),
            files={"old.txt": 3}, mtimes={"old.txt": 0})])
        stats = index.rebuild(docs)
        self.assertEqual(stats["added"], 1)
        self.assertEqual(index.root, str(docs.resolve()))

    def test_rebuild_scan_errors_are_counted(self):
        docs = self.make_docs({"good.txt": "alpha beta",
                               "bad.txt": "gamma delta",
                               "sub/inner.txt": "epsilon zeta"})
        index = self.make_index()
        real_visible = knowledge.visible

        def flaky_visible(path):
            if Path(path).name == "bad.txt":
                raise OSError("permission denied")
            return real_visible(path)

        with patch.object(knowledge, "visible", flaky_visible):
            stats = index.rebuild(docs)
        self.assertGreaterEqual(stats["errors"], 1)
        self.assertEqual(stats["scanned"], 2)

        # An unreadable subdirectory is counted, not silently empty.
        index = self.make_index()
        real_scandir = os.scandir

        def flaky_scandir(directory):
            if Path(directory).name == "sub":
                raise PermissionError("denied")
            return real_scandir(directory)

        with patch.object(knowledge.os, "scandir", flaky_scandir):
            stats = index.rebuild(docs)
        self.assertGreaterEqual(stats["errors"], 1)

        # An unreadable root, by contrast, propagates.
        index = self.make_index()
        with patch.object(knowledge.os, "scandir",
                          side_effect=PermissionError("denied")):
            with self.assertRaises(PermissionError):
                index.rebuild(docs)

    def test_rebuild_cancellation_points(self):
        docs = self.make_docs({"a.txt": "alpha", "b.txt": "beta"})

        def cancel_after(count):
            calls = [0]
            def cancelled():
                calls[0] += 1
                return calls[0] > count
            return cancelled

        # Cancel during candidate processing (after the 2 scan checks).
        index = self.make_index()
        self.assertIsNone(index.rebuild(docs, cancelled=cancel_after(2)))
        self.assertEqual(index.root, "")

        # Cancel after processing, before commit (2 scan + 2 process).
        index = self.make_index()
        self.assertIsNone(index.rebuild(docs, cancelled=cancel_after(4)))
        self.assertEqual(index.root, "")

    def test_rebuild_progress_callback_failures_tolerated(self):
        docs = self.make_docs({"a.txt": "alpha beta"})
        index = self.make_index()

        def broken_progress(done, total):
            raise RuntimeError("ui gone")

        stats = index.rebuild(docs, progress=broken_progress)
        self.assertEqual(stats["added"], 1)
        self.assertTrue(index.has_root())
        self.assertTrue(index.has_root("all"))

    def test_rebuild_vector_prune_failure_tolerated(self):
        docs = self.make_docs({"a.txt": "alpha beta"})
        index = self.make_index()
        index.rebuild(docs)
        stale = {"id": "stale-prefix:0", "kind": "chunk",
                 "text_hash": "a" * 64, "model": "nomic-embed-text",
                 "dim": 2, "vector": [1.0, 0.0]}
        index.vectors.file.data = [stale]
        (docs / "a.txt").write_text("alpha beta gamma delta",
                                    encoding="utf-8")
        with patch.object(index.vectors.file, "commit",
                          side_effect=ValueError("cache broken")):
            stats = index.rebuild(docs)           # must not raise
        self.assertEqual(stats["updated"], 1)

    def test_search_broken_root_and_cancellation(self):
        docs = self.make_docs({"a.txt": "alpha beta gamma"})
        index = self.make_index()
        index.rebuild(docs)
        self.assertEqual(index.search("alpha", cancelled=lambda: True), [])

        calls = [0]
        def cancel_second():
            calls[0] += 1
            return calls[0] >= 2                  # after the file loop
        self.assertEqual(index.search("alpha", cancelled=cancel_second), [])

        # Root deleted after indexing: current-scope search says so.
        (docs / "a.txt").unlink()
        docs.rmdir()
        with self.assertRaisesRegex(ValueError, "Select a folder again"):
            index.search("alpha")

    def test_search_empty_file_and_lexical_cancellation(self):
        docs = self.make_docs({"empty.txt": "   \n  ",
                               "a.txt": "alpha beta gamma"})
        index = self.make_index()
        index.rebuild(docs)
        self.assertEqual(index.search("nonexistentterm"), [])

        # Cancel inside the TF-IDF document generator: no literal hit,
        # one chunk of text, cancellation lands on the generator check.
        calls = [0]
        def cancelled():
            calls[0] += 1
            # file loop (2 files) + post-literal check, then generator
            return calls[0] >= 4
        self.assertEqual(index.search("omega", cancelled=cancelled), [])

        # Cancel right after lexical scoring.
        calls = [0]
        def cancelled_later():
            calls[0] += 1
            return calls[0] >= 5
        self.assertEqual(index.search("omega", cancelled=cancelled_later),
                         [])

    def test_search_semantic_cancellation_after_rank(self):
        docs = self.make_docs({"a.txt": "alpha beta gamma"})
        index = self.make_index(semantic=True)
        index.rebuild(docs)
        index.vectors.prune = Mock()
        index.vectors.rank = Mock(
            side_effect=lambda kind, query, texts, scores, cancelled:
            [1.0] * len(texts))
        calls = [0]
        def cancelled():
            calls[0] += 1
            # file loop, post-literal, TF-IDF generator, post-lexical,
            # then the post-rank check
            return calls[0] >= 5
        self.assertEqual(index.search("omega", cancelled=cancelled), [])
        index.vectors.rank.assert_called_once()

    def test_search_semantic_best_hits_capped_at_30(self):
        files = {f"doc{i:02d}.txt": f"alpha topic number {i}"
                 for i in range(31)}
        docs = self.make_docs(files)
        index = self.make_index(semantic=True)
        index.rebuild(docs)
        index.vectors.prune = Mock()
        index.vectors.rank = Mock(
            side_effect=lambda kind, query, texts, scores, cancelled:
            [1.0] * len(texts))
        hits = index.search("omega")
        self.assertEqual(len(hits), 30)
