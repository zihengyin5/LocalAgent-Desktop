# Changelog

## 1.0.1 · 2027-01-02

- In-app update download and install: **Check for updates** now offers
  **Download and install** -- downloads the exact
  `LocalAgent-Windows-x64.zip` release asset with progress, verifies
  the GitHub-published SHA-256 digest, safely extracts beside the
  install, and after restart confirmation swaps the whole app folder
  (old version kept as a timestamped backup, rollback on failure)
  and relaunches. No more manual download/unzip/replace. Unsigned
  builds: the digest proves integrity, not publisher identity, so
  installing always needs explicit confirmation.

## 1.0.0 · 2027-01-02

First stable release. See [RELEASE-v1.0.0.md](RELEASE-v1.0.0.md) for
install steps and known limits. Changes since v0.5.1:

- Independent-acceptance remediation (85/100 review): the 3600s
  hard cap now wakes paused/approval waits and desktop side
  effects check the deadline immediately before executing (timeout,
  never a silent hang or late execution); structured planning is
  reachable end to end (plan approval gate, plan injected for
  execution, VERIFYING checks real tool results before COMPLETED);
  in-app update download/install is disabled until signed builds
  with Authenticode publisher verification exist (remind + official
  Release page only); MCP launches are SHA-256 anchored with
  package-runner pinning warnings and a dedicated working
  directory; DPAPI purpose limits (no same-file rollback
  protection) are documented honestly; requirements are
  hash-locked for Windows x64 + Linux x86_64; coverage gate raised
  to 90% (753 tests, 90.02% locally).
- Final polish, third batch (final-audit fixes): the first-run
  confirmation names the actual hardware-sized model and download
  size that will be pulled; approval-dialog timer expiry is recorded
  as a timeout, never a refusal; ResumeThread must report exactly
  the suspended count; MCP job handles are closed on every failure
  path and reaping falls back to kill; migration failures from every
  profile JsonFile (mcp/knowledge/tasks/update included) reach the
  status summary; task history rejects COMPLETED records carrying
  failed/denied/timeout/blocked counts or events; closing the window
  settles an open task (including a deferred tool round) into
  history; an interrupted quarantine move is completed on retry;
  manual model downloads get the same disk-space precheck and a
  failed hardware probe falls back to a smaller model; tool results
  carry a structured status from their source instead of a
  text-prefix guess.
- Final polish, second batch: task-history counts can no longer be
  invalidated by pre-admission rejections (blocked/timeout counted
  separately, old records still readable, append failures visible);
  updater asset/page URLs are bound to the exact release tag; task
  finish is fully locked, VERIFYING can interrupt, and worker errors
  record FAILED not CANCELLED; approval waits freeze while paused
  and time out distinctly from a refusal; DPAPI v1 envelopes migrate
  to v2 at startup; privacy inventory covers setup.json/app.lock and
  states the non-Windows plaintext-JSON form; web/knowledge/MCP
  truncation and dropped tools are flagged instead of silent; MCP
  servers start CREATE_SUSPENDED until job limits are assigned;
  corrupt chat/setup files are quarantined to a kept backup with a
  fresh start; first-run model is sized by hardware with a disk-space
  precheck before pulling.

- Final polish: approval dialogs auto-reject at the task deadline and a
  stale dialog answer can no longer approve or wake a later tool call;
  coverage ratchet raised to 85 (87.3% measured, 578 tests) with
  guard-logic, panel-action, onboarding-state, model-client, pinned-web
  and bootstrap edge tests, plus soak regressions for the task-history
  cap and stream reader-slot recovery after cancellation.

- Architecture/accessibility remediation: background workers extracted
  to `workers.py`; UI strings moved to named keys in `i18n.py` (no more
  pipe-joined positional tables); main-window controls carry accessible
  names in all three languages and theme text pairs are locked to WCAG
  AA contrast by tests; coverage ratchet raised to 80; `benchmark.py`
  gained saved-baseline regression comparison (`--json-out`/`--baseline`).
