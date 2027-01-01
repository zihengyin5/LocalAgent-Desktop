from design import FONTS, RADIUS, SPACE, THEME, TYPE

STYLE = """
QWidget {color:%(text)s; font-family:%(fonts)s; font-size:%(body)dpx;}
QMainWindow,QWidget#workspace,QLabel,QCheckBox,QSplitter {background:transparent;}
QDialog,QMessageBox,QMenu,QComboBox QAbstractItemView,QToolTip {
    background:%(surface)s;color:%(text)s;selection-background-color:%(selected)s;selection-color:%(text)s;}
QDialog#glassPanel,QWidget#glassBackdrop {background:transparent;}
QToolTip {padding:5px;border:1px solid %(border)s;}
QSlider::groove:horizontal {height:6px;border-radius:3px;background:%(field)s;border:1px solid %(edge)s;}
QSlider::sub-page:horizontal {border-radius:3px;background:rgba(129,230,207,120);}
QSlider::handle:horizontal {width:20px;height:20px;margin:-8px 0;border-radius:10px;
    background:%(accent)s;border:1px solid %(rim)s;}
QSlider::handle:horizontal:hover {background:%(accent_hover)s;}
QSlider:focus {border:1px solid %(accent)s;border-radius:%(item_radius)dpx;}
QMenu::item:selected {background:%(selected)s;}
QWidget#sidebar,QFrame#composer,QFrame#usage,QTextBrowser {
    background:%(sheet)s;border:1px solid %(edge)s;border-top-color:%(rim)s;border-radius:%(sheet_radius)dpx;}
QFrame#usage {background:%(control)s;border-radius:%(card)dpx;}
QFrame#composer {background:%(panel)s;}
QTextBrowser {padding:%(md)dpx %(xl)dpx;font-size:%(reading)dpx;}
QTextBrowser,QPlainTextEdit,QLineEdit {selection-color:%(text)s;selection-background-color:%(selection)s;placeholder-text-color:%(muted)s;}
QPlainTextEdit,QLineEdit {background:%(field)s;border:1px solid %(edge)s;
    border-radius:%(control_radius)dpx;padding:%(sm)dpx %(md)dpx;}
QPlainTextEdit#draft {background:transparent;border-color:transparent;font-size:%(reading)dpx;}
QLineEdit#historyFilter {padding:2px 8px;font-size:%(label)dpx;}
QPushButton,QComboBox {background:%(control)s;border:1px solid %(edge)s;
    border-top-color:%(rim)s;border-radius:%(control_radius)dpx;min-height:34px;padding:0 %(md)dpx;}
QComboBox {padding:0 30px 0 12px;selection-background-color:%(selected)s;selection-color:%(text)s;}
QComboBox::down-arrow {image:none;}
QComboBox QLineEdit {background:transparent; border:0;padding:0;}
QComboBox::drop-down {width:30px;border:none;background:transparent;}
QPushButton:enabled:hover,QComboBox:enabled:hover {background:%(hover)s;border-color:%(border_strong)s;}
QPushButton:enabled:pressed {background:%(pressed)s;}
QListWidget {background:transparent;border:1px solid transparent;border-radius:%(control_radius)dpx;outline:none;}
QListWidget#steps::indicator {width:14px;height:14px;border-radius:4px;border:1px solid %(border_strong)s;background:%(field)s;}
QListWidget#steps::indicator:checked {background:%(accent)s;border:2px solid %(ink)s;}
QDialog QListWidget,QListWidget#steps {background:qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 %(list_top)s,stop:1 %(list_bottom)s);border-color:%(edge)s;border-top-color:%(rim)s;border-radius:%(card)dpx;padding:5px;}
QListWidget#catalogList::item {padding:0;margin:0;background:transparent;border:0;}
QListWidget#catalogList::item:selected,QListWidget#catalogList::item:hover {background:transparent;color:%(text)s;}
QComboBox QAbstractItemView {border:1px solid %(border)s;border-radius:%(control_radius)dpx;padding:5px;outline:none;}
QComboBox QAbstractItemView::item {min-height:30px;padding:%(xs)dpx 9px;border-radius:%(item_radius)dpx;}
QComboBox QAbstractItemView::item:selected {background:%(selected)s;color:%(text)s;}
QComboBox QAbstractItemView::item:hover:!selected {background:%(hover)s;}
QListWidget::item {padding:%(sm)dpx 6px;border-radius:%(item_radius)dpx;margin-bottom:2px;}
QListWidget::item:selected {background:%(selected)s;color:%(text)s;}
QListWidget::item:hover:!selected {background:%(hover)s;}
QPushButton#newChat {background:rgba(115,236,205,32);color:%(accent_hover)s;border-color:rgba(142,234,206,80);font-weight:600;}
QPushButton#newChat:hover {background:rgba(115,236,205,58);}
QPushButton#nav,QPushButton#copy {background:transparent;border-color:transparent;text-align:left;}
QPushButton#nav:hover,QPushButton#copy:hover {background:%(hover)s;}
QPushButton#copy {font-size:%(label)dpx;min-height:26px;color:%(muted)s;}
QPushButton#compactBtn {padding:0 9px;font-size:%(label)dpx;}
QPushButton#primary {background:%(accent)s;color:%(ink)s;font-weight:bold;padding:0 20px;min-height:36px;}
QPushButton#primary:enabled:hover {background:%(accent_hover)s;}
QPushButton#primary:enabled:pressed {background:%(accent_pressed)s;}
QPushButton:disabled,QPushButton#primary:disabled {color:%(disabled_text)s;background:%(control)s;}
QPushButton[danger="true"]:enabled {color:%(danger)s;}
QPushButton[danger="true"]:enabled:hover {background:%(danger_bg)s;border-color:%(danger_border)s;}
QLabel#brand {font-size:%(brand)dpx;font-weight:700;}
QLabel#sectionTitle {font-size:%(label)dpx;color:%(muted)s;font-weight:600;padding:8px 7px 0;}
QLabel#panelTitle {font-size:%(heading)dpx;font-weight:600;}
QLabel#notice {color:%(muted)s;}
QLabel#notice[level="error"] {color:%(error)s;font-weight:600;}
QLabel#notice[level="warning"] {color:%(warning)s;}
QLabel#status {font-size:%(label)dpx;color:%(muted)s;padding:3px 8px;}
QLabel#status[level="busy"] {color:%(busy)s;}
QLabel#status[level="success"] {color:%(success)s;}
QLabel#status[level="warning"] {color:%(warning)s;}
QLabel#status[level="error"] {color:%(error)s;}
QCheckBox {spacing:6px;font-size:%(label)dpx;border:1px solid transparent;padding:3px;border-radius:%(item_radius)dpx;}
QCheckBox:disabled {color:%(disabled_text)s;}
QCheckBox::indicator {width:28px;height:16px;border:none;background:transparent;}
QSplitter::handle {background:transparent;width:4px;}
QLabel#metric {font-size:%(reading)dpx;font-weight:600;}
QLabel#unit {font-size:%(small)dpx;color:%(muted)s;font-weight:600;}
QLabel#connected,QLabel#offline {background:%(field)s;border-radius:%(control_radius)dpx;padding:%(sm)dpx;font-size:%(label)dpx;}
QLabel#connected {color:%(success)s;font-weight:600;}
QLabel#offline {color:%(warning)s;}
QProgressBar {background:%(pressed)s;border:0;border-radius:5px;min-height:18px;font-size:%(label)dpx;text-align:center;color:%(text)s;}
QProgressBar::chunk {background:#28665e;border-radius:5px;}
QProgressBar#planBar {min-height:4px;border-radius:2px;}
QProgressBar#planBar::chunk {background:%(accent)s;border-radius:2px;}
QPushButton#suggest {color:%(accent_hover)s;background:%(sheet)s;padding:0 12px;font-size:%(label)dpx;border-radius:%(card)dpx;min-height:58px;}
QPushButton#suggest:enabled:hover {background:%(hover)s;}
QPushButton#suggest:disabled {color:%(warning)s;}
QScrollBar:vertical {width:8px;background:transparent;margin:4px 1px;}
QScrollBar:horizontal {height:8px;background:transparent;margin:1px 4px;}
QScrollBar::handle {background:%(scroll_handle)s;border-radius:4px;min-height:34px;min-width:34px;}
QScrollBar::handle:pressed {background:%(accent)s;}
QScrollBar::handle:hover {background:%(muted)s;}
QScrollBar::add-line,QScrollBar::sub-line {height:0;width:0;}
QScrollBar::add-page,QScrollBar::sub-page {background:transparent;}
QPushButton:focus,QComboBox:focus,QPlainTextEdit:focus,QLineEdit:focus,QListWidget:focus,
QCheckBox:focus,QTextBrowser:focus,QPushButton#nav:focus,QPushButton#copy:focus,QPlainTextEdit#draft:focus,
QPushButton#suggest:focus,QPushButton#newChat:focus {border:1px solid %(accent)s;}
QPushButton#primary:focus {border:2px solid %(text)s;}
""" % dict(THEME, **TYPE, **SPACE, fonts=FONTS, sheet_radius=RADIUS["sheet"],
           card=RADIUS["card"], control_radius=RADIUS["control"],
           item_radius=RADIUS["item"])

