# LocalAgent Desktop

[English](README.md) · [简体中文](README.zh-CN.md) · [日本語](README.ja.md)

[![CI](https://github.com/zihengyin5/LocalAgent-Desktop/actions/workflows/desktop.yml/badge.svg)](https://github.com/zihengyin5/LocalAgent-Desktop/actions/workflows/desktop.yml) [![Latest release](https://img.shields.io/github/v/release/zihengyin5/LocalAgent-Desktop)](https://github.com/zihengyin5/LocalAgent-Desktop/releases/latest) [![License: MIT](https://img.shields.io/github/license/zihengyin5/LocalAgent-Desktop)](LICENSE)

A multilingual PySide6 desktop client with dark and light glass themes for [Ollama](https://ollama.com/download). Chat with a local model, switch conversations and review each tool request.

**v1.0 is in development in this source tree and is not released.** `version.py` deliberately remains `0.6.0` until final acceptance, so a build from this tree reports 0.6.0 — not 1.0.0 or 1.0.0-rc. The [latest public release](https://github.com/zihengyin5/LocalAgent-Desktop/releases/latest) is still v0.5.1 and may have different features and security checks. See the [changelog](CHANGELOG.md), [release notes](RELEASE-NOTES.md) and [remaining work](docs/remaining-and-risks.md).

## Highlights

- **Glass theme** — On Windows the app tries native Acrylic, then a compatibility effect. LocalAgent paints the backdrop when native effects are unavailable. Set `LOCALAGENT_GLASS=painted` to force the painted backdrop or `LOCALAGENT_GLASS=off` for a solid background. The default is `auto`. Pick Follow system, Dark or Light under **Settings → Theme**; it applies immediately. `LOCALAGENT_THEME=dark|light|auto` overrides the saved choice at launch.
- **Hardware-aware model picks** — CPU and RAM readings, optional NVIDIA metrics and a rough model size estimate. Performance and fit depend on the workload.
- **Approval-first tools** — tools are off by default. Each call needs your approval.
- **Local model checks** — the client rejects known cloud models. Downloads, approved web tools and external programs can use the network.
- **Trilingual UI** — English, 简体中文, 日本語.
- **Portable Windows build** — PyInstaller onedir ZIP (unsigned; Qt libraries stay replaceable files for LGPL). Ollama and model weights are separate.

## Setup and chat

- **Integrated first-run setup (Windows)** — on first launch the app checks for Ollama. With confirmation it can install or start the engine and pull `qwen2.5:7b` if needed. It checks the Ollama Inc. signature on installers and executables it launches. Cancellation can take time and leave files or a running service. Use **Install Ollama** to retry. On other platforms install Ollama manually first.
- CPU and RAM update about every two seconds. GPU load and used/total VRAM require the first NVIDIA device reported by nvidia-smi. A dash means unavailable. Click the suggestion to apply it. The estimate reserves system and context memory and uses the larger of the RAM and GPU budgets. Large contexts may still run out of memory.
- Percentages refer to the current layer. Cancel closes the request. Retry asks for the same model again. Ollama controls caching and may keep partial files.
- Completed replies support Markdown and fenced Python, JavaScript, JSON and Bash. Streaming and very long replies stay plain. Images and links are inactive.

Use Ctrl+B for the sidebar and Ctrl+L to focus the draft. Copy reply copies the latest assistant Markdown, including fenced code. Select text to copy just that selection. The Tools switch gates model requests. Web and MCP each need their own switch too. Plan checkboxes track your own review. Explicit `painted` and `off` modes skip animated transitions and composer shadows.

![Offscreen capture with synthetic messages and telemetry — not a photograph of a real PC session](docs-screenshot.png)

![The same synthetic conversation in the light theme, also generated offscreen](screenshot-light.png)

*Screenshot provenance: generated offscreen by `shot2.py` (English dark theme, synthetic conversation and hardware numbers) and `shot3.py` (same data, light theme). `screenshot-main.png` is the matching Chinese empty-state capture from `shot.py`, shown in the [Chinese README](README.zh-CN.md). None of the images contains personal data.*

[Architecture](docs/architecture.md) · [Signing evaluation](docs/signing.md) · [Changelog](CHANGELOG.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [Roadmap](ROADMAP.md)

## Install

Two routes: the portable Windows ZIP (no Python needed) or running from source (Windows, Linux; macOS is untested). Either way you also need [Ollama](https://ollama.com/download) and at least one downloaded local model — the app is a client, it does not bundle an inference engine or model weights.

### Option A — Windows x64 portable ZIP

1. Choose a [release](https://github.com/zihengyin5/LocalAgent-Desktop/releases) that provides **LocalAgent-Windows-x64.zip** and **SHA256SUMS.txt** together. Read its version-specific instructions; do not assume this README describes that build.
2. In the download folder run `Get-FileHash .\LocalAgent-Windows-x64.zip -Algorithm SHA256` in PowerShell and compare with `SHA256SUMS.txt` **before** unzipping. Then unzip and run `LocalAgent\LocalAgent.exe`; do not move the EXE out of its folder (it needs `_internal/`). A mismatch means stop and re-download.
3. The EXE inside is currently **unsigned**, so Windows SmartScreen will warn about an unknown publisher. That warning is expected for now — see the [signing evaluation](docs/signing.md) — but only proceed if the checksum matched and you downloaded from the official release page.
4. First launch checks for Ollama and, only with your confirmation, can install/start it and pull `qwen2.5:7b` (several GB; needs network and disk space). It verifies the Ollama Inc. signature on installers and executables it launches. Declining is fine if you install Ollama yourself.
5. Pick an installed local chat model and try "What is 12 × 7?". To check the server directly, open `http://127.0.0.1:11434/api/tags`; an empty models list means you still need to download a model (sidebar **Pull model**, or `ollama pull qwen2.5:7b`).
6. To uninstall, close the app and delete the unzipped `LocalAgent` folder. History (`~/.localagent-desktop/`), Ollama and its models remain on disk; delete them separately if wanted.

### Option B — from source

Prerequisites: Python 3.12 with pip, Ollama installed and running (`ollama serve` if it is not already a service), and one local model (`ollama pull qwen2.5:7b`, or `qwen2.5:0.5b` for a small first test). On Ubuntu, install Qt runtime libraries first: `sudo apt install libegl1 libgl1 libxkbcommon0 libdbus-1-3 libxcb-cursor0`.

```powershell
# Windows PowerShell, in the folder containing main.py
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m pip check
python main.py
```

```sh
# Linux / macOS shell, in the folder containing main.py
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m pip check
python main.py
```

Then choose your language in the sidebar, accept the suggested model or type a tag, click **Pull model** and confirm the download if needed, **Refresh**, select the model, and press Enter to send (Shift+Enter for a new line). Open **Model catalog** to browse downloadable models with approximate sizes and a fit check against this machine's memory. Downloads require internet and disk space; if memory runs low, use a smaller model or a shorter context.

### Troubleshooting

| Symptom | Check |
| --- | --- |
| "Ollama not connected" | Is Ollama running? Open `http://127.0.0.1:11434/api/tags`. If it fails, start Ollama or run `ollama serve`, then **Refresh**. |
| Model list is empty | No model downloaded yet: `ollama pull qwen2.5:7b` or use **Pull model** in the sidebar. |
| Tools never fire / tool errors | The selected model may not support tool calling (vision-only models such as `qwen2.5vl:7b` do not). Switch to a tools-capable model such as `qwen2.5:7b`, or turn **Tools** off and start a new chat. |
| Reply stops / out of memory | Model + context exceed RAM/VRAM. Pick a smaller model; the sidebar estimate is a rough guide, not a guarantee. |
| Glass looks wrong or slow | Set `LOCALAGENT_GLASS=painted` for the software backdrop or `LOCALAGENT_GLASS=off` for a solid background, then restart. |
| History damaged or oversized | Back up `~/.localagent-desktop/` first; each JSON file is capped at 32 MiB. Repair offline, then restart — the app preserves the last good file on a failed save. |

**Appearance:** The main window and panels (including the model catalog) use liquid glass — native Windows acrylic where available, painted glass elsewhere. Sidebar **Settings** adjusts glass opacity (30–95%) with live preview, theme, a low-performance / reduced-motion switch (solid background, no animation or shadows, applied immediately) and opt-in model-routing suggestions; choices persist in `settings.json`.

**Updates:** LocalAgent checks GitHub Releases shortly after launch (at most twice a day; a version can be skipped) and from the sidebar **Check for updates** button. This is notify-only: when a newer release exists it shows the release notes and offers to open the official release page, but the app itself never downloads or installs an update — builds are unsigned, so a checksum served by the same channel cannot authenticate the publisher. Download manually from the official GitHub release page only, and verify the SHA-256 in `SHA256SUMS.txt` against `Get-FileHash .\LocalAgent-Windows-x64.zip -Algorithm SHA256` before replacing your copy.

## How it compares

Checked 2027-01-01 against each project's own documentation; features change quickly, so verify before deciding. This table is about fit, not a ranking — the alternatives are more mature in several areas.

| | LocalAgent Desktop | LM Studio | Open WebUI | Ollama CLI |
| --- | --- | --- | --- | --- |
| Form | Single-user desktop app (PySide6) | Single-user desktop app | Self-hosted web platform | Command-line / daemon |
| Inference engine | None — client for local Ollama only | Built in (llama.cpp, MLX on Apple silicon) | None — connects to Ollama / OpenAI-compatible / cloud APIs | Itself |
| Source / licence | Open source, MIT | Proprietary GUI (free for personal and work use) | Open source under its own licence (branding terms) | Open source, MIT |
| Multi-user / accounts | No | No | Yes, with roles and groups | No |
| Model management | Pull/delete via Ollama, hardware-fit estimate, curated catalog | Built-in Hugging Face browser, quantisation filters | Through the connected backend | `ollama pull/list/rm` |
| Tools / MCP | Built-in tools + stdio MCP, **every call needs approval**, off by default | MCP host (local and remote), confirmation dialog configurable | MCP (Streamable HTTP; stdio via proxy), Python tools/functions, admin-managed | Tool-calling API only; needs a separate client |
| Memory / documents | Local memory + multi-library keyword/hybrid search with citations, bounded; DPAPI-encrypted at rest on Windows | Chat with documents (local RAG) | Knowledge bases, hybrid search, many vector stores | None |
| Desktop actions | Opt-in, dry-run first, per-action approval, restricted targets (Windows) | Not a desktop-automation tool | Not a desktop-automation tool | No |
| API server for other apps | No | Yes (OpenAI/Anthropic-compatible) | Yes (its own API) | Yes (its own + OpenAI-compatible) |
| Packaged builds | Windows x64 portable ZIP, **unsigned**; other platforms from source | Windows/macOS/Linux installers | Docker / pip | Windows/macOS/Linux |
| Languages | English / 简体中文 / 日本語 UI | English-first | Many UI languages | English |

Choose LM Studio if you want an all-in-one model browser and engine, Open WebUI if several people need browser access and shared knowledge bases, and the Ollama CLI if you only need the engine. LocalAgent fits if you already use Ollama and want a small, auditable, approval-first desktop client with local memory — accepting its limits: single user, Ollama-only, no API server, unsigned Windows build, and desktop actions still in preview.

## Control and privacy

The client calls `127.0.0.1:11434`. If offline, start Ollama or run `ollama serve` and refresh. The loopback API is unauthenticated. Before every chat request the client checks the model against Ollama’s reported local list. A local impostor can lie. Back up the `~/.localagent-desktop/` folder privately before upgrading (DPAPI-encrypted at rest on Windows; plaintext JSON on other platforms). Legacy plaintext/v1 profile files are migrated (re-encrypted as purpose-bound v2 envelopes) at startup, when each file is first loaded. That purpose binding only stops an envelope being transplanted under a different file name: it does not prevent rollback or replay of an older envelope under the same name, downgrade to a legacy form, or a same-user process decrypting and re-encrypting modified data, and there is no monotonic counter to detect any of that. Each JSON file, including `chat.json`, is limited to 32 MiB. A failed save preserves the last saved file. Repair damaged or oversized history offline and restart. Delete chat also removes memories linked to that conversation. Separate writes can fail partway and backups remain.

Read file adds up to 64 KiB of UTF-8 text to the draft. Review before sending. Calculator requests are off by default and require a tool-capable model. Each expression needs approval. Rejection returns a denial to the model. Only enable trusted MCP servers. They can run code and access files with your permissions. MCP arguments and environment values in `mcp.json` are DPAPI-encrypted at rest on Windows (plaintext elsewhere) and cleartext to the server at launch. Masking in the approval dialog is best effort.

## Tests and Windows build

Run tests first. Set LOCALAGENT_TEST_MODEL to an installed model for live testing. Run the last two commands on Windows x64. GitHub Actions also tests Linux and Windows and uploads an unsigned onedir ZIP artifact after a successful Windows build. Ollama and model weights are separate.

```sh
python -m unittest discover -s . -p 'test_*.py'
python -m pip install "pyinstaller==6.20.0"
python build.py
```

`dist/LocalAgent-Windows-x64.zip` · [MIT](LICENSE)

## Local agent features in the working tree

- **Memory** saves simple first-person facts and preferences locally by default. Use “Remember …”, “记住…” or “覚えて…” for explicit entries. Search, edit, delete, pin, set expiry, clear or disable in Memory; expired entries are not recalled. Long chats get rolling excerpts of user messages. Imported file drafts are excluded from automatic memory. Clearing memory leaves chat history and file vectors intact.
- **Search my files** indexes folders into multiple knowledge libraries (text/Markdown/code/JSON, CSV, Word .docx, Excel .xlsx; PDF text-layer subset only — no OCR, encrypted/scanned PDFs are skipped and reported, page numbers approximate). Indexing is incremental and results carry citation locations. The scan skips hidden entries and links; per-library limits apply. Results enter the draft only on request.
- **Hybrid recall** is off by default. In Memory, confirm **Pull embedding model** for local `nomic-embed-text` if needed, then enable hybrid recall. Queries and uncached memory or file text go to local Ollama `/api/embed`, even before you insert a snippet. The memory button and file panel show the retriever. A missing model or failed embedding request falls back to TF-IDF. If file-cache cleanup fails, search can still return keyword matches. With hybrid disabled, file search uses literal keywords. Disabling memory also stops vector indexing.
- **Skills and plans** include four prompt presets and user-defined prompts. Use Plan or start with “plan”, “计划” or “計画” to request a numbered checklist. Agent turns can auto-plan against the tool registry; unknown tools are rejected before approval, and a turn whose structured plan cannot be generated runs no tools at all (plain chat with a warning). Check steps yourself after verifying work. Progress is saved per chat.
- **Chat library and tasks** — pin/favorite/archive chats, full-text search, edit/regenerate with switchable branches, export Markdown/TXT/JSON with preview and backup. Tool turns run under a task engine (timeline, pause/resume, deadline, call budget) with a redacted history panel, and a privacy center shows storage sizes/counts/switches only.
- **Model center** — catalog favorites, measured generation metrics (unmeasured values omitted), two-model side-by-side comparison of installed local models, and opt-in routing suggestions that ask before switching. There is no terminal command tool and no model file-write tool; the OpenAI-compatible client is reserved but not enabled, and cloud models stay rejected.
- **Web** requires **Tools** and the web toggle. Approved searches send the query to DuckDuckGo with Bing fallback. Fetch uses public HTTPS, checked redirects, pinned DNS and bounded text. Search providers can change markup or block requests.
- **MCP** in chat requires the tools and MCP toggles. The separate connection test can run independently after approval. Configure trusted stdio executables in MCP. Testing or discovery starts real programs with your privileges after confirmation. Servers can access files and networks. Each tool call needs separate approval. Discovery uses protocol 2024-11-05 and exposes structural parameter hints. Tool use is limited to four rounds of four calls per message.

### Desktop preview

Enable **Tools** and open **Desktop**. Desktop starts off, with dry run selected. Only Windows offers live actions. Try “Open Notepad”. Review each target, including fallback attempts. The registry covers Notepad, Calculator, Bilibili and YouTube. Installed handlers vary. Other actions open public HTTPS URLs in the default browser, open known folders, focus selected apps by exact title, or read/write clipboard text. Clipboard reads need separate consent before returning text to the model. A browser controls its own DNS and redirects.

Typing and clicks target a single verified Notepad editing control. Use an exact window title. Save manually. For experimental clicks, install `llama3.2-vision` locally yourself. Approve capture, review the highlighted pixel, then approve or press Esc. Two local passes must agree within eight pixels with confidence of at least 0.5 each. A changed editor, protected title or unsupported capture blocks the click. Desktop tools expose no general shell or unrestricted screen control. Title and secret checks are heuristic. Never submit passwords.

Use **Stop** or hold **F8** on Windows to interrupt pending actions. Already dispatched actions cannot be undone. Each task allows ten desktop attempts. Clear the last 200 action records in Desktop. The log omits text and screenshots. If logging fails, check whether the action already happened before retrying. Further desktop actions are blocked until the log is usable after restart. Chat history can contain approved clipboard text, arguments and tool output. The profile under `~/.localagent-desktop/` is DPAPI-encrypted at rest on Windows and plaintext JSON elsewhere. The shared vector cache is capped at 32 MiB, 500 memories and 2,000 file chunks. Memory deletion prunes its vectors. Rebuild the file index to prune obsolete file vectors. Use trusted local models and review every disclosure. Prompt framing and secret filters are imperfect.

Windows launch paths, input, DPI, emergency stop, vision accuracy and actual retrieval quality still need physical-PC testing. See the [release draft](RELEASE-NOTES.md).

LocalAgent Desktop is MIT licensed. It uses Qt/PySide6 under LGPL-3.0; see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) and `licenses/` for the full texts and Qt replacement instructions.
