# LocalAgent Desktop architecture

Single-process PySide6 desktop client. No server component of its own: the
only always-on peer is the user's local Ollama. Everything else (web, MCP,
desktop actions, update checks) is opt-in and approval-gated.

```mermaid
flowchart TB
    subgraph UI["Presentation (Qt main thread)"]
        MAIN["main.Window<br/>conversations, drafts, plans"]
        PANELS["panels.py<br/>memory / files / MCP / desktop / catalog"]
        RENDER["rendering.py<br/>Markdown, no HTML/links/images"]
        GLASS["design.py · ui.py · glass*.py<br/>tokens, i18n, Acrylic/painted backdrop"]
    end
    subgraph WORK["Workers (QThread / thread pool)"]
        WORKER["Worker<br/>retrieval + prompt assembly"]
        TOOLW["ToolWorker<br/>serial approval decisions"]
        SVC["services.py<br/>discovery, pulls, telemetry"]
    end
    subgraph CORE["Core logic (mostly Qt-free, unit-tested)"]
        COREPY["core.py<br/>model checks, NDJSON streaming"]
        TOOLS["tools.py<br/>calculator · web · MCP · desktop registry"]
        MEM["memory.py · knowledge.py · embeddings.py<br/>TF-IDF + optional local vectors"]
        STORE["storage.py<br/>atomic JSON, 32 MiB/file cap"]
    end
    subgraph EXT["External (untrusted until approved)"]
        OLLAMA["Ollama 127.0.0.1:11434<br/>unauthenticated loopback"]
        WEB["web.py → DuckDuckGo/Bing, public HTTPS fetch"]
        MCP["mcp.py → stdio servers<br/>run with user privileges"]
        DESK["desktop.py + win_desktop.py<br/>registered launches, Notepad input"]
        UPD["updater.py → GitHub Releases<br/>notify-only, no in-app install"]
        BOOT["bootstrap.py<br/>signed Ollama install/start"]
    end
    PROFILE[("~/.localagent-desktop/<br/>DPAPI-encrypted profile (Windows)")]
    MAIN --> WORKER --> COREPY --> OLLAMA
    MAIN --> RENDER
    MAIN --> PANELS
    WORKER --> MEM
    WORKER --> TOOLW --> TOOLS
    TOOLS --> WEB & MCP & DESK
    MEM --> OLLAMA
    MAIN --> SVC --> OLLAMA
    MAIN --> BOOT --> OLLAMA
    MAIN --> UPD
    COREPY --> STORE --> PROFILE
    MEM --> STORE
    GLASS -.-> MAIN
```

Trust boundaries, in one line each: model output is untrusted text; recalled
memory/file excerpts are framed as data, not instructions; every tool call
crosses an approval dialog; MCP servers and desktop targets run outside the
app's control once approved; the loopback Ollama API has no peer
authentication. [SECURITY.md](../SECURITY.md) is the authoritative version.

## From draft to reply

1. `main.Window` owns the active conversation, drafts, per-chat plan, optional tools and UI state. `Composer` distinguishes a committed Return from IME preedit. Shift+Enter inserts a newline. Explicit remember commands stay in the local memory store.
2. `Worker` prepares retrieval and the message list off the UI thread. Only trusted skill and plan instructions enter the system prefix. Recalled data and imported content are framed in user messages. Tool output retains the tool role.
3. `core.stream` validates the selected model against the loopback service before every chat POST. A bounded reader queue feeds strict NDJSON parsing. A worker buffer signals on the first pending token. A single-shot Qt timer drains the buffer after 40 ms. Completion drains the remainder even on interruption.
4. `rendering.Conversation` renders completed Markdown with HTML, links, images and resource loads disabled. It retains the unchanged document prefix and replaces the provisional stream. Changed earlier content or role labels trigger a full render. History, prompt construction and atomic saves still scale with conversation size.
5. `tools.dispatch` checks offered names and requests serial decisions through `ToolWorker`. Denial returns a result. Cancellation stops follow-up requests. Planning suppresses all model tools. The checklist records user decisions only.

