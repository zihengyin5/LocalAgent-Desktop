# LocalAgent Desktop v0.5.0 · remaining work and risks

**Unpublished. Windows acceptance is open.** This register covers the local working tree on 2026-12-31. The acceptance report's section 8 recorded 119 tests, 114 passed and 5 skipped, with a psutil stub and missing Qt runtime libraries. That result predates these edits. The earlier CI artifact and v0.4.0 draft also predate fixes. The reported 88% was an estimate. No new percentage, test pass, packaged executable or release is asserted here.

## Work possible in the offline source review

| Area | Implemented locally, awaiting execution |
| --- | --- |
| Profile integrity | Apply the 32 MiB per-file limit to chat and setup too. Check regular files, links, identity and actual read length. Reject duplicate JSON keys and non-finite numbers. Limit temporary writes by encoded byte count and replace only after flush and sync. Fail closed on profile lock errors. Preserve invalid files for repair. |
| Memory and search | Avoid rescanning all eligible messages to build an excerpt. Exclude flagged attachments even in older history. Keep only query matches and document lengths for lexical scoring. Validate manifest timestamps, reject linked folder selections and skip multiply linked files. Preserve literal results when the vector cache cannot be pruned during search. |
| Model and tool boundaries | Recheck local metadata for each embedding POST. Limit non-streaming Ollama JSON to 4 MiB, Qt probes to 64 KiB and overlapping stream readers to four. Stop MCP discovery at 128 accepted tools per server. Check desktop targets and reported handlers again after approval. Stop further desktop actions on log failure. |
| Packaging and isolation | Use `version.py` for Qt, MCP, HTTP user agent and Windows file/product resources. The development version follows the previous MCP handshake. Smoke mode uses a temporary profile and skips service timers. Qt tests that mocked only history now also isolate profile paths. |
| Claims and dependencies | Reviewed all three READMEs against the current UI and limits. All five runtime packages in `requirements.txt` have direct imports. PySide6 supplies Qt including QtSvg, requests handles Ollama and installer HTTP, psutil supplies telemetry and process identity, markdown-it-py and Pygments render replies. PyInstaller is separately installed by CI for builds. Dependency resolution still needs a clean install. |

### Tests added or extended

- `test_soak.py` uses temporary directories, synthetic vectors and standard-library dependencies only. It exercises 80 memory cycles, 40 folder changes, 100 JSON replacements, repeated reopen, eviction, deletion, shared cache ownership, same-size edits, failed pruning, corrupt settings, malformed indexes, links and oversize writes. Smaller patched limits force eviction quickly. Assertions cover retained rows, bytes, contents and leftover files. These checks do not measure process memory, GPU memory or native handles.
- `test_security.py`, `test_bootstrap.py`, `test_desktop.py` and `test_embeddings.py` cover size, malformed input and changing model metadata. `test_mcp.py` checks reviewed directory and environment changes and handshake version. `test_computer.py` covers target changes and audit failure. `test_version.py` inspects generated resource text and the user agent without invoking PyInstaller.

## Three High findings · static recheck

Line references below refer to this local snapshot. The named tests describe intended coverage. These paths were inspected without running the suite.

### 1. MCP startup approval binding

**Control present.** Chat discovery passes only reviewed clients after confirmation at `main.py:1436-1456`. The independent connection test reviews and prompts at `panels.py:432-449` before the worker launches at `panels.py:345-347`. Form edits drop inherited environment values when the command or arguments change at `panels.py:404-413`.

`mcp.py:60-136` restricts common inline code options and environment overrides. Resolution, masking, the frozen launch description and executable, directory and recognized script metadata are at `mcp.py:177-274`. Startup consumes the review, recomputes the description, checks cancellation and launches the reviewed absolute program with explicit arguments and a reduced environment at `mcp.py:277-323`. The manager rechecks enabled configuration before discovery and calls at `mcp.py:536-550` and `mcp.py:573-578`. Offered-tool checks and per-call approval remain separate at `tools.py:156-177`.

Regression coverage in `test_mcp.py` includes `test_injection_environment_is_case_insensitive` (61), `test_inline_code_rejected_but_script_paths_allowed` (70), `test_approval_masks_secrets_and_resolves_executable` (82), `test_start_requires_review_and_same_executable` (102), `test_start_rejects_changed_directory_or_environment` (121) and `test_discovery_cannot_add_or_change_approved_servers` (131). See also `test_app.py:291` for form edits and `test_computer.py:161` for disabled dispatch and round limits.

**Residual risk.** The UI supplies consent. The Python review method itself records a snapshot. An approved program runs with the user's privileges even during discovery. File metadata is not a content signature. Imports, modules, dependencies, inherited system variables, changes after checking and detached descendants remain outside the guarantee.

### 2. Existing Windows Ollama executable

