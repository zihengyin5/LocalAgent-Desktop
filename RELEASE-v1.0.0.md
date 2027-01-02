# LocalAgent Desktop v1.0.0

First stable release of LocalAgent Desktop, a local-first personal AI
workbench for Windows built on Ollama. Your chats, memory and files stay
on your PC; models run locally.

## Download and install

1. Download `LocalAgent-Windows-x64.zip` below and verify it against
   `SHA256SUMS.txt`.
2. Unzip the whole folder (keep `LocalAgent.exe` together with the
   `_internal` folder) and run `LocalAgent.exe`.
3. Install [Ollama](https://ollama.com) if you do not have it yet; the
   first-run guide checks your hardware, suggests a model that fits, and
   pulls it with your confirmation.

The build is **unsigned**, so Windows SmartScreen may warn on first
launch: choose "More info" -> "Run anyway" only if the SHA-256 matches.
In-app updates are remind-only in this release: the app tells you a new
version exists and links to the official Release page; it does not
download or install updates itself.

## What's new since v0.5.1

- **Agent task engine** - state machine with event timeline, task
  history, pause/resume, call budget, total deadline (including a
  3600s hard cap that wakes paused/approval waits), duplicate-call
  de-duplication, and safe retry only for idempotent tools. Tool
  results are verified before a task is marked COMPLETED; denied,
  failed or timed-out tools are recorded honestly.
- **Structured planning** - plan approval gate, plan-guided tool
  execution with per-tool approval, and verification against real
  tool results. A plan that fails to parse is retried once, then the
  turn continues as plain chat with tools disabled.
- **Chat library** - pin/favorite/archive, full-text search,
  conversation branches (edit/regenerate with switchable versions),
  export to Markdown/TXT/JSON with preview, backup and restore.
- **Memory 2.0** - pin, expiry, source/time display, purge of expired
  entries.
- **Knowledge base** - multiple libraries, incremental indexing,
  citation locations, hybrid vector/keyword ranking. Formats:
  text/Markdown/code/JSON, CSV, Word .docx, Excel .xlsx, and a PDF
  text-layer subset (no OCR; encrypted/scanned PDFs are reported and
  skipped).
- **Model center** - 39-model catalog with hardware fit checks,
  favorites, real generation metrics, two-model side-by-side
  comparison, and opt-in routing suggestions that never switch
  silently.
- **Permissions & privacy center** - storage inventory and clear
  controls. Profile files are DPAPI-encrypted at rest on Windows
  (plaintext JSON on other platforms). Legacy plaintext/v1 chat data
  migrates to DPAPI v2 on first load.
- **MCP hardening** - per-tool approval, SHA-256 anchored launches,
  package-runner pinning warnings, dedicated working directory, and
  Windows Job Object limits that fail closed.
- **UI** - liquid-glass panels with opacity setting, instant theme
  switching, smooth scrolling, low-performance/reduced-motion mode,
  accessible names and WCAG AA contrast in English, Simplified
  Chinese and Japanese.

## Known limits

- No terminal command tool and no model file-write tool; desktop
  actions stay restricted and approval-gated, with F8 emergency stop
  when desktop tools are enabled.
- The OpenAI-compatible client is a reserved, not-enabled stub; cloud
  models are not used and nothing is sent off-device by it. Web
  search/fetch and MCP are opt-in and approval-gated.
- MCP servers run with your user privileges (Job Object limits, not
  an AppContainer sandbox). Only add servers you trust.
- DPAPI encryption is bound to this Windows user/machine; it does not
  protect against same-file rollback by someone with your account.
- Unsigned build: SmartScreen warning on first launch (see above).

## Verification

CI on the release commit runs the full unit suite on Windows and
Ubuntu, dependency audit (pip-audit), and a coverage gate
(fail_under = 90%). The Windows ZIP is an onedir bundle; Qt/PySide6
LGPL texts and all third-party notices ship inside it under
`licenses/` and `THIRD_PARTY_NOTICES.md`.
