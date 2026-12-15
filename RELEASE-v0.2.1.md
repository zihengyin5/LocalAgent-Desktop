## Windows x64

下载 **LocalAgent.exe** 和 **SHA256SUMS.txt**。用 PowerShell 运行 `Get-FileHash .\LocalAgent.exe -Algorithm SHA256` 核对校验值。关闭旧版本后替换 EXE 即可。建议先备份 `~/.localagent-desktop/chat.json`。

- 删除会话写盘失败时保留会话和草稿，成功后恢复相邻会话的草稿。
- 刷新模型列表时保留仍可用的选择，删除模型后同步更新列表。
- 取消重试下载时保留刚编辑的模型名。

## Maintenance fixes

- Keep the active chat and draft if saving a deletion fails. Restore the neighboring draft after successful deletion.
- Keep the selected model on refresh when available and remove deleted models from the picker.
- Preserve edits to the model name when dismissing a download retry.

The portable Windows x64 build is unsigned. Verify its SHA-256 before running. Close the app before replacing the previous executable. New users need [Ollama](https://ollama.com/download/windows).

[English](https://github.com/zihengyin5/LocalAgent-Desktop/blob/v0.2.1/README.md) · [中文](https://github.com/zihengyin5/LocalAgent-Desktop/blob/v0.2.1/README.zh-CN.md) · [日本語](https://github.com/zihengyin5/LocalAgent-Desktop/blob/v0.2.1/README.ja.md) · [Changes](https://github.com/zihengyin5/LocalAgent-Desktop/compare/v0.2.0...v0.2.1)