**Control present.** When setup finds a stopped installation, `main.py:199-216` and `main.py:691-713` capture, show and forward the expected path. `bootstrap.py:354-359` rejects a changed selection. Windows server startup at `bootstrap.py:116-125` and installer startup at `bootstrap.py:306-309` share the guarded launcher at `bootstrap.py:281-303`.

The launcher checks the expected basename and absolute local path, rejects parent traversal, links and reparse points (`storage.py:14-24`), holds a Windows read-sharing handle through process creation (`bootstrap.py:259-278`), and rechecks identity, size, modification time and cancellation. System PowerShell runs without a user profile. Verification requires success, a valid signature and exactly one matching Ollama Inc. organization at `bootstrap.py:212-256`.

Regression coverage in `test_bootstrap.py` includes `test_verify_signature` (126), `test_lookalike_signer_rejected` (138), `test_direct_launch_rechecks_after_progress_and_honors_cancel` (174), `test_existing_windows_server_requires_valid_signature` (277), `test_windows_server_link_rejected_before_signature` (304), `test_full_windows_provisioning_order` (326) and `test_windows_setup_discloses_and_passes_approved_path` (432).

**Residual risk.** A service already answering on loopback bypasses executable launch entirely. An installation can discover a new path after confirmation, still subject to signature verification. Real signer formatting, Windows trust policy, file sharing, parent directory races and loaded dependencies require Windows review. These checks supply no signature for LocalAgent itself.

### 3. Chat disclosure through cloud models

**Control present.** `core.py:88-99` disables proxy inheritance and redirects for loopback calls. `core.py:102-157` checks installed names and implicit latest tags, rejects known cloud suffixes, remote metadata and conflicting aliases, and fails closed on malformed lists. `core.py:184-196` checks the exact chat model before handing off to transport. Both initial and tool-result requests use this path through `main.py:83-91` and `main.py:1408-1464`. Private history, memory, attachments and tool results share that boundary.

Pulls may request new local models. The Qt path checks before posting and rechecks installed metadata before reporting success at `services.py:103-116` and `services.py:166-192`. Setup checks at `bootstrap.py:329-338` and `bootstrap.py:391-403`. Each embedding batch and each vision request check the model at `embeddings.py:47-57` and `desktop.py:119-129`.

Regression coverage in `test_security.py` includes `test_duplicate_remote_metadata_keys_fail_closed` (19), `test_only_installed_local_tags_and_latest_alias` (30), `test_direct_chat_checks_model_before_transport` (54) and `test_metadata_is_rechecked_and_fails_closed` (65). See `test_app.py:253,269,279` for edited models, tool follow-ups and pull refusal, `test_desktop.py:113,159` for pull verification, `test_bootstrap.py:228,365` for setup and `test_embeddings.py:91` for a remote switch between query and document batches.

**Residual risk.** The service can misreport metadata or change a model between requests. An unrecognized alias can still be downloaded before the post-download check refuses selection. No client-side tag filter authenticates the listener.

## Acceptance and release work still blocked

| Requires | Checks and evidence still needed |
| --- | --- |
| Coordinator's isolated environment | Run the changed suite with synthetic profiles and resource limits. Separate unavailable Qt, symlink privileges, loopback and optional live-model skips from failures. Repeat with real psutil, Python 3.12 and the declared packages on Ubuntu and Windows. Exercise the new file limits, malformed legacy histories, disk-full recovery, read-only directories, cancellation, parallel starts and interrupted deletion. Record exact revision, environment, totals and skips. |
| Windows x64 builder and clean PC | Package the precise reviewed tree. Inspect EXE file and product versions, icon, architecture and license. Run source and packaged smoke checks, then launch normally without Python. Test fresh install, existing/running/missing Ollama, path changes, invalid signatures, offline trust checks, non-admin and non-ASCII paths, retries and uninstall. Confirm what remains in the profile, Ollama installation, caches and models. |
| Windows interactive desktop | Check Windows 10/11 Acrylic and painted/solid fallbacks, resizing, scaling, multiple monitors, multilingual labels, long drafts, placeholder state, Enter, Shift+Enter and Chinese/Japanese IME commits. Check keyboard navigation, screen readers and high contrast. Test duplicate titles, foreground restrictions, exact Notepad editor identification, text insertion and manual save. Exercise registered apps, missing handlers, fallback prompts, redirected folders, clipboard denial, F8, Stop, closing and cancellation during approval. |
| Real vision and retrieval models | With synthetic editor contents and local llama3.2-vision, reject capture and click separately. Test changed frames, unsupported controls, low confidence, DPI and actual click placement. With nomic-embed-text, compare hybrid and lexical top results for 20 fixed paraphrases with expected matches. Measure cold/warm times, cache size and restart behavior. Test offline fallback, edit/delete, model replacement, pull cancellation and retention of the selected chat model. |
| Approved live services and long runs | Check tool-capable and incompatible models, real trusted stdio MCP servers, timeouts and child cleanup. Verify live DuckDuckGo/Bing parsing, redirects and TLS failures with synthetic queries. Run multi-hour idle, chat, pull, repeated cancel/retry and folder churn sessions. Track CPU, RSS, GPU/VRAM, threads, handles, child processes and temp/profile growth through shutdown. No live performance or retrieval-quality claim is established. |
| Signing owner and certificate | LocalAgent is unsigned. Decide signing policy and channel, obtain a code-signing identity, secure the key and timestamp service, sign the final EXE and verify on a clean machine. Compute release checksums after any signing. Version resources and checksums do not authenticate the publisher. |
| Maintainer authorization | Reconcile pre-existing unpushed files with the intended base. Review inclusion of untracked source, icon and docs. Exclude local dependencies, bytecode, raw reviews, private screenshots and profiles. Review the historical v0.2.1 publish job in `.github/workflows/desktop.yml`. Obtain permission before pushing or triggering hosted CI. Retire or replace the stale v0.4.0 draft only with authorization. Verify final artifact provenance, SHA256, notices and tag. Publishing requires separate approval. |