- Windows MCP job limits: HANDLE ctypes prototypes declared (64-bit
  handle truncation could make the fail-closed job-limit path refuse
  every MCP server on machines with large handle values).

- Chat library: pin/favorite/archive, full-text search with debounce,
  conversation branches (edit/regenerate with switchable versions),
  export to Markdown/TXT/JSON with preview, backup and restore.
- Agent task engine: state machine, event timeline, pause/resume,
  fingerprint de-duplication, total deadline and call budget, safe
  retry only for idempotent tools; redacted task history panel.
- Permissions & privacy center: storage inventory (sizes/counts/
  switches only), clear controls. Profile files are DPAPI-encrypted
  at rest on Windows (plaintext JSON elsewhere).
- Memory: pin, expiry, source/time display, purge of expired entries.
- Automatic agent planning with a unified tool registry (unknown
  tools rejected before approval) and a unified model-client layer.
  The OpenAI-compatible client is a reserved, **not enabled** stub;
  cloud models stay rejected and nothing is sent off-device by it.
- Write protection for the app's own export/index writes (preview,
  backup, atomic replace). There is still **no terminal command tool
  and no model file-write tool**; desktop actions stay restricted.
- Knowledge base: multiple libraries, incremental indexing, citation
  locations, hybrid 70% vector / 30% keyword ranking. Formats: text/
  Markdown/code/JSON, CSV, Word .docx, Excel .xlsx, and a **PDF
  text-layer subset only** (no OCR; encrypted/scanned PDFs are
  reported and skipped, page numbers approximate).
- Model center: catalog favorites and favorites-only filter, real
  generation metrics (first token, speed, tokens; unmeasured values
  are omitted, not invented), two-model side-by-side comparison of
  installed local models, and opt-in routing *suggestions* that ask
  before switching and never switch silently or to cloud models.
- Low-performance / reduced-motion switch in Settings (solid
  background instead of glass blur, no animation/shadows, slower
  stream repaint), persisted and applied immediately; the OS
  reduced-motion signal and `LOCALAGENT_GLASS`/`LOCALAGENT_MOTION`
  keep working. First-run guidance distinguishes checking / offline /
  no-model / ready from verified signals only.
- Final security audit fixes (independent Codex review, 3 P0 + 17 P1,
  all fixed with regression tests): startup-blocking `Hit` slots bug,
  regenerate-failure data loss, branch-depth silent drop, all-pinned
  memory false-success, export preview identity binding and POSIX
  permission preservation, update install-time SHA-256 re-verification
  (including inside the install script), Office ZIP algorithm
  whitelist, UTF-16 XML DTD bypass, incremental document-parse
  budgets, linear PDF scanner, task deadline covering approval waits
  and retries, structured tool-result status for plan progress,
  planning-call untrusted-data framing, DPAPI envelope read/write cap
  alignment, malformed task-history/envelope handling, compare-worker
  lifecycle, routing-suggestion wiring for send/edit/regenerate,
  summary invalidation on memory delete/expiry, and multi-library
  citation de-duplication.
- Remediation pass: worker/panel failures now surface as errors instead of
  empty/OK results, attachment truncation and skipped search files are
  reported, first-run setup cancellation is no longer recorded as a refusal,
  the MCP Job Object limits fail closed on Windows, and the task engine
  freezes deadlines while paused and ignores results after a terminal state.
- CI coverage gained a `fail_under = 78` ratchet gate in `.coveragerc`; the
  CI baseline for recent batches still has to be confirmed from a completed
  run before the gate value is treated as verified.
- Documentation consistency pass across the three READMEs, changelog,
  roadmap, security policy, release-notes draft and `docs/`: one version
  status (v1.0 in development, unpublished, `version.py` 0.6.0, latest
  public release v0.5.1) and one storage description (DPAPI-encrypted at
  rest on Windows, plaintext JSON elsewhere). Two referenced screenshots
  (`docs-screenshot.png`, `screenshot-main.png`) are not in the repository
  yet, so those README images are broken until the PNGs are uploaded;
  `screenshot-light.png` is present. All three are offscreen captures with
  synthetic data, labelled as such.