## Components and ownership

| Area | Modules and responsibilities |
| --- | --- |
| Presentation | `design.py` holds tokens and timing. `ui.py` holds Qt styles; `i18n.py` holds the named-key trilingual strings. `glass.py` requests Windows materials. `glass_widgets.py` draws the cached software backdrop, metrics and controls. `panels.py` provides localized dialogs. `workers.py` holds every background QThread (chat, tools, update, bootstrap, index, MCP test, model compare), re-exported by `main`/`panels`. |
| Service | `services.py` owns Qt replies for discovery and downloads. `bootstrap.py` handles optional setup, signature checks and launch. Chat, vision and embeddings use `core.local_request` with redirects and inherited proxies disabled. |
| Persistence | `storage.py` validates profile paths and limits each JSON file to 32 MiB. It syncs a temporary file before replacement. Separate files have separate commits. `core.py` owns conversation format and migration. |
| Recall | `memory.py` caches small token sets until the next successful edit. `knowledge.py` stores a folder manifest and rereads files on search. `embeddings.py` loads the shared derived cache on first access, checks hashes and dimensions and falls back to lexical results. |
| Tools | `web.py` validates and pins network destinations. `mcp.py` binds an approved startup snapshot (including SHA-256 of the executable/script, recomputed before launch; no persisted pin in `mcp.json`) to direct stdio launch. `desktop.py` gates operations and logging. `win_desktop.py` supplies Windows APIs. `privacy.py` performs heuristic filtering. `tools.py` is the unified registry (calculator, web, MCP, desktop) behind the approval flow. `skills.py` holds prompt presets and plan parsing. |
| Lifecycle | `bootstrap.py` first-run Ollama setup with signature checks. `updater.py` checks GitHub Releases and only notifies (release notes + official page link); it never downloads or installs an update while builds are unsigned. `version.py` is the single version source (`1.0.0` in this tree while v1.0.0 is in development and unpublished — latest public release is v0.5.1). `build.py` produces the PyInstaller EXE and Windows version resource. |

## Profile storage inventory

All under `~/.localagent-desktop/`, JSON via `storage.JsonFile` — DPAPI-encrypted at rest on Windows (purpose-bound v2 envelopes; legacy plaintext/v1 migrated at startup on first load of each file), plaintext JSON with owner-only permissions elsewhere. Purpose binding only stops an envelope being transplanted under a different file name — it does not stop same-name rollback/replay, downgrade to a legacy form, or a same-user process decrypting and re-encrypting modified data, and there is no monotonic counter
(atomic replace, 32 MiB cap each; separate files commit separately, so
multi-file operations such as chat+memory deletion are not atomic):

| File | Contents |
| --- | --- |
| `chat.json` | Conversations, drafts, per-chat plans, tool history |
| `memory.json` | Long-term memory entries |
| `knowledge.json` | Selected-folder index manifest |
| `embeddings.json` | Derived vector cache (bounded; rebuildable) |
| `mcp.json` | MCP server configuration — arguments/env encrypted at rest on Windows, cleartext to the server at launch |
| `skills.json` | User-defined prompt skills |
| `settings.json` | UI settings such as glass opacity and language |
| `setup.json` / `update.json` | First-run setup state / update-check state |

## Threading

The Qt main thread owns widgets and rendering. Chat streaming, retrieval,
tool execution, service discovery/downloads and telemetry run on workers and
report back through signals; stream tokens are coalesced on a 40 ms timer so
a fast model cannot flood the UI. Approval dialogs block the requesting
worker, not the UI. Cancellation is cooperative: network and OS calls can
delay it, and already-dispatched desktop actions cannot be undone.

## Shutdown and failure

Closing requests cancellation, releases approval waits and defers window destruction while workers finish. Stop and F8 cannot undo completed actions. Response and server timeouts limit some waits. Filesystem and OS calls can still block. A malformed profile file is preserved for repair. An unavailable history file disables history saves.

Read the [security policy](../SECURITY.md) before enabling external tools and the [release checklist](remaining-and-risks.md) before distributing a build.