### Reproducible retrieval check

The [20 synthetic cases](recall-cases.csv) provide one intended match per query. Use an empty temporary profile. Load all 20 entries in row order as facts with the ID as the source. Keep IDs and questions out of the entry text. For a separate folder trial, use a fresh directory containing one UTF-8 text file per ID with only that entry as its contents. Keep the CSV outside the indexed folder.

1. For memory, record the first five results of `MemoryStore.retrieve` with hybrid recall disabled. For files, use the first five results of `KnowledgeIndex.search`. The default file baseline is literal search, while memory uses TF-IDF.
2. Repeat with hybrid recall enabled and the approved local embedding model installed. Record the mode for every query. Report fallback separately. Repeat after restart with the populated cache.
3. Report how often the expected ID ranked first and how often it appeared in the top five, out of 20 and by language. Include misses, regressions, model tag and digest, hardware, initial indexing time, warm query latency and cache bytes. A small synthetic sample can reveal regressions but cannot establish general superiority.

## Remaining product decisions and risks

| Status | Current limit and follow-up |
| --- | --- |
| User and storage design | Chats, excerpts, tool arguments and results, approved clipboard text, memories, file paths, vectors, settings, skills, plans, logs and MCP configuration can persist in plaintext. Decide on encryption, OS credential storage, recovery, migration and retention before changing the format. Protect backups. Secret detection and argument masking can miss values. |
| Storage design and crash tests | Per-file replacement cannot make chat, memory and vector deletion atomic. Rollback can fail. Duplicates from another source, malformed caches, other chats and backups may survive deletion. Disabling memory retains data. Clearing memory retains history and file vectors. There is no built-in repair, secure erase, archive or automatic history rotation. Near the cap a response can remain visible but unsaved. Verify recovery before relying on deletion. |
| Service and platform design | Ollama at `127.0.0.1:11434` has no peer authentication. A trusted host/account remains necessary. Stronger isolation needs a service identity or protected transport and compatible deployment. Download checks do not secure an existing listener. |
| Permission design | MCP remains full-trust stdio with protocol 2024-11-05, structural schema hints and best-effort process cleanup. No server sandbox, brokered credentials or general protocol negotiation. Browsers perform independent DNS and redirects. Shell associations and shortcut contents can change. F8 is polled during Windows desktop tasks and cannot undo dispatched actions. A logging failure can leave a completed action unrecorded. |
| User decision on scope | Long-chat summaries are excerpts of eligible user turns. A summary prompt preset is available. Automatic generative summaries need consent, source attribution, quality checks and deletion rules. Full autonomy, background jobs, arbitrary screen control, automatic plan execution and unrestricted shell access are outside this build. Plans are manually checked. Keep per-call consent, four rounds of four calls and ten desktop attempts per task. |
| Retrieval design | Heuristic fact extraction can be inaccurate. Cross-chat recall and file snippets can carry hostile instructions. Hybrid queries send uncached text to the local service before snippet insertion. File selection covers one folder and five UTF-8 types, with manual rebuild, 20,000 visits, 1,000 files, 256 KiB each and 16 MiB total. Search returns at most 30 results. The first 2,000 chunks can receive vectors. Same-size edits with preserved timestamps may leave vectors until the next hybrid search. Cache identity uses model name and dimension, so replacing weights under the same tag can require rebuilding. |
| Performance and compatibility | On-disk limits do not bound decoded JSON memory, full-history rendering, prompt size or model context. Saving, cache pruning and startup reads can stall the UI on slow disks. Blocking OS, DNS, signature and network calls can delay cancellation. NVIDIA readings cover the first reported device. AMD, Intel and Apple telemetry, broader accessibility and packaging for other platforms need separate hardware and scope decisions. |

See [Security policy](../SECURITY.md), [release notes](../RELEASE-NOTES.md) and the [desktop and embedding design goals](desktop-embedding-plan.md).
