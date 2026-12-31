# LocalAgent Desktop

[English](README.md) · [简体中文](README.zh-CN.md) · [日本語](README.ja.md)

基于 PySide6 的深色桌面客户端，支持 [Ollama](https://ollama.com/download) 本地对话、多会话和逐次授权的计算工具。


![LocalAgent Desktop](docs/screenshot.png)

## 亮点

- **玻璃主题** — Windows 11 支持原生 Acrylic 和 Mica（默认 Acrylic），Windows 10 使用兼容的 Acrylic 效果。原生效果不可用时，应用会自行绘制背景。环境变量 `LOCALAGENT_GLASS` 默认为 `auto`，设为 `painted` 可强制绘制背景，设为 `off` 可使用纯色背景。
- **按硬件推荐模型** — 实时显示 CPU/内存/GPU/显存占用，并估算你的机器能跑多大的模型。
- **工具逐次授权** — 计算工具默认关闭，每次调用都要你批准。没有 shell，模型不能自行读文件。
- **隐私优先** — 对话只存本地文件，请求只发往 `127.0.0.1:11434`。
- **三语界面** — English、简体中文、日本語。
- **Windows 便携版** — 单文件 EXE，附 SHA256 校验，无需安装 Python。

## v0.2.0 新功能

- **整合版首次设置（Windows）** — 首次启动自动检测 Ollama；经你确认后从官网下载安装包（约 2 GB）、验证签名、静默安装到当前用户、启动引擎，并在没有模型时自动下载 `qwen2.5:7b`（约 4.7 GB）。全程可取消且不再自动提示；需要时点「自动安装 Ollama」重试。其他平台请先手动安装 Ollama。
- 每约 2 秒刷新 CPU、内存和第一块 NVIDIA 显卡的负载及已用/总显存。无法通过 nvidia-smi 读取的值显示为“—”。点击推荐项可选用该模型。算法预留系统及上下文空间，按可用内存和空闲显存中较充足的一项估算。长上下文仍可能超出容量。
- 进度按当前层显示。取消会断开下载请求，重试会重新请求同一模型。缓存和部分文件由 Ollama 管理。
- 回复完成后显示 Markdown，支持 Python、JavaScript、JSON、Bash 围栏代码高亮。流式输出和超长回复保留纯文本，图片和链接不激活。

[Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [Roadmap](ROADMAP.md)

## Windows x64 快速使用

1. 在[发布页](https://github.com/zihengyin5/LocalAgent-Desktop/releases/latest)下载 **LocalAgent.exe** 和 **SHA256SUMS.txt**。
2. 在下载目录打开 PowerShell，执行 `Get-FileHash .\LocalAgent.exe -Algorithm SHA256`。核对校验值后打开免安装 EXE。文件未签名，无需安装 Python。
3. 首次启动确认整合设置（自动安装 Ollama 并按需下载 `qwen2.5:7b`），然后试发「12 乘 7 等于多少？」。访问 `http://127.0.0.1:11434/api/tags` 可检查服务，模型列表为空时先下载模型。模型不支持工具时，取消勾选计算请求并新建会话。
4. 卸载时关闭程序并删除 EXE。聊天记录和 Ollama 模型会保留，如需清理请分别删除。

Ubuntu 从源码运行前可执行 `sudo apt install libegl1 libgl1 libxkbcommon0 libdbus-1-3 libxcb-cursor0` 安装 Qt 所需的库。

## 快速开始

安装并启动 Ollama，安装带 pip 的 Python 3.12。解压源码，在 main.py 所在目录打开终端，建议使用虚拟环境。

```sh
python -m pip install -r requirements.txt
python main.py
```

保留推荐模型，或输入较小的 `qwen2.5:0.5b` 试用。点击「下载模型」并确认，完成后点击「刷新模型」，选中模型并按 Ctrl+Enter 发送。下载需要网络和磁盘空间。内存不足时请换用更小的模型。

## 权限与隐私

客户端连接 `127.0.0.1:11434`。无法连接时请启动 Ollama 或运行 `ollama serve` 后刷新。云模型可能上传完整的当前会话，敏感内容请使用本地模型。记录以明文存放在 `~/.localagent-desktop/chat.json`。升级前建议备份，旧记录会在保存时迁移。删除会话仅移除选中的会话。文件损坏时暂停保存，修复后请重启。

手动读取文件最多将 64 KiB 的 UTF-8 文本插入草稿，发送前请检查。模型请求计算默认关闭，需要支持工具的模型，每条算式都需确认。拒绝后模型收到拒绝提示。模型无法执行命令或自行读文件。

## 测试与 Windows 打包

先运行测试。设置环境变量 LOCALAGENT_TEST_MODEL 为已安装的模型名即可启用真实对话测试。最后两条命令在 Windows x64 上运行。GitHub Actions 会在 Linux 和 Windows 测试，Windows 构建成功后上传未签名的 EXE。Ollama 和模型需要单独安装。

```sh
python -m unittest -v
python -m pip install "pyinstaller>=6.10,<7"
python build.py
```

`dist/LocalAgent.exe` · [MIT](LICENSE)

## 本地智能体功能

- **长期记忆（本地）**：你说出的事实/偏好（或「记住…」）会提取保存到 `~/.localagent-desktop/memory.json`，后续对话按相关性召回；记忆面板可搜索、修改、删除、清空或关闭。长对话自动生成摘要条目。除召回片段发给所选模型外，数据不出本机。
- **文件知识搜索**：在搜索面板选择文件夹，本地索引文本类文件（跳过隐藏/二进制/超大文件），带片段搜索，仅在你选择时插入草稿。
- **技能与计划**：内置总结/翻译/解释代码/写邮件技能，可保存自定义技能；消息以「计划」开头可生成持久化步骤清单。
