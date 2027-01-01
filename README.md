# LocalAgent Desktop

[English](README.md) · [简体中文](README.zh-CN.md) · [日本語](README.ja.md)

A dark, multilingual PySide6 desktop client for [Ollama](https://ollama.com/download). Chat with a local model, switch conversations and review each tool request.

**v0.5.0 development source · unpublished.** The [latest public release](https://github.com/zihengyin5/LocalAgent-Desktop/releases/latest) may have different features and security checks. See [release notes](RELEASE-NOTES.md) and [remaining work](docs/remaining-and-risks.md).

## Highlights

- **Glass theme** — On Windows the app tries native Acrylic, then a compatibility effect. LocalAgent paints the backdrop when native effects are unavailable. Set `LOCALAGENT_GLASS=painted` to force the painted backdrop or `LOCALAGENT_GLASS=off` for a solid background. The default is `auto`.
- **Hardware-aware model picks** — CPU and RAM readings, optional NVIDIA metrics and a rough model size estimate. Performance and fit depend on the workload.
- **Approval-first tools** — tools are off by default. Each call needs your approval.
- **Local model checks** — the client rejects known cloud models. Downloads, approved web tools and external programs can use the network.
- **Trilingual UI** — English, 简体中文, 日本語.
- **Portable Windows build** — PyInstaller targets a single unsigned EXE. Ollama and model weights are separate.

## Setup and chat

- **Integrated first-run setup (Windows)** — on first launch the app checks for Ollama. With confirmation it can install or start the engine and pull `qwen2.5:7b` if needed. It checks the Ollama Inc. signature on installers and executables it launches. Cancellation can take time and leave files or a running service. Use **Install Ollama** to retry. On other platforms install Ollama manually first.
- CPU and RAM update about every two seconds. GPU load and used/total VRAM require the first NVIDIA device reported by nvidia-smi. A dash means unavailable. Click the suggestion to apply it. The estimate reserves system and context memory and uses the larger of the RAM and GPU budgets. Large contexts may still run out of memory.
- Percentages refer to the current layer. Cancel closes the request. Retry asks for the same model again. Ollama controls caching and may keep partial files.
- Completed replies support Markdown and fenced Python, JavaScript, JSON and Bash. Streaming and very long replies stay plain. Images and links are inactive.

Use Ctrl+B for the sidebar and Ctrl+L to focus the draft. Copy reply copies the latest assistant Markdown, including fenced code. Select text to copy just that selection. The Tools switch gates model requests. Web and MCP each need their own switch too. Plan checkboxes track your own review. Explicit `painted` and `off` modes skip animated transitions and composer shadows.

![Offscreen example with synthetic messages and telemetry](docs-screenshot.png)

[Architecture](docs/architecture.md) · [Changelog](CHANGELOG.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [Roadmap](ROADMAP.md)

## Windows x64 public releases

1. Choose a [release](https://github.com/zihengyin5/LocalAgent-Desktop/releases) that provides **LocalAgent.exe** and **SHA256SUMS.txt** together. Read its version-specific instructions.
2. In the download folder run `Get-FileHash .\LocalAgent.exe -Algorithm SHA256` in PowerShell. Compare with the checksum before opening the unsigned portable EXE. No Python installation is needed.
3. Start Ollama and select an installed local chat model, then try “What is 12 × 7?”. To check the server, open `http://127.0.0.1:11434/api/tags`. An empty models list means you still need to download a model. If tools are unsupported, disable tool requests and start a new chat.
4. To uninstall, close the app and remove the EXE. History and Ollama models remain on disk. Delete any unwanted conversations and models separately.

On Ubuntu install Qt libraries with `sudo apt install libegl1 libgl1 libxkbcommon0 libdbus-1-3 libxcb-cursor0` before running from source.

## Start here

Install and start Ollama. Install Python 3.12 with pip, extract the source and open a terminal in the folder containing main.py. Use a virtual environment if possible.

```sh
python -m pip install -r requirements.txt
python main.py
```

Choose English in the sidebar. Accept the suggested model or type `qwen2.5:0.5b` for a small first test. Open **Model catalog** to browse 39 downloadable models (general / reasoning / vision / code / embedding) as smooth-scrolling cards with approximate sizes and a fit check against this machine's memory, or click **Pull model** for a typed tag, confirm the download, then **Refresh**, select the model and press Enter to send or Shift+Enter for a new line. Downloads require internet and disk space. If memory runs low, use a smaller model.

**Appearance:** The main window and panels (including the model catalog) use liquid glass — native Windows acrylic where available, painted glass elsewhere. Sidebar **Settings** adjusts glass opacity (30–95%) with live preview; the choice persists in `settings.json`.

**Updates:** LocalAgent checks GitHub Releases shortly after launch (at most twice a day; a version can be skipped) and from the sidebar **Check for updates** button. When a newer release exists it shows the release notes and, after you confirm, downloads `LocalAgent.exe`, verifies the SHA-256 digest GitHub publishes for the asset, then closes, replaces itself and reopens — no manual delete/re-download. Source/dev copies and protected install folders get the verified file opened instead of an automatic replace.

## Control and privacy

The client calls `127.0.0.1:11434`. If offline, start Ollama or run `ollama serve` and refresh. The loopback API is unauthenticated. Before every chat request the client checks the model against Ollama’s reported local list. A local impostor can lie. Back up the plaintext `~/.localagent-desktop/` folder privately before upgrading. Legacy history migrates on save. Each JSON file, including `chat.json`, is limited to 32 MiB. A failed save preserves the last saved file. Repair damaged or oversized history offline and restart. Delete chat also removes memories linked to that conversation. Separate writes can fail partway and backups remain.

Read file adds up to 64 KiB of UTF-8 text to the draft. Review before sending. Calculator requests are off by default and require a tool-capable model. Each expression needs approval. Rejection returns a denial to the model. Only enable trusted MCP servers. They can run code and access files with your permissions. MCP arguments and environment values in `mcp.json` are plaintext. Masking in the approval dialog is best effort.

## Tests and Windows build

Run tests first. Set LOCALAGENT_TEST_MODEL to an installed model for live testing. Run the last two commands on Windows x64. GitHub Actions also tests Linux and Windows and uploads an unsigned EXE artifact after a successful Windows build. Ollama and model weights are separate.

```sh
python -m unittest discover -s . -p 'test_*.py'
python -m pip install "pyinstaller==6.20.0"
python build.py
```

`dist/LocalAgent.exe` · [MIT](LICENSE)

## Local agent features in the working tree

- **Memory** saves simple first-person facts and preferences locally by default. Use “Remember …”, “记住…” or “覚えて…” for explicit entries. Search, edit, delete, clear or disable in Memory. Long chats get rolling excerpts of user messages. Imported file drafts are excluded from automatic memory. Clearing memory leaves chat history and file vectors intact.
- **Search my files** indexes a selected folder of UTF-8 TXT, Markdown, Python, JSON and CSV files. Rebuild after changes. The scan skips hidden entries, links and detected binary files. Limits are 256 KiB per file, 1,000 files and 16 MiB total. Results enter the draft only on request.
- **Hybrid recall** is off by default. In Memory, confirm **Pull embedding model** for local `nomic-embed-text` if needed, then enable hybrid recall. Queries and uncached memory or file text go to local Ollama `/api/embed`, even before you insert a snippet. The memory button and file panel show the retriever. A missing model or failed embedding request falls back to TF-IDF. If file-cache cleanup fails, search can still return keyword matches. With hybrid disabled, file search uses literal keywords. Disabling memory also stops vector indexing.
- **Skills and plans** include four prompt presets and user-defined prompts. Use Plan or start with “plan”, “计划” or “計画” to request a numbered checklist. Only recognized steps are saved. Planning disables tools. Check steps yourself after verifying work. Progress is saved per chat.
- **Web** requires **Tools** and the web toggle. Approved searches send the query to DuckDuckGo with Bing fallback. Fetch uses public HTTPS, checked redirects, pinned DNS and bounded text. Search providers can change markup or block requests.
- **MCP** in chat requires the tools and MCP toggles. The separate connection test can run independently after approval. Configure trusted stdio executables in MCP. Testing or discovery starts real programs with your privileges after confirmation. Servers can access files and networks. Each tool call needs separate approval. Discovery uses protocol 2024-11-05 and exposes structural parameter hints. Tool use is limited to four rounds of four calls per message.

### Desktop preview

Enable **Tools** and open **Desktop**. Desktop starts off, with dry run selected. Only Windows offers live actions. Try “Open Notepad”. Review each target, including fallback attempts. The registry covers Notepad, Calculator, Bilibili and YouTube. Installed handlers vary. Other actions open public HTTPS URLs in the default browser, open known folders, focus selected apps by exact title, or read/write clipboard text. Clipboard reads need separate consent before returning text to the model. A browser controls its own DNS and redirects.

Typing and clicks target a single verified Notepad editing control. Use an exact window title. Save manually. For experimental clicks, install `llama3.2-vision` locally yourself. Approve capture, review the highlighted pixel, then approve or press Esc. Two local passes must agree within eight pixels with confidence of at least 0.5 each. A changed editor, protected title or unsupported capture blocks the click. Desktop tools expose no general shell or unrestricted screen control. Title and secret checks are heuristic. Never submit passwords.

Use **Stop** or hold **F8** on Windows to interrupt pending actions. Already dispatched actions cannot be undone. Each task allows ten desktop attempts. Clear the last 200 action records in Desktop. The log omits text and screenshots. If logging fails, check whether the action already happened before retrying. Further desktop actions are blocked until the log is usable after restart. Chat history can contain approved clipboard text, arguments and tool output. The profile under `~/.localagent-desktop/` is plaintext. The shared vector cache is capped at 32 MiB, 500 memories and 2,000 file chunks. Memory deletion prunes its vectors. Rebuild the file index to prune obsolete file vectors. Use trusted local models and review every disclosure. Prompt framing and secret filters are imperfect.

Windows launch paths, input, DPI, emergency stop, vision accuracy and actual retrieval quality still need physical-PC testing. See the [release draft](RELEASE-NOTES.md).
