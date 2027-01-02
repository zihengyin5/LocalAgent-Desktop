# LocalAgent Desktop

[English](README.md) · [简体中文](README.zh-CN.md) · [日本語](README.ja.md)

[![CI](https://github.com/zihengyin5/LocalAgent-Desktop/actions/workflows/desktop.yml/badge.svg)](https://github.com/zihengyin5/LocalAgent-Desktop/actions/workflows/desktop.yml) [![Latest release](https://img.shields.io/github/v/release/zihengyin5/LocalAgent-Desktop)](https://github.com/zihengyin5/LocalAgent-Desktop/releases/latest) [![License: MIT](https://img.shields.io/github/license/zihengyin5/LocalAgent-Desktop)](LICENSE)

基于 PySide6 的桌面客户端，提供深色与浅色玻璃主题，支持 [Ollama](https://ollama.com/download) 本地对话、多会话和逐次授权的工具。

**v1.0.1 为当前正式版。** 请从[最新 Release](https://github.com/zihengyin5/LocalAgent-Desktop/releases/latest)下载；安装步骤与已知限制见 [RELEASE-v1.0.1.md](RELEASE-v1.0.1.md)，完整历史见[更新日志](CHANGELOG.md)，未完成事项见[待办事项与风险](docs/remaining-and-risks.md)。

## 亮点

- **玻璃主题** — Windows 上优先尝试原生 Acrylic，再尝试兼容效果。原生效果不可用时，应用会自行绘制背景。环境变量 `LOCALAGENT_GLASS` 默认为 `auto`，设为 `painted` 可强制绘制背景，设为 `off` 可使用纯色背景。在**设置 → 主题**中可选跟随系统、深色或浅色，立即生效；`LOCALAGENT_THEME=dark|light|auto` 可在启动时覆盖已保存的选择。
- **按硬件推荐模型** — 显示 CPU 和内存占用，可读取时显示 NVIDIA 指标。推荐大小仅供参考。
- **工具逐次授权** — 工具默认关闭，每次调用都要你批准。请只配置可信的 MCP 程序。
- **本地模型检查** — 应用拒绝已知云模型。下载、获批的联网工具和外部程序可能对外通信。
- **三语界面** — English、简体中文、日本語。
- **Windows 便携版** — 打包为未签名的 onedir ZIP（Qt 库保持可替换文件，满足 LGPL），Ollama 和模型需另行安装。

## 设置与对话

- **整合版首次设置（Windows）** — 首次启动自动检测 Ollama。经你确认后可按需安装、启动引擎并下载 `qwen2.5:7b`。启动安装程序和现有引擎前检查 Ollama Inc. 签名。取消可能需要等待，已下载的文件或已启动的服务可能保留。可点「自动安装 Ollama」重试。其他平台请先手动安装 Ollama。
- 每约 2 秒刷新 CPU、内存和第一块 NVIDIA 显卡的负载及已用/总显存。无法通过 nvidia-smi 读取的值显示为“—”。点击推荐项可选用该模型。算法预留系统及上下文空间，按可用内存和空闲显存中较充足的一项估算。长上下文仍可能超出容量。
- 进度按当前层显示。取消会断开下载请求，重试会重新请求同一模型。缓存和部分文件由 Ollama 管理。
- 回复完成后显示 Markdown，支持 Python、JavaScript、JSON、Bash 围栏代码高亮。流式输出和超长回复保留纯文本，图片和链接不激活。

按 Ctrl+B 切换侧栏，Ctrl+L 聚焦输入框。「复制回答」复制最近一条助手回复的 Markdown 原文，包括代码块。选中文字后只复制所选内容。模型请求工具需先打开「工具」，联网和 MCP 还需各自开启。计划进度由你手动勾选。 显式选择 `painted` 或 `off` 可关闭过渡动画和输入区阴影。

![离屏截图，中文空状态界面，硬件数据为模拟数据——不是真机实拍](screenshot-main.png)

![同一组模拟对话的浅色主题界面，同样为离屏生成](screenshot-light.png)

*截图来源：由 `shot.py` 离屏生成（中文深色空状态、模拟硬件数据）；英文深色对话版 `docs-screenshot.png` 由 `shot2.py` 生成，浅色版 `screenshot-light.png` 由 `shot3.py` 以相同模拟数据生成，见[英文 README](README.md)。三张图均不含个人数据。*

[架构](docs/architecture.md) · [签名方案评估](docs/signing.md) · [更新日志](CHANGELOG.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [Roadmap](ROADMAP.md)

## 安装

两种方式：Windows 便携 ZIP（无需 Python）或源码运行（Windows、Linux；macOS 未测试）。两种方式都需要 [Ollama](https://ollama.com/download) 和至少一个已下载的本地模型——本应用只是客户端，不内置推理引擎和模型权重。

### 方式 A — Windows x64 便携 ZIP

1. 在[发布页](https://github.com/zihengyin5/LocalAgent-Desktop/releases)选择同时提供 **LocalAgent-Windows-x64.zip** 和 **SHA256SUMS.txt** 的版本，阅读对应版本的说明，不要默认本 README 描述的就是该版本。
2. 在下载目录打开 PowerShell，执行 `Get-FileHash .\LocalAgent-Windows-x64.zip -Algorithm SHA256`，解压**之前**先与 `SHA256SUMS.txt` 核对；不一致就停下重新下载。核对后解压运行 `LocalAgent\LocalAgent.exe`，不要把 EXE 移出文件夹（需要 `_internal/`）。
3. 包内 EXE 目前**未签名**，Windows SmartScreen 会提示未知发布者。这是当前预期行为（见[签名方案评估](docs/signing.md)），但只有在校验值一致且确从官方发布页下载时才应继续。
4. 首次启动会检测 Ollama，经你确认后可安装/启动并下载 `qwen2.5:7b`（数 GB，需要网络和磁盘空间）；启动安装程序和引擎前会检查 Ollama Inc. 签名。自己装 Ollama 的话可以拒绝。
5. 选择已安装的本地聊天模型，试发「12 乘 7 等于多少？」。访问 `http://127.0.0.1:11434/api/tags` 可直接检查服务；模型列表为空说明还没下载模型（侧栏「下载模型」，或 `ollama pull qwen2.5:7b`）。
6. 卸载时关闭程序并删除解压出的 `LocalAgent` 文件夹。聊天记录（`~/.localagent-desktop/`）、Ollama 及其模型会保留，如需清理请分别删除。

### 方式 B — 源码运行

前置条件：带 pip 的 Python 3.12、已安装并运行的 Ollama（不是系统服务时运行 `ollama serve`）、一个本地模型（`ollama pull qwen2.5:7b`，或先用较小的 `qwen2.5:0.5b` 试用）。Ubuntu 需先装 Qt 运行库：`sudo apt install libegl1 libgl1 libxkbcommon0 libdbus-1-3 libxcb-cursor0`。

```powershell
# Windows PowerShell，在 main.py 所在目录
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m pip check
python main.py
```

```sh
# Linux / macOS，在 main.py 所在目录
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m pip check
python main.py
```

然后在侧栏选择语言，保留推荐模型或输入模型名，按需点击「下载模型」并确认，完成后「刷新模型」，选中模型按 Enter 发送（Shift+Enter 换行）。下载需要网络和磁盘空间；内存不足时换小模型或缩短上下文。

### 常见问题

| 现象 | 检查 |
| --- | --- |
| 提示未连接 Ollama | Ollama 是否在运行？打开 `http://127.0.0.1:11434/api/tags`，打不开就启动 Ollama 或运行 `ollama serve` 后点「刷新模型」。 |
| 模型列表为空 | 还没下载模型：`ollama pull qwen2.5:7b` 或用侧栏「下载模型」。 |
| 工具不触发/报错 | 所选模型可能不支持工具调用（如纯视觉的 `qwen2.5vl:7b`）。换 `qwen2.5:7b` 等支持工具的模型，或关闭「工具」新建会话。 |
| 回复中断/内存不足 | 模型加上下文超出内存/显存。换小模型；侧栏估算只是参考，不是保证。 |
| 玻璃效果异常或卡顿 | 设 `LOCALAGENT_GLASS=painted` 用软件绘制背景，或 `off` 用纯色背景，重启生效。 |
| 历史损坏或超限 | 先备份 `~/.localagent-desktop/`；每个 JSON 文件上限 32 MiB。离线修复后重启，保存失败时应用保留旧文件。 |

**外观：** 主窗口与各面板（包括模型目录）使用液态玻璃——Windows 上优先原生亚克力，其余环境用绘制玻璃。侧栏「设置」可调玻璃不透明度（30–95%）并实时预览，还可切换主题、低性能/减少动态效果（纯色背景、无动画阴影，立即生效）和模型路由建议（默认关，先询问才切换），选择保存在 `settings.json`。

**更新：** LocalAgent 会在启动后不久检查 GitHub Releases（每天至多两次，可跳过某个版本），也可从侧栏「检查更新」手动检查。有新版本时点「下载并安装」：应用会从本仓库官方 Release 下载 `LocalAgent-Windows-x64.zip`，核对 GitHub 公布的 SHA-256 摘要并显示进度；你确认重启后，应用会关闭、整体替换应用文件夹（旧版保留为旁边带时间戳的备份文件夹）并重新打开，个人数据不受影响。当前构建未签名，摘要只能证明文件完整、不能认证发布者；同一弹窗里仍可打开官方发布页。源码/开发副本与受保护的安装目录则改为打开发布页。

## 与同类工具对比

2027-01-01 按各项目官方文档核对；功能变化很快，决策前请再确认。此表只谈适用场景，不做排名——竞品在多个方面更成熟。

| | LocalAgent Desktop | LM Studio | Open WebUI | Ollama CLI |
| --- | --- | --- | --- | --- |
| 形态 | 单用户桌面应用（PySide6） | 单用户桌面应用 | 自托管 Web 平台 | 命令行/守护进程 |
| 推理引擎 | 无——仅连接本地 Ollama | 内置（llama.cpp、Apple 芯片 MLX） | 无——连接 Ollama/OpenAI 兼容/云 API | 本身即引擎 |
| 源码/许可 | 开源，MIT | 专有 GUI（个人与工作免费） | 开源，自有许可（含品牌条款） | 开源，MIT |
| 多用户/账号 | 无 | 无 | 有，含角色与分组 | 无 |
| 模型管理 | 经 Ollama 下载/删除、硬件适配估算、精选目录 | 内置 Hugging Face 浏览器、量化筛选 | 经所连后端 | `ollama pull/list/rm` |
| 工具/MCP | 内置工具 + stdio MCP，**每次调用都要批准**，默认关闭 | MCP 主机（本地与远程），确认弹窗可配置 | MCP（Streamable HTTP；stdio 需代理）、Python 工具/函数、管理员管理 | 仅工具调用 API，需另配客户端 |
| 记忆/文档 | 本地记忆 + 多知识库关键词/混合检索带引用，有上限；Windows 上 DPAPI 加密落盘 | 文档对话（本地 RAG） | 知识库、混合检索、多种向量库 | 无 |
| 桌面操作 | 可选开启、先模拟、逐次批准、目标受限（Windows） | 不是桌面自动化工具 | 不是桌面自动化工具 | 无 |
| 对外 API 服务 | 无 | 有（OpenAI/Anthropic 兼容） | 有（自有 API） | 有（自有 + OpenAI 兼容） |
| 打包版本 | Windows x64 便携 ZIP，**未签名**；其他平台源码运行 | Windows/macOS/Linux 安装包 | Docker / pip | Windows/macOS/Linux |
| 界面语言 | English / 简体中文 / 日本語 | 以英文为主 | 多种语言 | 英文 |

想要模型浏览器与引擎一体的选 LM Studio；多人浏览器访问与共享知识库选 Open WebUI；只要引擎选 Ollama CLI。已经在用 Ollama、想要小而可审计、逐次批准的桌面客户端加本地记忆，才适合 LocalAgent——同时接受它的局限：单用户、仅 Ollama、无 API 服务、Windows 上 DPAPI 加密落盘（其他平台明文）、Windows 版未签名、桌面操作仍是预览。

## 权限与隐私

客户端连接 `127.0.0.1:11434`。无法连接时请启动 Ollama 或运行 `ollama serve` 后刷新。回环接口没有身份验证。每次发送前都会核对 Ollama 报告的本地模型列表，本机其他进程仍可能冒充服务。升级前请妥善备份 `~/.localagent-desktop/` 目录（Windows 上 DPAPI 加密落盘，其他平台为明文 JSON）。旧的明文/v1 配置文件在启动时、每个文件首次加载时迁移（重新加密为带 purpose 绑定的 v2 信封）。purpose 绑定只能防止信封被移植到不同文件名下使用：它不能防止同名旧信封的回滚/重放、降级为旧格式，或同用户进程解密后篡改再重新加密，也没有单调计数器来检测这些情况。包括 `chat.json` 在内，每个 JSON 文件上限为 32 MiB。保存失败时保留旧文件。历史损坏或超限时请离线修复后重启。删除会话也会删除与该会话关联的记忆。跨文件写入可能中断，备份仍会保留。

手动读取文件最多将 64 KiB 的 UTF-8 文本插入草稿，发送前请检查。模型请求计算默认关闭，需要支持工具的模型，每条算式都需确认。拒绝后模型收到拒绝提示。MCP 程序拥有当前用户的权限。`mcp.json` 中的参数和环境变量值在 Windows 上经 DPAPI 加密保存（其他平台为明文），启动时以明文传给服务器，审批窗口的遮盖可能遗漏敏感信息。

## 测试与 Windows 打包

先运行测试。设置环境变量 LOCALAGENT_TEST_MODEL 为已安装的模型名即可启用真实对话测试。最后两条命令在 Windows x64 上运行。GitHub Actions 会在 Linux 和 Windows 测试，Windows 构建成功后上传未签名的 onedir ZIP。Ollama 和模型需要单独安装。

```sh
python -m unittest discover -s . -p 'test_*.py'
python -m pip install "pyinstaller==6.20.0"
python build.py
```

`dist/LocalAgent-Windows-x64.zip` · [MIT](LICENSE)

## 本地智能体功能

- **长期记忆（本地）**：默认按简单规则识别部分事实和偏好，也可用「记住…」明确保存，后续对话按相关性召回；记忆面板可搜索、修改、删除、置顶、设过期、清空或关闭，过期条目不召回。长对话保留用户发言摘录。清空记忆会保留聊天记录和文件向量。召回内容会发送给所选模型。
- **文件知识搜索**：多知识库增量索引文本/Markdown/代码/JSON、CSV、Word（.docx）、Excel（.xlsx）；PDF 仅文本层子集（无 OCR，加密/扫描版跳过并报告，页码为近似）。结果带引用定位，跳过隐藏条目与链接，每库有上限。只有选中并确认插入的片段才会加入草稿。
- **会话库与任务**：置顶/收藏/归档、全文搜索、编辑/重生成分支切换、导出 Markdown/TXT/JSON（预览+备份恢复）；工具轮次有任务引擎（时间线、暂停/继续、总时限、调用预算）与脱敏任务历史，隐私中心只显示大小/计数/开关。
- **模型中心**：目录收藏、真实生成指标（取不到不显示）、两个已安装本地模型并排对比、默认关的路由建议（先询问才切换）。无终端命令工具、无模型文件写入工具；OpenAI-compatible 仅预留未启用，云端模型仍被拒绝。
- **技能与计划**：内置总结/翻译/解释代码/写邮件技能，可保存自定义技能；消息以「计划」开头可请求步骤清单，只保存识别出的步骤。
- **混合检索（开发版，默认关闭）** 在「记忆」中按需确认下载 `nomic-embed-text`，再开启混合检索。查询时会把查询内容和未缓存的记忆或文件片段发给本地 Ollama `/api/embed`，即使尚未插入草稿。记忆按钮和文件面板显示检索方式。模型缺失、服务不可用或向量异常时回退至 TF-IDF。清理文件向量缓存失败时仍可返回关键词匹配。关闭记忆会停止向量索引，未开启混合检索时文件使用关键词搜索。向量缓存上限为 32 MiB、500 条记忆和 2,000 个文件片段。删除记忆同步清理对应向量，文件变更后请重建索引。
- **工具与计划** 工具默认关闭，每次调用都需授权，每条消息最多四轮，每轮四次。仅开计划、关工具时是手动清单，请勾选已核实的步骤；计划与工具同时开启时，先生成结构化计划并经你批准，再逐项审批执行工具，计划生成失败则本轮不执行工具、只作普通对话。文件草稿不自动写入记忆。长对话摘要为用户原文摘录。
- **联网及 MCP** 对话中需同时开启工具请求和对应开关。独立连接测试经确认后也可启动程序。搜索向 DuckDuckGo 或备用 Bing 发送查询。抓取仅支持经 DNS 校验和地址固定的公网 HTTPS，每次重定向均重新校验。测试或发现 MCP 工具需要确认启动本地 stdio 程序。程序可读文件、执行代码及联网，请只使用可信程序。

### Windows 桌面操作预览

在「桌面」中单独启用并打开工具请求。默认仅模拟，实机操作限 Windows。支持记事本、计算器、哔哩哔哩、YouTube、公共 HTTPS 网页、预设文件夹、按完整标题聚焦部分窗口及文本剪贴板。浏览器自行处理 DNS 和重定向。每个目标需确认，每个任务最多尝试十次。按 Esc 拒绝，点击停止或按住 F8 中断后续操作，已执行的动作无法撤销。最近 200 条操作记录可清空。记录失败时操作可能已执行，请先核实。修复日志并重启前，后续桌面操作会被阻止。

输入与点击仅限经校验的记事本编辑区，需手动保存。实验性视觉点击需自行安装本地 `llama3.2-vision`，截图与高亮点击分别确认。两次定位置信度均须至少 0.5，偏差超过 8 像素或画面改变将拒绝点击。桌面工具不提供任意命令执行。窗口标题和敏感信息检查可能漏判，请勿输入密码。配置在 Windows 上经 DPAPI 加密落盘、其他平台为明文 JSON，获准的剪贴板内容、工具参数与结果可能进入聊天记录。过滤无法识别全部秘密或恶意指令，请逐项检查。启动、输入、缩放、紧急停止、视觉及召回质量仍需 Windows 真机验证。

LocalAgent Desktop 采用 MIT 许可证，使用 LGPL-3.0 授权的 Qt/PySide6；全文与 Qt 库替换说明见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) 与 `licenses/`。