COMPACT_STYLE = """
QComboBox {padding:0 20px 0 8px;}
QPushButton,QPushButton#compactBtn,QPushButton#primary {padding:0 6px;}
QPushButton#suggest {padding:0 6px;font-size:%(small)dpx;}
QLabel#metric {font-size:%(label)dpx;}
QCheckBox {spacing:3px;padding:1px;}
""" % TYPE

SEND_HINT = {
    "中文": "Enter 发送，Shift+Enter 换行",
    "English": "Enter to send, Shift+Enter for a new line",
    "日本語": "Enter で送信、Shift+Enter で改行",
}

WORDS = {
    "中文": f"新建会话|删除会话|建议模型|输入消息 · {SEND_HINT['中文']}|允许模型请求工具|允许本次计算并向模型返回结果？|就绪|请等待当前操作完成|选择文本文件|算式|删除此会话及源自此会话的记忆？|你|助手|工具|正在处理…|请启动 Ollama 后重试|无法保存记录|确认|取消|无法读取历史记录，请检查文件、权限和 32 MiB 上限。已暂停保存|下载模型？|删除模型？|选择或输入模型|暂无消息|仅将文件内容加入草稿，发送前请检查。|历史记录",
    "English": f"New chat|Delete chat|Suggested model|Message · {SEND_HINT['English']}|Allow tool requests|Calculate once and return the result to the model?|Ready|Wait for the current operation|Choose a text file|Expression|Delete this conversation and the memories saved from it?|You|Assistant|Tool|Working…|Start Ollama and retry|Could not save history|Confirm|Cancel|History unavailable. Check the file, permissions and 32 MiB limit. Saving disabled|Download model?|Delete model?|Choose or enter a model|No messages yet|File text goes into the draft. Review before sending.|History",
    "日本語": f"新しい会話|会話を削除|推奨モデル|メッセージを入力 · {SEND_HINT['日本語']}|ツールリクエストを許可|今回だけ計算して結果をモデルに返しますか？|準備完了|処理が終わるまでお待ちください|テキストファイルを選択|数式|この会話と、この会話から保存したメモリを削除しますか？|あなた|アシスタント|ツール|処理中…|Ollama を起動して再試行してください|履歴を保存できません|確認|キャンセル|履歴を読み込めません。ファイル、権限、32 MiB 制限を確認してください。保存を停止しました|モデルを取得しますか？|モデルを削除しますか？|モデルを選択または入力|まだメッセージがありません|ファイルは下書きに追加されます。送信前に確認してください。|履歴",
}

