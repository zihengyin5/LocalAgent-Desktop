STYLE = """
QWidget { background:#10141e; color:#e6ebf6; font-size:14px; }
QPushButton,QComboBox,QPlainTextEdit,QListWidget {background:#191f2d; border:1px solid #30394b;border-radius:9px;padding:9px;}
QPlainTextEdit {padding:16px; font-size:15px;selection-background-color:#475a91;}
QPushButton:hover,QListWidget::item:selected {background:#334363;}
QListWidget::item {padding:10px;border-radius:6px;}
QPushButton#primary {background:#87e5cc;color:#092921;font-weight:bold;padding:10px 26px;}
QPushButton:disabled,QPushButton#primary:disabled {color:#80889a;background:#232939;}
QLabel {color:#a9b6ce;}
QLabel#brand {font-size:22px;color:#89ecd4;font-weight:bold;}
QPlainTextEdit:focus,QComboBox:focus {border-color:#75cdb7;}
"""
WORDS = {
    "中文": "新建会话|删除会话|建议模型|输入消息，按 Ctrl+Enter 发送|允许模型请求计算|允许本次计算并向模型返回结果？|就绪|请等待当前操作完成|选择文本文件|算式|删除此会话及其本地记录？|你|助手|工具|正在处理…|请启动 Ollama 后重试|无法保存记录|确认|取消|历史记录损坏，已暂停保存|下载模型？|删除模型？|选择或输入模型|暂无消息|仅将文件内容加入草稿，发送前请检查。|历史记录",
    "English": "New chat|Delete chat|Suggested model|Message · Ctrl+Enter to send|Allow calculator requests|Calculate once and return the result to the model?|Ready|Wait for the current operation|Choose a text file|Expression|Delete this conversation and its local history?|You|Assistant|Tool|Working…|Start Ollama and retry|Could not save history|Confirm|Cancel|Invalid history. Saving disabled|Download model?|Delete model?|Choose or enter a model|No messages yet|File text goes into the draft. Review before sending.|History",
    "日本語": "新しい会話|会話を削除|推奨モデル|メッセージを入力して Ctrl+Enter で送信|計算リクエストを許可|今回だけ計算して結果をモデルに返しますか？|準備完了|処理が終わるまでお待ちください|テキストファイルを選択|数式|この会話とローカル履歴を削除しますか？|あなた|アシスタント|ツール|処理中…|Ollama を起動して再試行してください|履歴を保存できません|確認|キャンセル|履歴が破損したため保存を停止しました|モデルを取得しますか？|モデルを削除しますか？|モデルを選択または入力|まだメッセージがありません|ファイルは下書きに追加されます。送信前に確認してください。|履歴",
}

EXTRA = {
    "中文": "检测中|已连接|未连接|安装指南|检查连接|取消下载|重试下载|已取消下载|下载完成|请从官网安装并启动 Ollama，或运行 ollama serve。返回后点击「检查连接」。打开官方下载页？|当前分层进度|使用推荐模型|可用内存很低，请先释放内存。|停止生成|已停止生成|[生成中断]",
    "English": "Checking|Connected|Offline|Setup guide|Check again|Cancel download|Retry download|Download cancelled|Download complete|Install and launch Ollama or run ollama serve. Then click Check again. Open the official download page?|Current layer|Use suggestion|Very little available memory. Free memory first.|Stop|Generation stopped|[Generation interrupted]",
    "日本語": "確認中|接続済み|未接続|導入ガイド|再確認|取得を中止|再試行|取得を中止しました|取得完了|Ollama をインストールして起動するか ollama serve を実行し、再確認を押してください。公式サイトを開きますか？|現在のレイヤー|推奨モデルを使う|空きメモリが不足しています。|生成を停止|生成を停止しました|[生成が中断されました]",
}
STYLE += """
QTextBrowser {background:#141b29; border:1px solid #293348; border-radius:14px; padding: 12px 20px; font-size:16px; selection-background-color:#415985;}
QLabel#metric {background:#192334; padding:10px; border-radius:8px; color:#c6d9f5; font-weight:600;}
QLabel#connected {color:#81dfc8; font-weight:bold;}
QLabel#offline {color:#efbf80;}
QProgressBar {background:#263247;border:0;border-radius:5px;text-align:center;color:white;}
QProgressBar::chunk {background:#32796f;border-radius:5px;}
QPushButton#suggest {color:#9ce1d9; background:transparent;border:0;text-align:left;padding:4px;}
QListWidget {background:#111824;border:0;}
"""
