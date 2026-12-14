## Windows x64

下载 **LocalAgent.exe** 和 **SHA256SUMS.txt**。在 PowerShell 中运行 `Get-FileHash .\LocalAgent.exe -Algorithm SHA256` 核对校验值。此版本免安装、未签名，无需 Python。安装并启动 [Ollama](https://ollama.com/download/windows) 后，下载模型并刷新列表。

Download **LocalAgent.exe** and compare its SHA-256 with **SHA256SUMS.txt** before opening it. The portable Windows executable is unsigned. Install Ollama separately and start it before chatting.

## Changes since v0.1.0

- Check Ollama availability automatically and open the official setup guide on request.
- Monitor CPU, RAM and NVIDIA resources. Choose a model based on available memory.
- See progress per model layer, cancel a pull or retry an interrupted download.
- Read Markdown replies with syntax highlighting for Python, JavaScript, JSON and Bash.

GPU readings require nvidia-smi and cover the first NVIDIA device. Ollama manages partial downloads. Conversation history remains unencrypted in `~/.localagent-desktop/chat.json`. Back up this file before upgrading. Use local models for private conversations.

[English](https://github.com/zihengyin5/LocalAgent-Desktop/blob/v0.2.0/README.md) · [中文](https://github.com/zihengyin5/LocalAgent-Desktop/blob/v0.2.0/README.zh-CN.md) · [日本語](https://github.com/zihengyin5/LocalAgent-Desktop/blob/v0.2.0/README.ja.md) · [Changes](https://github.com/zihengyin5/LocalAgent-Desktop/compare/v0.1.0...v0.2.0)