- The Windows build remains **unsigned**; see
  [docs/signing.md](docs/signing.md) for the evaluation and the SignPath
  application pack. No signing application has been submitted.

## 0.6.0 · superseded by v1.0 development (unreleased)

Not published; superseded by the v1.0 development above.
At that stage `version.py` read `0.6.0`; the latest public release is still v0.5.1. Entries below cover the documentation/CI/performance work
landed in this tree; feature entries from parallel work belong here too and
must be added before release rather than reconstructed afterwards.

### Documentation

- All three READMEs now state the same version status (0.6.0 development
  complete, awaiting release, unpublished; latest public release v0.5.1), a two-route install tutorial (portable EXE with checksum and
  SmartScreen guidance, or from source on Windows/Linux), a troubleshooting
  table, and an objective comparison with LM Studio, Open WebUI and the
  Ollama CLI checked against their own documentation on 2027-01-01.
- Screenshot references verified: `docs-screenshot.png` (English dark theme,
  from `shot2.py`), `screenshot-light.png` (same synthetic conversation in
  the light theme, from `shot3.py`) and `screenshot-main.png` (Chinese empty
  state, from `shot.py`) are offscreen captures with synthetic data, now
  labelled as such; the Chinese README previously pointed at the English
  image. The READMEs also document the Settings theme picker and
  `LOCALAGENT_THEME` instead of calling the app dark-only.
- Added [docs/signing.md](docs/signing.md): an evaluation of Windows code
  signing routes. The build remains unsigned; nothing there claims otherwise.
- Architecture doc gained a component diagram, storage-file inventory and
  threading/trust-boundary summary.
- Version-consistency audit: RELEASE-NOTES.md now drafts v0.6.0 (it still
  described v0.5.0 as unpublished), the missing 0.5.1 sections were added
  here and to the roadmap, the Chinese/Japanese READMEs gained the
  Appearance/Updates paragraphs only the English README had, and all three
  READMEs gained CI/release/license badges. Suggested GitHub topics are
  recorded in [docs/remaining-and-risks.md](docs/remaining-and-risks.md);
  topics are repository settings, so they still need a maintainer to apply.

### CI and supply chain

- CI now also runs `pip-audit` against the pinned `requirements.txt` and a
  coverage job (report-only for the first baseline; see CONTRIBUTING for the
  ratchet policy). Dependabot watches pip and GitHub Actions weekly.
- Issue and pull-request templates added under `.github/`.
- Generic release mechanism in the workflow: only a maintainer-pushed
  `vMAJOR.MINOR.PATCH` tag can create a (draft) release, after the full
  test/audit/coverage gate plus tag↔`version.py`, `RELEASE-<tag>.md`,
  PE32+ x86-64 and SHA-256 verification; branch pushes, PRs and manual
  dispatch never publish. This replaces the one-off v0.5.1
  commit-message-triggered job still present upstream.
- Note: workflow files are edited locally only in this tree. The GitHub App
  used for pushing lacks workflow permission, so `.github/workflows/` changes
  need a push route with that permission before they take effect upstream.

### Performance tooling

- `benchmark.py` gained `--repeats`, `--json` output and min/median/p95/max
  reporting plus environment metadata, so runs are comparable across machines.
  It remains synthetic and offscreen; it does not measure model inference.

### Fixes

- Sidebar footer update button now uses a short label (`Updates · v0.6.0` /
  `更新 · v0.6.0`) with the full "Check for updates" wording in its tooltip
  and accessible name, and a wider share of the footer row, so the version
  is no longer clipped in any of the three UI languages.
- `shot.py` pins the UI language (Chinese empty state) instead of following
  the host locale, matching the screenshot provenance stated in the READMEs.
  Both documentation screenshots were regenerated offscreen at 1280×800
  with synthetic data and visually checked.

### Local verification (2027-01-01)