EXTRA = {
    "中文": f"检测中|已连接|未连接|安装 Ollama|检查连接|取消下载|重试下载|已取消下载|下载完成|请从官网安装并启动 Ollama，或运行 ollama serve。返回后点击「检查连接」。打开官方下载页？|当前分层进度|使用推荐模型|可用内存很低，请先释放内存。|停止生成|已停止生成|[生成中断]|重试|显示/隐藏侧栏|模型管理|正在连接本地 Ollama 服务…|尚未连接 Ollama，请启动服务并点击「检查连接」|尚未安装模型，请选择推荐模型并点击「下载模型」|开始新对话 · {SEND_HINT['中文']}|正在取消…",
    "English": f"Checking|Connected|Offline|Install Ollama|Check again|Cancel download|Retry download|Download cancelled|Download complete|Install and launch Ollama or run ollama serve. Then click Check again. Open the official download page?|Current layer|Use suggestion|Very little available memory. Free memory first.|Stop|Generation stopped|[Generation interrupted]|Retry|Toggle sidebar|Models|Connecting to local Ollama…|Ollama is not connected. Start it, then click Check again|No model installed yet. Pick the suggested model and click Pull model|Start a new chat · {SEND_HINT['English']}|Cancelling…",
    "日本語": f"確認中|接続済み|未接続|Ollama を導入|再確認|取得を中止|再試行|取得を中止しました|取得完了|Ollama をインストールして起動するか ollama serve を実行し、再確認を押してください。公式サイトを開きますか？|現在のレイヤー|推奨モデルを使う|空きメモリが不足しています。|生成を停止|生成を停止しました|[生成が中断されました]|再試行|サイドバー表示切替|モデル管理|ローカル Ollama に接続中…|Ollama 未接続です。起動して「再確認」を押してください|モデル未取得です。推奨モデルを選んで「モデル取得」を押してください|新しい会話を始めましょう。{SEND_HINT['日本語']}|中止しています…",
}
# First-run integrated setup (bootstrap.py).  Order: prompt, checking,
# downloading installer, verifying signature, installing, starting engine,
# downloading model, done, failed, cancelled.
SETUP = {
    "中文": "首次设置：LocalAgent 需要本地引擎 Ollama 才能运行模型。确认后将自动检测，未安装则从官网下载安装（约 2 GB），并在没有本地聊天模型时下载 qwen2.5:7b（约 4.7 GB）。可以请求取消，已完成的更改会保留。开始设置？|正在检测 Ollama…|正在下载 Ollama 安装包…|正在验证 Ollama 签名…|正在安装 Ollama…|正在启动 Ollama…|正在下载模型|设置完成，可以开始聊天了|自动设置失败，可点「安装 Ollama」重试或手动安装|已取消自动设置",
    "English": "First-time setup: LocalAgent needs the local Ollama engine to run models. On confirm it checks for Ollama, downloads and installs it from the official site if missing (about 2 GB), and downloads qwen2.5:7b (about 4.7 GB) if no local chat model is installed. You can request cancellation. Completed changes remain. Start setup?|Checking for Ollama…|Downloading the Ollama installer…|Verifying the Ollama signature…|Installing Ollama…|Starting Ollama…|Downloading model|Setup complete — ready to chat|Automatic setup failed. Retry with the Install Ollama button or install manually|Automatic setup cancelled",
    "日本語": "初回セットアップ：LocalAgent にはローカルエンジン Ollama が必要です。確認すると自動で検出し、未導入なら公式サイトからダウンロードしてインストールし（約2GB）、ローカルチャットモデルがなければ qwen2.5:7b（約4.7GB）を取得します。中止を要求できます。完了した変更は残ります。開始しますか？|Ollama を確認中…|Ollama インストーラーをダウンロード中…|署名を検証中…|Ollama をインストール中…|Ollama を起動中…|モデルをダウンロード中|セットアップ完了。チャットできます|自動セットアップに失敗しました。「Ollama を導入」から再試行するか手動で導入してください|自動セットアップを中止しました",
}
