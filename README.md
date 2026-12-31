# LocalAgent Desktop

[English](README.md) · [简体中文](README.zh-CN.md) · [日本語](README.ja.md)

A dark, multilingual PySide6 desktop client for [Ollama](https://ollama.com/download). Chat with a local model, switch conversations and review each tool request.


![LocalAgent Desktop](docs/screenshot.png)

## Highlights

- **Glass theme** — Windows 11 supports native Acrylic and Mica (Acrylic by default), with an Acrylic fallback on Windows 10. LocalAgent paints the backdrop when native effects are unavailable. Set `LOCALAGENT_GLASS=painted` to force the painted backdrop or `LOCALAGENT_GLASS=off` for a solid background. The default is `auto`.
- **Hardware-aware model picks** — live CPU/RAM/GPU/VRAM readouts and a memory-fit estimate that suggests a model your machine can actually run.
- **Approval-first tools** — tools are off by default. Each call needs your approval.
- **Private by default** — the client uses loopback for Ollama. Cloud models, downloads, web access and external programs can send data elsewhere.
- **Trilingual UI** — English, 简体中文, 日本語.
- **Portable Windows build** — single unsigned EXE with SHA256 checksum, no Python needed.

## What’s new in v0.2.0

- **Integrated first-run setup (Windows)** — on first launch the app checks for Ollama; with your confirmation it downloads the official installer (about 2 GB), verifies its signature, installs it silently per-user, starts the engine, and pulls `qwen2.5:7b` (about 4.7 GB) if no model is installed. Everything is cancellable and the prompt never repeats; use **Install Ollama** to retry. On other platforms install Ollama manually first.
- CPU and RAM update about every two seconds. GPU load and used/total VRAM require the first NVIDIA device reported by nvidia-smi. A dash means unavailable. Click the suggestion to apply it. The estimate reserves system and context memory and uses the larger of the RAM and GPU budgets. Large contexts may still run out of memory.
- Percentages refer to the current layer. Cancel closes the request. Retry asks for the same model again. Ollama controls caching and may keep partial files.
- Completed replies support Markdown and fenced Python, JavaScript, JSON and Bash. Streaming and very long replies stay plain. Images and links are inactive.

[Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [Roadmap](ROADMAP.md)

## Windows x64 quick start

1. Download **LocalAgent.exe** and **SHA256SUMS.txt** from the [release page](https://github.com/zihengyin5/LocalAgent-Desktop/releases/latest).
2. In the download folder run `Get-FileHash .\LocalAgent.exe -Algorithm SHA256` in PowerShell. Compare with the checksum before opening the unsigned portable EXE. No Python installation is needed.
3. On first launch, confirm the integrated setup (it installs Ollama and pulls `qwen2.5:7b` if needed), then try “What is 12 × 7?”. To check the server, open `http://127.0.0.1:11434/api/tags`. An empty models list means you still need to download a model. If tools are unsupported, disable tool requests and start a new chat.
4. To uninstall, close the app and remove the EXE. History and Ollama models remain on disk. Delete any unwanted conversations and models separately.

On Ubuntu install Qt libraries with `sudo apt install libegl1 libgl1 libxkbcommon0 libdbus-1-3 libxcb-cursor0` before running from source.

## Start here

Install and start Ollama. Install Python 3.12 with pip, extract the source and open a terminal in the folder containing main.py. Use a virtual environment if possible.

```sh
python -m pip install -r requirements.txt
python main.py
```

Choose English in the sidebar. Accept the suggested model or type `qwen2.5:0.5b` for a small first test. Click **Pull model**, confirm the download, then **Refresh**, select the model and press Enter to send. Downloads require internet and disk space. If memory runs low, use a smaller model.

## Control and privacy

The client calls `127.0.0.1:11434`. If offline, start Ollama or run `ollama serve` and refresh. Cloud models may transmit the entire active conversation. Use local models for sensitive data. History is plain text in `~/.localagent-desktop/chat.json`. Old message lists migrate on save. Back up this file before upgrading. Delete chat removes the selected conversation. Damaged history disables saving until repaired and restarted.

Read file adds up to 64 KiB of UTF-8 text to the draft. Review before sending. Calculator requests are off by default and require a tool-capable model. Each expression needs approval. Rejection returns a denial to the model. Only enable trusted MCP servers. They can run code and access files with your permissions.

## Tests and Windows build

Run tests first. Set LOCALAGENT_TEST_MODEL to an installed model for live testing. Run the last two commands on Windows x64. GitHub Actions also tests Linux and Windows and uploads an unsigned EXE artifact after a successful Windows build. Ollama and model weights are separate.

```sh
python -m unittest -v
python -m pip install "pyinstaller>=6.10,<7"
python build.py
```

`dist/LocalAgent.exe` · [MIT](LICENSE)

## Local agent features in the working tree

- **Memory** saves simple first-person facts and preferences locally by default. Use “Remember …”, “记住…” or “覚えて…” for explicit entries. Search, edit, delete, clear or disable in Memory. Long chats get rolling excerpts of user messages. Imported file drafts are excluded from automatic memory. Deleting a chat and clearing memory are separate operations.
- **Search my files** indexes a selected folder of UTF-8 TXT, Markdown, Python, JSON and CSV files. Rebuild after changes. Hidden, linked, binary and oversized files are skipped. Results enter the draft only on request.
- **Hybrid recall** is off by default. In Memory, confirm **Pull embedding model** for local `nomic-embed-text` if needed, then enable hybrid recall. The first query builds missing vectors using Ollama `/api/embed`. The memory button and file panel show the retriever. Missing models, malformed vectors or service errors fall back to TF-IDF. With hybrid disabled, file search uses literal keywords. Disabling memory also stops vector indexing.
- **Skills and plans** include four prompt presets and user-defined prompts. Use Plan or start with “plan”, “计划” or “計画” for a numbered checklist. Planning disables tools. Check steps yourself after verifying work. Progress is saved per chat.
- **Web** requires **Allow tool requests** and the web toggle. Approved searches send the query to DuckDuckGo with Bing fallback. Fetch uses public HTTPS, checked redirects, pinned DNS and bounded text. Search providers can change markup or block requests.
- **MCP** requires the tools and MCP toggles. Configure trusted stdio executables in MCP. Testing or discovery starts real programs with your privileges after confirmation. Servers can access files and networks. Each tool call needs separate approval. Discovery uses protocol 2024-11-05 and exposes structural parameter hints. Tool use is limited to four rounds of four calls per message.

### Desktop preview

Enable **Allow tool requests** and open **Desktop**. Desktop starts off, with dry run selected. Only Windows offers live actions. Try “Open Notepad”. Review each target, including fallback attempts. The registry covers Notepad, Calculator, Bilibili and YouTube. Installed handlers vary. Other actions open public HTTPS URLs in the default browser, open known folders, focus selected apps by exact title, or read/write clipboard text. Clipboard reads need separate consent before returning text to the model. A browser controls its own DNS and redirects.

Typing and clicks target a single verified Notepad editing control. Use an exact window title. Save manually. For experimental clicks, install `llama3.2-vision` locally yourself. Approve capture, review the highlighted pixel, then approve or press Esc. Two local passes must agree within eight pixels with confidence of at least 0.5 each. A changed editor, protected title or unsupported capture blocks the click. No general shell, arbitrary executable, password entry or unrestricted screen control is provided.

Use **Stop** or hold **F8** on Windows to interrupt pending actions. Already dispatched actions cannot be undone. Each task allows ten desktop attempts. Clear the last 200 action records in Desktop. The log omits text and screenshots. Chat history can contain approved clipboard text, arguments and tool output. The profile under `~/.localagent-desktop/` is plaintext. The shared vector cache is capped at 32 MiB, 500 memories and 2,000 file chunks. Memory deletion prunes its vectors. Rebuild the file index to prune obsolete file vectors. Use trusted local models and review every disclosure. Prompt framing and secret filters are imperfect.

Windows launch paths, input, DPI, emergency stop, vision accuracy and actual retrieval quality still need physical-PC testing. See the [release draft](RELEASE-NOTES.md).
