THEME = {
    "window": "#10141e", "surface": "#191f2d", "chat": "#141b29",
    "text": "#e6ebf6", "muted": "#a9b6ce", "accent": "#87e5cc",
    "accent_hover": "#a1f1dc", "accent_pressed": "#65c9b0",
    "border": "#465670", "border_strong": "#7286a8",
    "hover": "#2c3a52", "pressed": "#202c40", "selected": "#293e54",
    "disabled_bg": "#232939", "disabled_text": "#99a6ba",
    "warning": "#efbf80", "error": "#ff9b9b", "success": "#81dfc8",
    "busy": "#a9c8ff", "code_bg": "#0b1020", "code_text": "#dde6ff",
    "user": "#81dfc8", "assistant": "#abbcff", "tool": "#efbf80",
    "danger": "#f1a6aa", "danger_bg": "#42252f", "danger_border": "#ad5965",
}

STYLE = """
QWidget { background:%(window)s; color:%(text)s; font-size:14px; }
QPushButton,QComboBox,QPlainTextEdit,QListWidget {background:%(surface)s; border:1px solid %(border)s;border-radius:9px;padding:9px;}
QComboBox,QPlainTextEdit {border-color:%(border_strong)s;}
QPlainTextEdit {padding:10px 14px; font-size:15px;selection-color:#ffffff;selection-background-color:#475a91;}
QPushButton:enabled:hover {background:%(hover)s;border-color:#607899;}
QPushButton:enabled:pressed {background:%(pressed)s;}
QPushButton:focus,QComboBox:focus,QPlainTextEdit:focus,QListWidget:focus {border:1px solid %(accent)s;}
QListWidget {border:1px solid transparent;}
QListWidget::item {padding:10px;border-radius:6px;border-left:3px solid transparent;}
QListWidget::item:selected {background:%(selected)s;color:#f3f8ff;border-left:3px solid %(accent)s;}
QListWidget::item:hover:!selected {background:#1d2a3e;}
QPushButton#primary {background:%(accent)s;color:#092921;font-weight:bold;padding:10px 26px;}
QPushButton#primary:enabled:hover {background:%(accent_hover)s;}
QPushButton#primary:enabled:pressed {background:%(accent_pressed)s;}
QPushButton:disabled,QPushButton#primary:disabled {color:%(disabled_text)s;background:%(disabled_bg)s;}
QPushButton[danger="true"]:enabled {color:%(danger)s;}
QPushButton[danger="true"]:enabled:hover {background:%(danger_bg)s;border-color:%(danger_border)s;color:#ffd1d4;}
QLabel {color:%(muted)s;}
QLabel#brand {font-size:22px;color:#89ecd4;font-weight:bold;}
QLabel#sectionTitle {font-size:13px;color:%(muted)s;font-weight:bold;}
QLabel#status {font-size:13px;color:%(muted)s;}
QLabel#status[level="busy"] {color:%(busy)s;}
QLabel#status[level="success"] {color:%(success)s;}
QLabel#status[level="warning"] {color:%(warning)s;}
QLabel#status[level="error"] {color:%(error)s;}
QCheckBox::indicator {width:16px;height:16px;border:1px solid %(border_strong)s;border-radius:4px;background:%(surface)s;}
QCheckBox::indicator:checked {background:%(accent)s;}
QSplitter::handle {background:%(border)s;width:2px;}
""" % THEME
WORDS = {
    "中文": "新建会话|删除会话|建议模型|输入消息，按 Ctrl+Enter 发送|允许模型请求计算|允许本次计算并向模型返回结果？|就绪|请等待当前操作完成|选择文本文件|算式|删除此会话及其本地记录？|你|助手|工具|正在处理…|请启动 Ollama 后重试|无法保存记录|确认|取消|历史记录损坏，已暂停保存|下载模型？|删除模型？|选择或输入模型|暂无消息|仅将文件内容加入草稿，发送前请检查。|历史记录",
    "English": "New chat|Delete chat|Suggested model|Message · Ctrl+Enter to send|Allow calculator requests|Calculate once and return the result to the model?|Ready|Wait for the current operation|Choose a text file|Expression|Delete this conversation and its local history?|You|Assistant|Tool|Working…|Start Ollama and retry|Could not save history|Confirm|Cancel|Invalid history. Saving disabled|Download model?|Delete model?|Choose or enter a model|No messages yet|File text goes into the draft. Review before sending.|History",
    "日本語": "新しい会話|会話を削除|推奨モデル|メッセージを入力して Ctrl+Enter で送信|計算リクエストを許可|今回だけ計算して結果をモデルに返しますか？|準備完了|処理が終わるまでお待ちください|テキストファイルを選択|数式|この会話とローカル履歴を削除しますか？|あなた|アシスタント|ツール|処理中…|Ollama を起動して再試行してください|履歴を保存できません|確認|キャンセル|履歴が破損したため保存を停止しました|モデルを取得しますか？|モデルを削除しますか？|モデルを選択または入力|まだメッセージがありません|ファイルは下書きに追加されます。送信前に確認してください。|履歴",
}

