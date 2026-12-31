# LocalAgent Desktop

[English](README.md) · [简体中文](README.zh-CN.md) · [日本語](README.ja.md)

A dark, multilingual PySide6 desktop client for [Ollama](https://ollama.com/download). Chat with a local model, switch conversations and review each calculator request.


![LocalAgent Desktop](docs/screenshot.png)

## Highlights

- **Glass theme** — Windows 11 supports native Acrylic and Mica (Acrylic by default), with an Acrylic fallback on Windows 10. LocalAgent paints the backdrop when native effects are unavailable. Set `LOCALAGENT_GLASS=painted` to force the painted backdrop or `LOCALAGENT_GLASS=off` for a solid background. The default is `auto`.
- **Hardware-aware model picks** — live CPU/RAM/GPU/VRAM readouts and a memory-fit estimate that suggests a model your machine can actually run.
- **Approval-first tools** — the calculator tool is off by default and every call needs your OK. No shell, no model-directed file access.
- **Private by default** — chats stay in a local file, requests go to `127.0.0.1:11434` only.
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
3. On first launch, confirm the integrated setup (it installs Ollama and pulls `qwen2.5:7b` if needed), then try “What is 12 × 7?”. To check the server, open `http://127.0.0.1:11434/api/tags`. An empty models list means you still need to download a model. If tools are unsupported, disable calculator requests and start a new chat.
4. To uninstall, close the app and remove the EXE. History and Ollama models remain on disk. Delete any unwanted conversations and models separately.

On Ubuntu install Qt libraries with `sudo apt install libegl1 libgl1 libxkbcommon0 libdbus-1-3 libxcb-cursor0` before running from source.

## Start here

Install and start Ollama. Install Python 3.12 with pip, extract the source and open a terminal in the folder containing main.py. Use a virtual environment if possible.

```sh
python -m pip install -r requirements.txt
python main.py
```

Choose English in the sidebar. Accept the suggested model or type `qwen2.5:0.5b` for a small first test. Click **Pull model**, confirm the download, then **Refresh**, select the model and press Ctrl+Enter to send. Downloads require internet and disk space. If memory runs low, use a smaller model.

## Control and privacy

The client calls `127.0.0.1:11434`. If offline, start Ollama or run `ollama serve` and refresh. Cloud models may transmit the entire active conversation. Use local models for sensitive data. History is plain text in `~/.localagent-desktop/chat.json`. Old message lists migrate on save. Back up this file before upgrading. Delete chat removes the selected conversation. Damaged history disables saving until repaired and restarted.

Read file adds up to 64 KiB of UTF-8 text to the draft. Review before sending. Calculator requests are off by default and require a tool-capable model. Each expression needs approval. Rejection returns a denial to the model. No shell or model-directed file access.

## Tests and Windows build

Run tests first. Set LOCALAGENT_TEST_MODEL to an installed model for live testing. Run the last two commands on Windows x64. GitHub Actions also tests Linux and Windows and uploads an unsigned EXE artifact after a successful Windows build. Ollama and model weights are separate.

```sh
python -m unittest -v
python -m pip install "pyinstaller>=6.10,<7"
python build.py
```

`dist/LocalAgent.exe` · [MIT](LICENSE)

## Local agent features

- **Long-term memory (local)** — facts/preferences you state (or say "remember …" / 「记住…」/「覚えて…」) are extracted locally to `~/.localagent-desktop/memory.json`, recalled by relevance in later chats, and shown in the Memory panel where you can search, edit, delete, clear, or turn memory off. Long conversations get an extractive summary entry. Nothing leaves your machine except the recalled snippets sent to your chosen model.
- **File knowledge search** — pick a folder in the Search panel; text-like files are indexed locally (hidden/binary/oversized skipped), searched with snippets, and only inserted into your draft when you choose.
- **Skills & plans** — built-in summarize/translate/explain-code/draft-email skills plus your own saved prompt skills; start a message with plan/计划/計画 to get a persisted step checklist.
- **Web search/fetch (opt-in)** — tick "Allow web search/fetch" plus tool requests; the model may then request `web_search` (DuckDuckGo, Bing fallback) or `web_fetch`. Every call needs your approval. Fetches are https-only, SSRF-checked (private/loopback/link-local blocked, DNS pinned, redirects re-validated), size-capped, and returned as untrusted text.
- **MCP tools (opt-in)** — configure stdio MCP servers in the MCP panel (stored in `~/.localagent-desktop/mcp.json`), tick "Enable MCP tools" plus tool requests, and approve each call. Servers run without a shell, with a minimal environment, timeouts and capped output. Tool rounds are capped at 4 per message.
