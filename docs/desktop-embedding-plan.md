# Desktop control & embedding — implementation plan

Implementation status (v1.0.0 development tree, unpublished; version.py 1.0.0) · Embedding recall and the desktop preview described below are implemented in this tree behind opt-in toggles; see [architecture](architecture.md) for the as-built component map and the [release draft](../RELEASE-NOTES.md) for current scope. The targets below are the original design goals, kept as a record. Windows acceptance and retrieval benchmarks remain open.
Acceptance = real usability on the user's Windows PC, not CI green alone.

## 1. Embedding retrieval (upgrade TF-IDF memory/knowledge)

Goal: semantic recall for long-term memory + folder knowledge, fully local,
no new heavy dependency, graceful fallback to today's TF-IDF.

- Model: reuse Ollama `/api/embed` (already a hard dependency of the app).
  Default `nomic-embed-text` (~274 MB); detect via `/api/tags`, offer
  one-click pull through the existing bootstrap flow; never auto-download
  without the same explicit confirmation used for the chat model.
- Storage: `~/.localagent-desktop/embeddings.json` via `storage.JsonFile`
  (atomic, size-capped). Records: {id, kind: memory|chunk, text_hash,
  model, dim, vector}. Vectors rounded to 4 decimals to bound file size;
  hard caps: 500 memories (existing), 2000 knowledge chunks, ~32 MB file.
- Chunking: knowledge files split 800 chars / 120 overlap on paragraph
  boundaries; re-index only files whose size+mtime hash changed.
- Retrieval: cosine similarity in pure Python (500–2000 vectors × 768 dims
  is <50 ms); hybrid score = 0.7·cosine + 0.3·TF-IDF so exact names/IDs
  still win. Same `<local_memory>` untrusted-data framing as today.
- Fallback: model missing / Ollama down / dim mismatch → TF-IDF path,
  UI badge shows which retriever is active. No silent quality change.
- Privacy: embeddings never leave the machine; deleting a memory deletes
  its vector; "clear all" wipes both files; disable toggle stops indexing.
- Tests: fake embedder injection (deterministic vectors) for ranking,
  dim-mismatch fallback, hash-change re-index, delete propagation,
  cap enforcement. Real-PC check: pull model, ask a paraphrased question,
  verify recall beats TF-IDF on a fixed 20-query set.

## 2. Desktop control (PawPilot-style, inside LocalAgent)

Goal: opt-in, per-action-approved desktop actions. Deterministic first,
vision model only as fallback — the PawPilot v0.9 lesson (icon clicking
is unreliable; direct launch works).

- Phase A (deterministic, no vision): app launch registry (protocol URI →
  known exe → Start-menu shortcut → web fallback), open URL/folder/file
  with allowlisted handlers, clipboard read/write, window focus by title.
  Every action: approval dialog showing exact target; dry-run mode;
  regedit/shell/arbitrary exe from model output are hard-denied.
- Phase B (vision fallback): screenshot stays local, sent only to the
  local Ollama vision model; grid-labelled crop + second verification
  pass + confidence <0.5 veto (port PawPilot's verified logic, do not
  re-invent). Per-action confirmation with the target highlighted on the
  screenshot before any click; Esc = reject; emergency stop hotkey;
  max 10 actions per task, then re-approval.
- Safety invariants: feature default OFF; separate toggle from web/MCP;
  model can never approve its own action; action log (local, capped,
  user-clearable); no typing of passwords (detect password fields is
  unreliable — instead: never type into a window whose title matches
  login/credential patterns, and warn on every type action).
- Architecture: `desktop.py` pure-logic core (intent parse, registry,
  policy) unit-testable without Qt/Windows; thin Win32 layer behind an
  interface faked in tests. Reuse `tools.py` registry + approval flow so
  desktop actions inherit the 4-round cap and denied-result handling.
- Tests: intent parsing zh/en/ja, policy denials (regedit, shell,
  credential windows), approval/denied flow, action cap, fake-Win32
  launch ordering. Real-PC check: open Bilibili/YouTube/Notepad,
  type-and-save a file, emergency stop mid-task, verify no click occurs
  without approval.

## 3. Order & review gate

1. Embedding first (lower risk, pure addition, TF-IDF fallback).
2. Desktop Phase A, real-PC verify, then Phase B.
3. When Codex quota returns: Codex reviews all code added since
   commit 3f5da68 (web/MCP + security hardening) before Phase B merges.
