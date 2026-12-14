## Windows x64

Download **LocalAgent.exe** and **SHA256SUMS.txt** below. The executable is portable and unsigned. In PowerShell, compare `Get-FileHash .\LocalAgent.exe -Algorithm SHA256` with the published checksum before opening it.

1. Install and start [Ollama](https://ollama.com/download/windows). Models are downloaded separately.
2. Open LocalAgent, select your language and pull a model such as `qwen2.5:0.5b`.
3. Refresh, choose the model and send a message with Ctrl+Enter.

## Included

- Dark desktop UI in English, Simplified Chinese and Japanese
- Streaming chat, model management and local conversation history
- Optional calculator requests with approval for each expression
- Manual file preview in the draft, limited to 64 KiB

History is stored unencrypted in `~/.localagent-desktop/chat.json`. Use local models for sensitive conversations. Cloud models may send messages off-device.

[English](https://github.com/zihengyin5/LocalAgent-Desktop/blob/v0.1.0/README.md) · [中文使用说明](https://github.com/zihengyin5/LocalAgent-Desktop/blob/v0.1.0/README.zh-CN.md) · [日本語](https://github.com/zihengyin5/LocalAgent-Desktop/blob/v0.1.0/README.ja.md)

MIT license for LocalAgent Desktop. Third-party components retain their own licenses.