Python 3.12.3 on Linux (x86_64), PySide6 6.12.1, Qt offscreen.
`python -m unittest discover` ran 319 tests: 318 passed, 1 skipped
(live Ollama). `python benchmark.py --repeats 3 --json` (app_version
0.6.0, synthetic, 1120×760) medians: append after 400 messages 3.015 ms;
500-token burst and redraw 4.332 ms; warm lexical recall over 500
memories 5.900 ms; warm synthetic 500×768 vectors 11.880 ms; construct
and load populated cache 223.581 ms. These exclude model inference,
network latency and Windows composition and are not Windows or
real-device evidence. Windows acceptance remains open.

## 0.5.1 · released

Latest public release. Summarised from [RELEASE-v0.5.1.md](RELEASE-v0.5.1.md):

- Liquid-glass settings panel for a clearer, more translucent look.
- Smoother scrolling when browsing and switching settings.
- Model catalog updated to 39 models.
- Fixed the minimum window height so the UI stays usable at 800×600.

## 0.5.0 · released

Released as the Windows x64 portable build (`LocalAgent.exe` +
`SHA256SUMS.txt`, unsigned). The notes below were written during its
development and are kept as the record of that work.

### Desktop and chat

- Centralized the dark palette, spacing, typography, radii, shadows and timing in `design.py`. Retained Windows DWM materials and added a cached painted backdrop. Explicit painted and solid modes omit motion and composer shadows.
- Added compact switches, keyboard focus indicators, localized empty states, tool names, approval round indicators and per-chat checklist progress. Ctrl+B toggles the sidebar. Copy reply preserves the latest assistant Markdown. A text selection takes precedence.
- Coalesced stream notifications and limited transcript updates to the new tail when earlier messages and labels match. Deferred syntax highlighter and vector cache loading. Reused bounded document token sets and query norms.
- Added local memory, optional embedding recall, folder search, prompt skills, manual plans, approved web and MCP tools and the Windows desktop preview. Limits and upgrade guidance from that period are carried into the current [release draft](RELEASE-NOTES.md).

### Security and build

- Applied strict JSON decoding across storage, Ollama, Qt downloads, vision, tool arguments and MCP. Rejected ambiguous response IDs, unsafe attachment paths and hard-linked attachments. Preserved file provenance through undo.
- Restricted search redirects to provider domains and extended credential filtering. Rechecked desktop mode during approval. Preserved dry run, stop controls, no-shell MCP startup, per-action review, local model checks and Ollama signature checks.
- Removed obsolete v0.1.0 and v0.2.1 publishing jobs and the global unittest error hook. Pinned runtime packages, the Windows builder and CI action revisions. Switched to the smaller Qt Essentials distribution.

### Local verification

Python 3.12 on Linux with PySide6 Essentials 6.12.1, temporary libEGL and Qt offscreen. Unit discovery ran 232 tests with 231 passes and one optional live Ollama skip. An additional 24 UI, glass and composer checks passed at 150% scale. The source smoke test and `pip check` passed. Native Windows acceptance and packaging remain open.

| Synthetic operation | Before, median ms | After, median ms |
| --- | ---: | ---: |
| Append one reply after 400 messages | 65.999 | 1.393 |
| Warm lexical recall over 500 memories | 45.377 | 0.626 |
| Warm scoring of 500 vectors with 768 dimensions | 32.548 | 11.704 |
| Construct and load a populated vector cache | 325.947 | 225.228 |

Run `python benchmark.py` with the Qt runtime available. These local observations use a 1120 × 760 window, one warm-up, nine timed iterations per row and five for cache loading. The cache benchmark forces first access to include deferred parsing. A separate 500-piece burst and redraw took 254.231 ms when feeding the old UI slot directly and 3.055 ms through the new buffered worker with mocked input. Those burst paths have different call overhead. The measurements exclude real model inference, network latency and Windows composition. They provide no guarantee for other machines.

See [remaining work and risks](docs/remaining-and-risks.md).