EXTRA = {
    "中文": "检测中|已连接|未连接|自动安装 Ollama|检查连接|取消下载|重试下载|已取消下载|下载完成|请从官网安装并启动 Ollama，或运行 ollama serve。返回后点击「检查连接」。打开官方下载页？|当前分层进度|使用推荐模型|可用内存很低，请先释放内存。|停止生成|已停止生成|[生成中断]|重试|显示/隐藏侧栏|模型管理|正在连接本地 Ollama 服务…|尚未连接 Ollama，请启动服务并点击「检查连接」|尚未安装模型，请选择推荐模型并点击「下载模型」|开始新对话，输入消息并按 Ctrl+Enter 发送|正在取消…",
    "English": "Checking|Connected|Offline|Install Ollama|Check again|Cancel download|Retry download|Download cancelled|Download complete|Install and launch Ollama or run ollama serve. Then click Check again. Open the official download page?|Current layer|Use suggestion|Very little available memory. Free memory first.|Stop|Generation stopped|[Generation interrupted]|Retry|Toggle sidebar|Models|Connecting to local Ollama…|Ollama is not connected. Start it, then click Check again|No model installed yet. Pick the suggested model and click Pull model|Start a new chat: type a message and press Ctrl+Enter|Cancelling…",
    "日本語": "確認中|接続済み|未接続|Ollama を導入|再確認|取得を中止|再試行|取得を中止しました|取得完了|Ollama をインストールして起動するか ollama serve を実行し、再確認を押してください。公式サイトを開きますか？|現在のレイヤー|推奨モデルを使う|空きメモリが不足しています。|生成を停止|生成を停止しました|[生成が中断されました]|再試行|サイドバー表示切替|モデル管理|ローカル Ollama に接続中…|Ollama 未接続です。起動して「再確認」を押してください|モデル未取得です。推奨モデルを選んで「モデル取得」を押してください|新しい会話を始めましょう。Ctrl+Enter で送信|中止しています…",
}
STYLE += """
QTextBrowser {background:%(chat)s; border:1px solid #293348; border-radius:14px; padding: 12px 20px; font-size:16px; selection-color:#ffffff; selection-background-color:#415985;}
QLabel#metric {background:transparent; padding:3px 8px; font-size:13px; color:%(muted)s; font-weight:600;}
QLabel#connected {color:%(success)s; font-weight:bold;}
QLabel#offline {color:%(warning)s;}
QProgressBar {background:#263247;border:0;border-radius:6px;min-height:20px;font-size:13px;text-align:center;color:white;}
QProgressBar::chunk {background:#32796f;border-radius:6px;}
QPushButton#suggest {color:#9ce1d9; background:transparent;border:0;text-align:left;padding:4px;}
QPushButton#suggest:enabled:hover {background:#203b3c;color:#b4f4e6;}
QPushButton#suggest:disabled {color:#929fb3;background:transparent;}
QListWidget {background:#111824;}
""" % THEME

# First-run integrated setup (bootstrap.py).  Order: prompt, checking,
# downloading installer, verifying signature, installing, starting engine,
# downloading model, done, failed, cancelled.
SETUP = {
    "中文": "首次设置：LocalAgent 需要本地引擎 Ollama 才能运行模型。确认后将自动检测，未安装则从官网下载安装（约 2 GB），并在没有模型时下载 qwen2.5:7b（约 4.7 GB）。全程可取消，之后不再自动提示。开始设置？|正在检测 Ollama…|正在下载 Ollama 安装包…|正在验证安装包签名…|正在安装 Ollama…|正在启动 Ollama…|正在下载模型|设置完成，可以开始聊天了|自动设置失败，可点「自动安装 Ollama」重试或手动安装|已取消自动设置",
    "English": "First-time setup: LocalAgent needs the local Ollama engine to run models. On confirm it checks for Ollama, downloads and installs it from the official site if missing (about 2 GB), and downloads qwen2.5:7b (about 4.7 GB) if no model is installed. You can cancel anytime; this prompt will not repeat. Start setup?|Checking for Ollama…|Downloading the Ollama installer…|Verifying the installer signature…|Installing Ollama…|Starting Ollama…|Downloading model|Setup complete — ready to chat|Automatic setup failed. Retry with the Install Ollama button or install manually|Automatic setup cancelled",
    "日本語": "初回セットアップ：LocalAgent にはローカルエンジン Ollama が必要です。確認すると自動で検出し、未導入なら公式サイトからダウンロードしてインストールし（約2GB）、モデルがなければ qwen2.5:7b（約4.7GB）を取得します。いつでも中止でき、この案内は繰り返されません。開始しますか？|Ollama を確認中…|Ollama インストーラーをダウンロード中…|署名を検証中…|Ollama をインストール中…|Ollama を起動中…|モデルをダウンロード中|セットアップ完了。チャットできます|自動セットアップに失敗しました。「Ollama を導入」から再試行するか手動で導入してください|自動セットアップを中止しました",
}
