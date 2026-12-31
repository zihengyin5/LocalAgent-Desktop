# LocalAgent Desktop architecture

## From draft to reply

1. `main.Window` owns the active conversation, drafts, per-chat plan, optional tools and UI state. `Composer` distinguishes a committed Return from IME preedit. Shift+Enter inserts a newline. Explicit remember commands stay in the local memory store.
2. `Worker` prepares retrieval and the message list off the UI thread. Only trusted skill and plan instructions enter the system prefix. Recalled data and imported content are framed in user messages. Tool output retains the tool role.
3. `core.stream` validates the selected model against the loopback service before every chat POST. A bounded reader queue feeds strict NDJSON parsing. A worker buffer signals on the first pending token. A single-shot Qt timer drains the buffer after 40 ms. Completion drains the remainder even on interruption.
4. `rendering.Conversation` renders completed Markdown with HTML, links, images and resource loads disabled. It retains the unchanged document prefix and replaces the provisional stream. Changed earlier content or role labels trigger a full render. History, prompt construction and atomic saves still scale with conversation size.
5. `tools.dispatch` checks offered names and requests serial decisions through `ToolWorker`. Denial returns a result. Cancellation stops follow-up requests. Planning suppresses all model tools. The checklist records user decisions only.

## Components and ownership

| Area | Modules and responsibilities |
| --- | --- |
| Presentation | `design.py` holds tokens and timing. `ui.py` holds Qt styles and translations. `glass.py` requests Windows materials. `glass_widgets.py` draws the cached software backdrop, metrics and controls. `panels.py` provides localized dialogs and background search and MCP tests. |
| Service | `services.py` owns Qt replies for discovery and downloads. `bootstrap.py` handles optional setup, signature checks and launch. Chat, vision and embeddings use `core.local_request` with redirects and inherited proxies disabled. |
| Persistence | `storage.py` validates profile paths and limits each JSON file to 32 MiB. It syncs a temporary file before replacement. Separate files have separate commits. `core.py` owns conversation format and migration. |
| Recall | `memory.py` caches small token sets until the next successful edit. `knowledge.py` stores a folder manifest and rereads files on search. `embeddings.py` loads the shared derived cache on first access, checks hashes and dimensions and falls back to lexical results. |
| Tools | `web.py` validates and pins network destinations. `mcp.py` binds an approved startup snapshot to direct stdio launch. `desktop.py` gates operations and logging. `win_desktop.py` supplies Windows APIs. `privacy.py` performs heuristic filtering. |

## Shutdown and failure

Closing requests cancellation, releases approval waits and defers window destruction while workers finish. Stop and F8 cannot undo completed actions. Response and server timeouts limit some waits. Filesystem and OS calls can still block. A malformed profile file is preserved for repair. An unavailable history file disables history saves.

Read the [security policy](../SECURITY.md) before enabling external tools and the [release checklist](remaining-and-risks.md) before distributing a build.
