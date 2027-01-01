"""Local agent controls. All folder work starts with an explicit dialog action."""
import threading
import sys
import time
import core
import embeddings
import model_center
import model_client
import privacy
from PySide6.QtGui import QPixmap
from PySide6.QtCore import QEasingCurve, Qt, QThread, QTimer, QSignalBlocker, Signal
from PySide6.QtWidgets import (
    QDialog, QFileDialog, QHBoxLayout, QInputDialog, QLabel, QLineEdit,
    QListWidgetItem, QPlainTextEdit, QSlider, QVBoxLayout,
)
from glass_widgets import (
    GlassBackdrop, GlassCheckBox, GlassButton as QPushButton, GlassComboBox,
    MODEL_CARD_ROLE, ModelCardDelegate, SmoothListWidget,
)
from design import GLASS_OPACITY, MOTION, PANEL_SIZE, SPACE, clamp_glass_opacity, motion_enabled
from PySide6.QtCore import QPropertyAnimation
from knowledge import DEFAULT_LIBRARY_NAME, KnowledgeIndex, format_citation
from memory import expired, normalize, parse_time, pinned

LABELS = {
    "tools_short": ("Tools", "工具", "ツール"),
    "web_short": ("Web", "联网", "Web"),
    "copy_selection": ("Copy selection", "复制所选内容", "選択範囲をコピー"),
    "copy_reply": ("Copy reply", "复制回答", "回答をコピー"),
    "no_memory": ("No saved memories", "暂无记忆", "保存された記憶はありません"),
    "no_servers": ("No configured servers", "尚未配置服务器", "サーバー未設定"),
    "disable_server": ("Disable", "禁用", "無効にする"),
    "enable_server": ("Enable", "启用", "有効にする"),
    "limit": ("10 attempts per task", "每个任务最多 10 次尝试", "タスクごとに最大10回"),
    "local_only": ("Cloud models are not supported", "不支持云端模型", "クラウドモデルは使用できません"),
    "local_model": ("Choose an installed local model", "请选择已安装的本地模型", "インストール済みのローカルモデルを選んでください"),
    "semantic": ("Hybrid recall · memory and files", "混合检索 · 记忆与文件", "ハイブリッド検索 · 記憶とファイル"),
    "pull_embed": ("Pull embedding model", "下载向量模型", "埋め込みモデル取得"),
    "desktop": ("Desktop", "桌面", "デスクトップ"),
    "control": ("Allow desktop tools · F8 stops on Windows", "允许桌面工具 · Windows 按 F8 停止", "操作を許可 · Windows では F8 で停止"),
    "dry": ("Dry run only", "仅模拟", "シミュレーションのみ"),
    "actions": ("Desktop actions", "桌面操作记录", "操作履歴"),
    "start_servers": ("Start these trusted programs with your user permissions for tool discovery?",
                      "允许以下受信任的程序以你的权限启动并发现工具？",
                      "ツール検出のため、以下の信頼するプログラムをユーザー権限で起動しますか？"),
    "memory": ("Memory", "记忆", "メモリ"),
    "enable": ("Save and use memories in chats", "保存并在对话中使用记忆", "会話の記憶を保存して使用"),
    "remembered": ("Saved to local memory", "已保存到本地记忆", "ローカルに記憶しました"),
    "disabled": ("Memory is off", "记忆已关闭", "メモリは無効です"),
    "filter": ("Filter memories", "筛选记忆", "記憶を絞り込む"),
    "fact": ("Fact", "事实", "事実"),
    "preference": ("Preference", "偏好", "好み"),
    "summary": ("Summary", "摘要", "要約"),
    "save": ("Save", "保存", "保存"),
    "delete": ("Delete", "删除", "削除"),
    "clear": ("Clear all", "全部清除", "すべて消去"),
    "confirm_clear": ("Permanently clear all memories?", "永久清除全部记忆？", "記憶をすべて削除しますか？"),
    "files": ("Search my files", "搜索我的文件", "ファイル検索"),
    "folder": ("Choose folder", "选择文件夹", "フォルダー選択"),
    "rebuild": ("Rebuild index", "重建索引", "索引を再作成"),
    "count": ("Indexed files", "已索引文件数", "索引済みファイル数"),
    "limited": ("Index limit reached", "已达到索引上限", "索引の上限に達しました"),
    "query": ("Keywords", "关键词", "キーワード"),
    "search": ("Search", "搜索", "検索"),
    "none": ("No results", "无搜索结果", "該当なし"),
    "kb_cancelled": ("Indexing/search cancelled; previous index kept",
                     "已取消索引/搜索，保留原索引",
                     "索引/検索を中止しました。以前の索引を保持します"),
    "kb_skipped": ("{n} indexed file(s) could not be read and were skipped",
                   "{n} 个已索引文件无法读取，已跳过",
                   "読み取れない索引済みファイル {n} 件をスキップしました"),
    "saving_history": ("Saving history…", "正在保存记录…",
                       "履歴を保存しています…"),
    "attachment_truncated": ("File is larger than 64 KiB; only the first 64 KiB was added to the draft",
                             "文件超过 64 KiB，仅将前 64 KiB 加入草稿",
                             "ファイルが 64 KiB を超えるため、先頭 64 KiB のみ下書きに追加しました"),
    "insert": ("Insert snippet into draft", "将片段插入草稿", "抜粋を下書きに追加"),
    "skill": ("No skill", "不使用技能", "スキルなし"),
    "summarize": ("Summarize", "总结", "要約する"),
    "translate": ("Translate", "翻译", "翻訳する"),
    "explain": ("Explain code", "解释代码", "コード解説"),
    "email": ("Draft email", "撰写邮件", "メール作成"),
    "add_skill": ("Add skill", "添加技能", "スキルを追加"),
    "name": ("Skill name", "技能名称", "スキル名"),
    "prompt": ("System prompt", "系统提示词", "システムプロンプト"),
    "plan": ("Plan", "计划", "計画"),
    "no_steps": ("No numbered steps found", "未找到编号步骤", "番号付きの手順がありません"),
    "plan_invalid": ("Plan unavailable; executing directly",
                     "计划生成失败，已直接执行",
                     "計画を作成できなかったため直接実行します"),
    "failed": ("Local data error", "本地数据错误", "ローカルデータエラー"),
    "web": ("Allow web search/fetch", "允许联网搜索/抓取", "Web検索・取得を許可"),
    "mcp": ("MCP servers", "MCP 服务器", "MCP サーバー"),
    "mcp_on": ("Enable MCP tools", "启用 MCP 工具", "MCP ツールを有効化"),
    "server_name": ("Server name", "服务器名称", "サーバー名"),
    "command": ("Command (no shell)", "命令（不经 shell）", "コマンド（シェル不使用）"),
    "args": ("Args, one per line", "参数，每行一个", "引数（1行に1つ）"),
    "add_server": ("Add server", "添加服务器", "サーバー追加"),
    "test_server": ("Test connection", "测试连接", "接続テスト"),
    "approve_tool": ("Allow this tool call?", "允许本次工具调用？", "このツール呼び出しを許可しますか？"),
    "thinking": ("Thinking", "思考中", "考え中"),
    "tool_rounds": ("Tool round limit reached", "已达到工具轮次上限", "ツール回数の上限に達しました"),
    "tools_unsupported": ("This model does not support tools; answered without web/tools. Pick a tool-capable model such as qwen2.5:7b for web search.",
                          "当前模型不支持工具，已不联网直接回答。要联网搜索请换支持工具的模型，如 qwen2.5:7b。",
                          "このモデルはツール非対応のため、Webなしで回答しました。Web検索には qwen2.5:7b など対応モデルを選んでください。"),
    "catalog": ("Model catalog", "模型目录", "モデルカタログ"),
    "settings": ("Settings", "设置", "設定"),
    "glass_opacity": ("Glass opacity", "玻璃不透明度", "ガラスの不透明度"),
    "glass_opacity_hint": ("Lower is clearer and more see-through; higher is easier to read. Applies to the main window and panels such as the model catalog.",
                           "越低越通透，越高越清晰。作用于主窗口和模型目录等面板，拖动即时预览。",
                           "低いほど透け感が強く、高いほど読みやすくなります。メイン画面とモデルカタログなどのパネルに適用されます。"),
    "glass_reset": ("Reset to default", "恢复默认", "デフォルトに戻す"),
    "update_check": ("Check for updates", "检查更新", "更新を確認"),
    # Short forms for the half-width sidebar footer button; the full
    # wording stays in its tooltip and accessible name.
    "update_short": ("Updates", "更新", "更新"),
    "update_checking": ("Checking for updates…", "正在检查更新…", "更新を確認中…"),
    "update_checking_short": ("Checking…", "检查中…", "確認中…"),
    "update_latest": ("You are on the latest version", "已是最新版本", "最新バージョンです"),
    "update_available": ("A new version is available", "发现新版本", "新しいバージョンがあります"),
    "update_install": ("Download && install", "下载并安装", "ダウンロードしてインストール"),
    "update_later": ("Later", "稍后", "後で"),
    "update_skip": ("Skip this version", "跳过此版本", "このバージョンをスキップ"),
    "update_page": ("Open release page", "打开发布页", "リリースページを開く"),
    "update_downloading": ("Downloading update…", "正在下载更新…", "更新をダウンロード中…"),
    "update_restart": ("The update is verified. LocalAgent will close, replace itself and reopen.",
                        "更新已校验完成。LocalAgent 将关闭、自动替换并重新打开。",
                        "更新を確認しました。LocalAgent を閉じて置き換え、再起動します。"),
    "update_manual": ("Downloaded and verified. This copy cannot replace itself, so the new file was opened for you.",
                       "已下载并校验。当前副本无法自动替换，已为你打开新版文件。",
                       "ダウンロードと確認が完了しました。自動置換できないため、新しいファイルを開きました。"),
    "update_failed": ("Update check failed", "检查更新失败", "更新の確認に失敗しました"),
    "catalog_hint": ("Pick a model to download. Sizes are approximate; fit is judged against total RAM + VRAM (models can split across both).",
                     "选择要下载的模型。大小为约数，适配按本机内存+显存总量判断（可分摊运行，关掉占内存的软件更稳）。",
                     "ダウンロードするモデルを選んでください。サイズは概算、適合はこのPCの空きメモリで判定します。"),
    "catalog_filter": ("Filter by name, e.g. qwen / vision / code", "按名称筛选，如 qwen / vision / code", "名前で絞り込む（例 qwen / vision / code）"),
    "catalog_download": ("Download selected", "下载所选模型", "選択モデルを取得"),
    "catalog_installed": ("installed", "已安装", "インストール済み"),
    "catalog_fits": ("fits this machine", "本机可跑", "このPCで動作"),
    "catalog_tight": ("tight on memory", "内存紧张", "メモリ逼迫"),
    "catalog_too_big": ("too big for this machine", "超出本机内存", "このPCには大きすぎます"),
    "cat_general": ("General", "通用", "汎用"),
    "cat_reasoning": ("Reasoning", "推理", "推論"),
    "cat_vision": ("Vision", "视觉", "画像"),
    "cat_code": ("Code", "代码", "コード"),
    "cat_embedding": ("Embedding", "向量", "埋め込み"),
    "cap_general": ("general", "通用", "汎用"),
    "cap_tools": ("tools", "工具", "ツール"),
    "cap_vision": ("vision", "视觉", "画像"),
    "cap_code": ("code", "代码", "コード"),
    "cap_reasoning": ("reasoning", "推理", "推論"),
    "cap_embedding": ("embedding", "向量", "埋め込み"),
    "history_filter": ("Search all messages", "全文搜索会话", "全メッセージを検索"),
    "chat_pin": ("Pin", "置顶", "ピン留め"),
    "chat_unpin": ("Unpin", "取消置顶", "ピン解除"),
    "chat_favorite": ("Favorite", "收藏", "お気に入り"),
    "chat_unfavorite": ("Unfavorite", "取消收藏", "お気に入り解除"),
    "chat_archive": ("Archive", "归档", "アーカイブ"),
    "chat_unarchive": ("Unarchive", "取消归档", "アーカイブ解除"),
    "chat_export": ("Export chat…", "导出会话…", "会話を書き出す…"),
    "theme": ("Theme", "主题", "テーマ"),
    "theme_auto": ("Follow system", "跟随系统", "システムに従う"),
    "theme_dark": ("Dark", "深色", "ダーク"),
    "theme_light": ("Light", "浅色", "ライト"),
    "theme_hint": ("Applies immediately.", "立即生效。", "すぐに適用されます。"),
    "tasks": ("Tasks", "任务", "タスク"),
    "task_history": ("Task history", "任务历史", "タスク履歴"),
    "task_empty": ("No agent tasks yet. Tool-using turns will appear here.",
                   "暂无任务。使用工具的对话会出现在这里。",
                   "まだタスクがありません。ツールを使う会話がここに表示されます。"),
    "task_privacy": ("Only states and tool names are kept — never arguments, results or chat content.",
                     "只保存状态与工具名，不保存参数、结果或聊天内容。",
                     "状態とツール名のみ保存します。引数・結果・会話内容は保存しません。"),
    "task_calls": ("tool calls", "次工具调用", "回のツール呼び出し"),
    "task_clear": ("Clear task history", "清除任务历史", "タスク履歴を消去"),
    "task_pause": ("Pause", "暂停", "一時停止"),
    "task_resume": ("Resume", "继续", "再開"),
    "privacy": ("Permissions & privacy", "权限与隐私", "権限とプライバシー"),
    "privacy_short": ("Privacy", "隐私", "プライバシー"),
    "privacy_hint": ("Counts, sizes and switch states only — never chat or memory text. Files stay on this device; profile files are DPAPI-encrypted on Windows.",
                     "只显示计数、大小与开关状态，不显示聊天或记忆正文。文件只在本机，Windows 上经 DPAPI 加密落盘。",
                     "件数・サイズ・スイッチ状態のみ表示し、会話や記憶の本文は表示しません。ファイルはこの端末内のみで、Windows では DPAPI で暗号化されます。"),
    "privacy_files": ("Local storage", "本地存储", "ローカル保存"),
    "privacy_total": ("Total", "合计", "合計"),
    "privacy_missing": ("not created yet", "尚未创建", "未作成"),
    "privacy_switches": ("Permissions & network", "权限与联网", "権限とネットワーク"),
    "privacy_counts": ("Data counts", "数据计数", "データ件数"),
    "switch_on": ("on", "开", "オン"),
    "switch_off": ("off", "关", "オフ"),
    "count_chats": ("Chats", "会话", "会話"),
    "count_memories": ("Memories", "记忆", "記憶"),
    "count_tasks": ("Task records", "任务记录", "タスク記録"),
    "count_skills": ("Custom skills", "自定义技能", "カスタムスキル"),
    "count_servers": ("MCP servers configured", "已配置 MCP 服务器", "設定済み MCP サーバー"),
    "privacy_clear_memory": ("Clear all memories", "清除全部记忆", "記憶をすべて消去"),
    "confirm_clear_tasks": ("Permanently clear all task history?", "永久清除全部任务历史？", "タスク履歴をすべて削除しますか？"),
    "view_all": ("All chats", "全部", "すべて"),
    "view_favorites": ("Favorites", "收藏", "お気に入り"),
    "view_archived": ("Archived", "归档", "アーカイブ済み"),
    "catalog_favorite": ("★ Favorite", "★ 收藏", "★ お気に入り"),
    "catalog_unfavorite": ("★ Favorited", "★ 已收藏", "★ お気に入り済み"),
    "catalog_favorites_only": ("Favorites only", "只看收藏", "お気に入りのみ"),
    "mem_pin": ("Pin (always recall first)", "置顶（优先召回）", "ピン留め（優先的に想起）"),
    "mem_expiry": ("Expiry", "过期", "有効期限"),
    "mem_never": ("Never expires", "永不过期", "期限なし"),
    "mem_days": ("{n} days", "{n} 天后过期", "{n}日で期限切れ"),
    "mem_expired": ("expired", "已过期", "期限切れ"),
    "mem_expires_on": ("expires {date}", "{date} 过期", "{date} に期限切れ"),
    "mem_purge": ("Purge expired", "清理过期", "期限切れを削除"),
    "mem_source": ("source {source}", "来源 {source}", "出典 {source}"),
    "mem_created": ("created {date}", "创建 {date}", "作成 {date}"),
    "mem_updated": ("updated {date}", "更新 {date}", "更新 {date}"),
    "metric_ttft": ("first token {value:.2f}s", "首字 {value:.2f}s", "初回 {value:.2f}s"),
    "metric_speed_tok": ("{value:.1f} tok/s", "{value:.1f} tok/s", "{value:.1f} tok/s"),
    "metric_speed_char": ("≈{value:.0f} chars/s (local timing)",
                          "≈{value:.0f} 字/s（本地计时）",
                          "≈{value:.0f} 文字/s（ローカル計測）"),
    "metric_tokens": ("{value} tok", "{value} tok", "{value} tok"),
    "metric_chars": ("{value} chars", "{value} 字", "{value} 文字"),
    "metric_context": ("context {value} tok", "上下文 {value} tok",
                       "コンテキスト {value} tok"),
    "edit_message": ("Edit", "编辑", "編集"),
    "edit_message_hint": ("Edit the last question and regenerate; the old branch stays switchable",
                          "编辑最后一个问题并重新生成，旧分支可切换回来",
                          "最後の質問を編集して再生成します。旧ブランチに戻れます"),
    "regenerate": ("Regenerate", "重新生成", "再生成"),
    "regenerate_hint": ("Regenerate the last answer; the old version stays switchable",
                        "重新生成最后一个回答，旧版本可切换回来",
                        "最後の回答を再生成します。旧バージョンに戻れます"),
    "branch_prev": ("Previous version", "上一个版本", "前のバージョン"),
    "branch_next": ("Next version", "下一个版本", "次のバージョン"),
    "branch_of": ("Version {active} of {count} at message {at}",
                  "第 {at} 条消息的版本 {active}/{count}",
                  "メッセージ {at} のバージョン {active}/{count}"),
    "edit_prompt": ("Edit message", "编辑消息", "メッセージを編集"),
    "branch_failed": ("Branch change failed", "分支切换失败", "ブランチ変更に失敗"),
    "export_preview": ("Export preview", "导出预览", "書き出しプレビュー"),
    "export_new_file": ("New file · {bytes} bytes · {lines} lines",
                        "新文件 · {bytes} 字节 · {lines} 行",
                        "新規ファイル · {bytes} バイト · {lines} 行"),
    "export_overwrite": ("Replace existing file ({old} bytes) with {new} bytes · +{added} / -{removed} lines. A backup copy is kept beside it.",
                         "将现有文件（{old} 字节）替换为 {new} 字节 · +{added} / -{removed} 行。原文件备份保留在同目录。",
                         "既存ファイル（{old} バイト）を {new} バイトに置換 · +{added} / -{removed} 行。バックアップを同じフォルダーに残します。"),
    "export_identical": ("The existing file is already identical; exporting only refreshes the backup.",
                         "现有文件内容相同，导出只会刷新备份。",
                         "既存ファイルと同一内容です。バックアップのみ更新します。"),
    "export_binary": ("The existing file is not UTF-8 text, so no diff is shown. It will be backed up before replacing.",
                      "现有文件不是 UTF-8 文本，无法显示差异。替换前会先备份。",
                      "既存ファイルは UTF-8 テキストではないため差分を表示できません。置換前にバックアップします。"),
    "export_too_large": ("The existing file is too large to diff ({old} bytes). It will be backed up before replacing.",
                         "现有文件过大（{old} 字节），无法显示差异。替换前会先备份。",
                         "既存ファイルが大きすぎるため（{old} バイト）差分を表示できません。置換前にバックアップします。"),
    "export_diff_truncated": ("(diff truncated)", "（差异已截断）", "（差分を省略）"),
    "export_done_backup": ("Exported · backup {name}", "已导出 · 备份 {name}",
                           "書き出し完了 · バックアップ {name}"),
    "export_restore": ("Restore last export backup", "恢复上次导出备份",
                       "前回の書き出しバックアップを復元"),
    "export_restore_confirm": ("Restore {backup} over {path}? The current file is backed up first.",
                               "用 {backup} 恢复覆盖 {path}？当前文件会先备份。",
                               "{backup} で {path} を復元しますか？現在のファイルは先にバックアップされます。"),
    "export_restored": ("Restored from backup", "已从备份恢复", "バックアップから復元しました"),
    "terminal_tool": ("Terminal command tool", "终端命令工具", "ターミナルコマンドツール"),
    "file_write_tool": ("File-write tool (model)", "文件写入工具（模型）",
                        "ファイル書き込みツール（モデル）"),
    "not_enabled": ("not enabled", "未启用", "未有効"),
    "kb_library": ("Knowledge library", "知识库", "ライブラリ"),
    "kb_new": ("New library", "新建知识库", "新規ライブラリ"),
    "kb_rename": ("Rename", "重命名", "名前変更"),
    "kb_name_prompt": ("Library name", "知识库名称", "ライブラリ名"),
    "kb_delete_confirm": ("Delete library \"{name}\"? Its index is removed; source files are not touched.",
                          "删除知识库「{name}」？只删除索引，不动源文件。",
                          "ライブラリ「{name}」を削除しますか？索引のみ削除し、元ファイルは変更しません。"),
    "kb_scope_current": ("Current library", "当前库", "現在のライブラリ"),
    "kb_scope_all": ("All libraries", "全部库", "全ライブラリ"),
    "kb_default": ("Default library", "默认知识库", "デフォルトライブラリ"),
    "kb_no_folder": ("No folder chosen yet", "尚未选择文件夹", "フォルダー未選択"),
    "kb_formats": ("Text/Markdown/code/JSON, CSV, Word (.docx), Excel (.xlsx); PDF text layer only (no OCR; encrypted or scanned PDFs are skipped and reported).",
                   "支持文本/Markdown/代码/JSON、CSV、Word（.docx）、Excel（.xlsx）；PDF 仅提取文本层（无 OCR，加密/扫描版会跳过并报告）。",
                   "テキスト/Markdown/コード/JSON、CSV、Word（.docx）、Excel（.xlsx）対応。PDFはテキスト層のみ（OCRなし、暗号化/スキャンはスキップして報告）。"),
    "kb_errors": ("{n} file(s) skipped (unsupported, too large or unparseable)",
                  "{n} 个文件被跳过（不支持、过大或无法解析）",
                  "{n} ファイルをスキップ（非対応・大きすぎる・解析不可）"),
    "kb_indexing": ("Indexing {done}/{total} files…", "正在索引 {done}/{total} 个文件…",
                    "{done}/{total} ファイルを索引中…"),
    "kb_stats": ("+{added} new · {updated} updated · {unchanged} unchanged · {removed} removed",
                 "新增 {added} · 更新 {updated} · 未变 {unchanged} · 移除 {removed}",
                 "新規 {added} · 更新 {updated} · 変更なし {unchanged} · 削除 {removed}"),
    "kb_hybrid": ("Hybrid ranking: 70% vector similarity + 30% keyword (TF-IDF); keyword-only without an embedding model.",
                  "混合排序：向量相似度 70% + 关键词（TF-IDF）30%；无向量模型时仅关键词。",
                  "ハイブリッド順位：ベクトル類似度70% + キーワード（TF-IDF）30%。埋め込みモデルがない場合はキーワードのみ。"),
    "low_performance": ("Low-performance mode · reduce motion",
                        "低性能模式 · 减少动态效果",
                        "低性能モード · 動きを減らす"),
    "low_performance_hint": ("Solid background instead of glass blur, no animations or shadows. Applies immediately; turn it off to restore glass.",
                             "用纯色背景代替玻璃模糊，关闭动画与阴影。立即生效，关闭后恢复玻璃效果。",
                             "ガラスのぼかしの代わりに単色背景にし、アニメーションと影を止めます。すぐ適用され、オフでガラスに戻ります。"),
    "routing_suggestions": ("Model routing suggestions (ask first)",
                            "模型路由建议（先询问）",
                            "モデルルーティング提案（確認してから）"),
    "routing_hint": ("Off by default. When on, sending may suggest a better-fitting installed local model for code, vision, reasoning or very long/short prompts. It never switches without your confirmation and never uses cloud models.",
                     "默认关闭。开启后，发送代码、看图、推理或超长/超短内容时可能建议更合适的已安装本地模型。未经你确认绝不切换，也绝不用云端模型。",
                     "初期状態はオフ。オンにすると、コード・画像・推論・長文/短文の送信時に、導入済みローカルモデルの提案が出ることがあります。確認なしに切り替えず、クラウドモデルは使いません。"),
    "guide_get_model": ("Get a model", "获取模型", "モデルを取得"),
    "guide_checking_models": ("Ollama connected. Checking installed models…",
                              "Ollama 已连接，正在确认已安装模型…",
                              "Ollama 接続済み。導入済みモデルを確認中…"),
    "guide_first_chat": ("Try asking: Explain quantum computing in one sentence.",
                         "可以先试着问：用一句话解释量子计算。",
                         "試しに聞いてみてください：量子コンピュータを一文で説明して。"),
    "compare": ("Compare models", "模型对比", "モデル比較"),
    "compare_hint": ("Pick two installed local models; the same prompt runs on each in turn and answers show side by side. Your selected chat model does not change. Cancel takes effect between models (a running request finishes or times out).",
                     "选择两个已安装的本地模型，同一问题依次运行，回答并排展示。当前聊天模型不会被切换。取消在两个模型之间生效（正在运行的请求会完成或超时）。",
                     "導入済みローカルモデルを2つ選び、同じ質問を順に実行して回答を並べて表示します。選択中のチャットモデルは変わりません。中止はモデル間でのみ効きます（実行中のリクエストは完了かタイムアウトまで続きます）。"),
    "compare_prompt": ("Prompt for both models", "给两个模型的问题", "両モデルへの質問"),
    "compare_run": ("Run comparison", "开始对比", "比較を実行"),
    "compare_cancel": ("Cancel", "取消", "中止"),
    "compare_need_two": ("Install at least two local chat models to compare.",
                         "至少安装两个本地聊天模型才能对比。",
                         "比較にはローカルチャットモデルが2つ以上必要です。"),
    "compare_running": ("Running {model}…", "正在运行 {model}…", "{model} を実行中…"),
    "compare_failed": ("Failed: {error}", "失败：{error}", "失敗：{error}"),
    "compare_cancelled": ("Cancelled before this model ran.",
                          "在运行此模型前已取消。",
                          "このモデルの実行前に中止しました。"),
    "compare_done": ("Done in {seconds}s · {chars} chars",
                     "完成 · {seconds}s · {chars} 字",
                     "完了 · {seconds}s · {chars} 文字"),
    "route_suggest": ("{model} may fit better ({reason}). Switch to it?",
                      "{model} 可能更合适（{reason}）。要切换到它吗？",
                      "{model} が向いているかもしれません（{reason}）。切り替えますか？"),
    "route_task_code": ("code", "代码", "コード"),
    "route_task_vision": ("vision", "看图", "画像"),
    "route_task_reasoning": ("reasoning", "推理", "推論"),
    "route_task_general": ("", "", ""),
    "route_reason_fit": ("the current model may not fit this machine's memory",
                         "当前模型可能超出本机内存",
                         "現在のモデルはこのPCのメモリに収まらない可能性があります"),
    "route_reason_long": ("long prompt", "长内容", "長文"),
    "route_reason_short": ("short prompt, a smaller model answers faster",
                           "短内容，小模型回答更快",
                           "短文のため小さいモデルの方が速く答えます"),
    "index_replace": ("Replace the current index ({count} files from {root}) with {folder}? Source files are not modified. If indexing fails, the previous index is kept.",
                      "用 {folder} 替换当前索引（{root} 的 {count} 个文件）？源文件不会被修改。索引失败时保留原索引。",
                      "現在の索引（{root} の {count} ファイル）を {folder} に置換しますか？元ファイルは変更されません。失敗時は元の索引を保持します。"),
}


def labels(language):
    index = ("English", "中文", "日本語").index(language)
    return {key: values[index] for key, values in LABELS.items()}


class Panel(QDialog):
    """Floating liquid-glass sheet: native acrylic on Windows, painted
    lights elsewhere, tinted by the user's glass-opacity setting."""

    def __init__(self, window, title):
        super().__init__(window)
        self.window = window
        self.words = window.words
        self.setWindowTitle(self.words[title])
        self.setObjectName("glassPanel")
        self.setAttribute(Qt.WA_TranslucentBackground)
        area = window.screen().availableGeometry()
        self.resize(min(PANEL_SIZE[0], area.width()), min(PANEL_SIZE[1], area.height()))
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.backdrop = GlassBackdrop(tint=self.glass_opacity(), rounded=True)
        self.backdrop.setObjectName("glassBackdrop")
        outer.addWidget(self.backdrop)
        self.body = QVBoxLayout(self.backdrop)
        self.body.setContentsMargins(*([SPACE["xl"]] * 4))
        self.body.setSpacing(SPACE["md"])
        heading = QLabel(self.words[title])
        heading.setObjectName("panelTitle")
        self.body.addWidget(heading)
        if motion_enabled():
            self.setWindowOpacity(0.0)
            self.fade = QPropertyAnimation(self, b"windowOpacity", self)
            self.fade.setDuration(MOTION["panel"])
            self.fade.setStartValue(0.0)
            self.fade.setEndValue(1.0)
            self.fade.setEasingCurve(QEasingCurve.OutCubic)
            self.fade.start()
        self.notice = QLabel()
        self.notice.setObjectName("notice")
        self.notice.setTextFormat(Qt.PlainText)
        self.notice.setWordWrap(True)
        self.body.addWidget(self.notice)
        # Static description shown under the heading (settings /
        # privacy / catalog hints).  A successful commit restores
        # it instead of blanking the line until the panel reopens.
        self._notice_default = ""

    def set_default_notice(self, text):
        self._notice_default = text
        self.set_notice(text)

    def set_notice(self, text, level="normal"):
        self.notice.setProperty("level", level)
        self.notice.setText(text)
        # Dynamic property changes need a style repolish to apply.
        self.notice.style().unpolish(self.notice)
        self.notice.style().polish(self.notice)

    def glass_opacity(self):
        store = getattr(self.window, "memory", None)
        return clamp_glass_opacity(getattr(store, "glass_opacity", None))

    def showEvent(self, event):
        super().showEvent(event)
        self.backdrop.activate(int(self.winId()))

    def row(self, *widgets):
        layout = QHBoxLayout()
        for widget in widgets:
            layout.addWidget(widget)
        self.body.addLayout(layout)

    def button(self, key, action):
        button = QPushButton(self.words[key])
        button.setProperty("danger", key in (
            "delete", "clear", "task_clear", "privacy_clear_memory"))
        if key in ("save", "insert", "search"):
            button.setObjectName("primary")
        button.setAutoDefault(False)
        button.clicked.connect(action)
        return button

    def field(self, key):
        field = QLineEdit()
        field.setPlaceholderText(self.words[key])
        field.setAccessibleName(self.words[key])
        return field

    def commit(self, action):
        try:
            action()
        except Exception as exc:
            # A panel action must never take the dialog (or app) down
            # with an unexpected exception type; report it instead.
            self.set_notice(self.words["failed"] + " · " + (str(exc) or type(exc).__name__), "error")
            return False
        self.set_notice(self._notice_default)
        return True


class MemoryPanel(Panel):
    def __init__(self, window):
        super().__init__(window, "memory")
        self.store = window.memory
        self.toggle = GlassCheckBox(self.words["enable"])
        self.toggle.setChecked(self.store.enabled)
        self.toggle.toggled.connect(self.enable)
        self.body.addWidget(self.toggle)
        self.semantic = GlassCheckBox(self.words["semantic"])
        self.semantic.setChecked(self.store.settings.data.get("embeddings", False) is True)
        self.semantic.toggled.connect(self.change_semantic)
        pull = self.button("pull_embed", self.pull_embed)
        pull.setToolTip(embeddings.MODEL)
        self.row(self.semantic, pull)
        self.query = self.field("filter")
        self.body.addWidget(self.query)
        self.entries = SmoothListWidget()
        self.entries.setAccessibleName(self.words["memory"])
        self.entries.setTextElideMode(Qt.ElideRight)
        self.body.addWidget(self.entries, 2)
        self.editor = QPlainTextEdit()
        self.editor.setAccessibleName(self.words["memory"])
        self.body.addWidget(self.editor, 1)
        self.meta = QLabel()
        self.meta.setObjectName("notice")
        self.meta.setTextFormat(Qt.PlainText)
        self.meta.setWordWrap(True)
        self.body.addWidget(self.meta)
        self.pin = GlassCheckBox(self.words["mem_pin"])
        self.pin.toggled.connect(self.toggle_pin)
        self.expiry = GlassComboBox()
        self.expiry.setAccessibleName(self.words["mem_expiry"])
        self.expiry.addItem(self.words["mem_never"], None)
        for days in (7, 30, 90, 365):
            self.expiry.addItem(self.words["mem_days"].format(n=days), days)
        self.expiry.currentIndexChanged.connect(self.change_expiry)
        self.purge = self.button("mem_purge", self.purge_expired)
        self.row(self.pin, self.expiry, self.purge)
        self.save = self.button("save", self.update_entry)
        self.delete = self.button("delete", self.remove)
        self.clear = self.button("clear", self.clear_all)
        self.row(self.save, self.delete, self.clear)
        self.entries.currentItemChanged.connect(self.select)
        self._filter_timer = QTimer(self)
        self._filter_timer.setSingleShot(True)
        self._filter_timer.setInterval(core.SEARCH_DEBOUNCE_MS)
        self._filter_timer.timeout.connect(self.refresh)
        # Clearing the filter restores the full list at once; typing debounces.
        self.query.textChanged.connect(
            lambda text: self.refresh() if core.debounce_immediate(text)
            else self._filter_timer.start())
        self.refresh()

    def pull_embed(self):
        self.accept()
        self.window.confirmPull(embeddings.MODEL)

    def change_semantic(self, value):
        if not self.commit(lambda: self.store.set_semantic(value)):
            with QSignalBlocker(self.semantic):
                self.semantic.setChecked(self.store.semantic)
        else:
            self.refresh()

    def enable(self, value):
        if not self.commit(lambda: self.store.set_enabled(value)):
            with QSignalBlocker(self.toggle):
                self.toggle.setChecked(self.store.enabled)
        else:
            self.refresh()

    def refresh(self):
        self.semantic.setEnabled(self.store.enabled)
        mode = self.store.vectors.mode if self.store.semantic else ""
        self.window.memoryButton.setText(self.words["memory"] + (" · " + mode if mode else ""))
        self.notice.setText(self.store.file.error or self.store.settings.error or
                            self.store.vectors.file.error or mode)
        self.entries.clear()
        query = normalize(self.query.text())
        ordered = sorted(self.store.entries,
                         key=lambda e: (pinned(e), e["updated"]), reverse=True)
        for entry in ordered:
            kind = self.words[entry["kind"]]
            if query in normalize(" ".join([kind, entry["text"], *entry["tags"]])):
                label = ("★ " if pinned(entry) else "") + kind + " · " \
                    + " ".join(entry["text"].split())
                if expired(entry):
                    label += " · " + self.words["mem_expired"]
                item = QListWidgetItem(label, self.entries)
                item.setData(Qt.UserRole, entry)
        if not self.entries.count() and not (self.store.file.error or self.store.settings.error
                                              or self.store.vectors.file.error):
            self.notice.setText(self.words["none" if query else "no_memory"])
        self.clear.setEnabled(bool(self.store.entries))
        self.purge.setEnabled(any(expired(e) for e in self.store.entries))
        self.entries.setCurrentRow(0)
        self.select(self.entries.currentItem())

    def _date(self, value):
        parsed = parse_time(value)
        return parsed.astimezone().strftime("%Y-%m-%d %H:%M") if parsed else "?"

    def select(self, item):
        entry = item.data(Qt.UserRole) if item else None
        self.editor.setPlainText(entry["text"] if entry else "")
        for widget in (self.save, self.delete, self.editor, self.pin, self.expiry):
            widget.setEnabled(entry is not None)
        if entry is None:
            self.meta.clear()
            return
        with QSignalBlocker(self.pin):
            self.pin.setChecked(pinned(entry))
        # Show the nearest remaining bucket; the exact date is in meta.
        index = 0
        expires = parse_time(entry.get("expires"))
        if expires is not None:
            from datetime import datetime, timezone
            remaining = (expires - datetime.now(timezone.utc)).days
            for i in range(1, self.expiry.count()):
                if remaining <= self.expiry.itemData(i):
                    index = i
                    break
            else:
                index = self.expiry.count() - 1
        with QSignalBlocker(self.expiry):
            self.expiry.setCurrentIndex(index)
        parts = [
            self.words["mem_source"].format(source=entry["source"][:8]),
            self.words["mem_created"].format(date=self._date(entry["created"])),
            self.words["mem_updated"].format(date=self._date(entry["updated"])),
        ]
        if expires is not None:
            parts.append(self.words["mem_expires_on"].format(
                date=self._date(entry["expires"])))
        self.meta.setText(" · ".join(parts))

    def _current(self):
        item = self.entries.currentItem()
        return item.data(Qt.UserRole) if item else None

    def toggle_pin(self, value):
        entry = self._current()
        if entry and self.commit(
                lambda: self.store.set_pinned(entry["id"], value)):
            self.refresh()

    def change_expiry(self, _index):
        entry = self._current()
        if entry and self.commit(lambda: self.store.set_expiry(
                entry["id"], self.expiry.currentData())):
            self.refresh()

    def purge_expired(self):
        if self.commit(self.store.purge_expired):
            self.refresh()

    def update_entry(self):
        entry = self.entries.currentItem().data(Qt.UserRole)
        if self.commit(lambda: self.store.edit(entry["id"], self.editor.toPlainText())):
            self.refresh()

    def remove(self):
        entry = self.entries.currentItem().data(Qt.UserRole)
        if self.commit(lambda: self.store.delete(entry["id"])):
            self.refresh()

    def clear_all(self):
        if self.window.confirm(self.words["confirm_clear"]) and self.commit(self.store.clear):
            self.refresh()


class SkillPanel(Panel):
    def __init__(self, window):
        super().__init__(window, "add_skill")
        self.name = self.field("name")
        self.prompt = QPlainTextEdit()
        self.prompt.setAccessibleName(self.words["prompt"])
        self.prompt.setPlaceholderText(self.words["prompt"])
        self.body.addWidget(self.name)
        self.body.addWidget(self.prompt)
        self.body.addWidget(self.button("save", self.add))
        self.notice.setText(window.skills.file.error)

    def add(self):
        name = self.name.text().strip()
        if self.commit(lambda: self.window.skills.add(name, self.prompt.toPlainText())):
            self.window.fill_skills(name)
            self.accept()


class IndexWorker(QThread):
    progress = Signal(int, int)

    def __init__(self, index, folder=None, query=None, scope="current"):
        super().__init__()
        self.index = index
        self.folder = folder
        self.query = query
        self.scope = scope
        self.results = []
        self.error = ""
        self.cancelled = False
        self.skipped = 0

    def run(self):
        try:
            if self.query is None:
                result = self.index.rebuild(
                    self.folder, self.isInterruptionRequested,
                    progress=lambda done, total: self.progress.emit(done, total))
                self.cancelled = result is None
            else:
                self.results = self.index.search(
                    self.query, self.isInterruptionRequested, self.scope)
                self.skipped = getattr(self.index, "last_search_skipped", 0)
                self.cancelled = self.isInterruptionRequested()
        except Exception as exc:
            # Any failure must surface as an error, never as
            # "no results" (the old narrow except let other types
            # kill the thread silently).
            self.error = str(exc) or type(exc).__name__


class SearchPanel(Panel):
    def __init__(self, window):
        super().__init__(window, "files")
        self.index = KnowledgeIndex(window.directory, window.memory.vectors, window.memory.semantic)
        self.worker = None
        self.closing = False
        # Library picker + search scope reuse the old path-label row,
        # so the panel does not grow taller.
        self.library = GlassComboBox()
        self.library.setAccessibleName(self.words["kb_library"])
        self.library.currentIndexChanged.connect(self.switch_library)
        self.scope = GlassComboBox()
        self.scope.setAccessibleName(self.words["search"])
        self.scope.addItem(self.words["kb_scope_current"], "current")
        self.scope.addItem(self.words["kb_scope_all"], "all")
        self.scope.currentIndexChanged.connect(lambda _i: self.refresh())
        self.row(self.library, self.scope)
        self.choose = self.button("folder", self.choose_folder)
        self.choose.setToolTip(self.words["kb_formats"])
        self.rebuild = self.button("rebuild", lambda: self.start())
        self.new_library = QPushButton("+")
        self.new_library.setAutoDefault(False)
        self.new_library.setToolTip(self.words["kb_new"])
        self.new_library.setAccessibleName(self.words["kb_new"])
        self.new_library.clicked.connect(self.create_library)
        self.rename_library = self.button("kb_rename", self.rename_current)
        self.delete_library = self.button("delete", self.delete_current)
        self.row(self.choose, self.rebuild, self.new_library,
                 self.rename_library, self.delete_library)
        self.query = self.field("query")
        self.search = self.button("search", self.run_query)
        self.query.returnPressed.connect(self.run_query)
        self.query.textChanged.connect(self.reset_results)
        self.row(self.query, self.search)
        self.results = SmoothListWidget()
        self.results.setAccessibleName(self.words["search"])
        self.results.setToolTip(self.words["kb_hybrid"])
        self.results.setWordWrap(True)
        self.results.currentItemChanged.connect(lambda item: self.insert.setEnabled(item is not None))
        self.body.addWidget(self.results)
        self.insert = self.button("insert", self.insert_snippet)
        self.body.addWidget(self.insert)
        self.reset_results()
        self.refresh()

    def library_label(self, lib):
        if lib["name"] == DEFAULT_LIBRARY_NAME:
            return self.words["kb_default"]
        return lib["name"]

    def refresh(self):
        libraries = self.index.libraries()
        with QSignalBlocker(self.library):
            self.library.clear()
            for lib in libraries:
                self.library.addItem(self.library_label(lib), lib["id"])
                if lib["active"]:
                    self.library.setCurrentIndex(self.library.count() - 1)
        active = next((lib for lib in libraries if lib["active"]), None)
        self.library.setToolTip(active["root"] if active else "")
        count = active["count"] if active else 0
        info = (active["root"] if active and active["root"]
                else self.words["kb_no_folder"])
        info += f" · {self.words['count']} · {count}"
        data = self.index.file.data
        if data.get("limited"):
            info += " · " + self.words["limited"]
        errors = self.index.errors
        if errors:
            info += " · " + self.words["kb_errors"].format(n=len(errors))
        stats = self.index.last_stats
        if stats:
            info += " · " + self.words["kb_stats"].format(**stats)
        self.notice.setText(self.index.file.error
                            or info + " · " + self.index.mode)
        self.notice.setToolTip(
            self.words["kb_formats"] + chr(10) + self.words["kb_hybrid"]
            + (chr(10) + chr(10).join(f"{name}: {code}" for name, code
                                  in list(errors.items())[:8]) if errors else ""))
        busy = self.worker is not None
        self.choose.setEnabled(not busy and not self.index.file.error)
        self.library.setEnabled(not busy and not self.index.file.error)
        self.scope.setEnabled(not busy)
        self.new_library.setEnabled(not busy and not self.index.file.error)
        self.rename_library.setEnabled(not busy and not self.index.file.error)
        self.delete_library.setEnabled(
            not busy and not self.index.file.error and len(libraries) > 1)
        self.query.setEnabled(not busy and self.index.has_root(self.scope.currentData()))
        self.rebuild.setEnabled(not busy and bool(self.index.root))
        self.search.setEnabled(bool(
            not busy and self.index.has_root(self.scope.currentData())
            and self.query.text().strip()))

    def reset_results(self):
        self.results.clear()
        self.insert.setEnabled(False)
        self.search.setEnabled(bool(
            self.index.has_root(self.scope.currentData())
            and self.query.text().strip()))

    def switch_library(self, _index):
        lib_id = self.library.currentData()
        if not lib_id or lib_id == self.index.active_id or self.worker:
            return
        if self.commit(lambda: self.index.select_library(lib_id)):
            self.reset_results()
        self.refresh()

    def create_library(self):
        name, ok = QInputDialog.getText(
            self, self.words["kb_new"], self.words["kb_name_prompt"])
        if ok and name.strip():
            if self.commit(lambda: self.index.create_library(name)):
                self.reset_results()
            self.refresh()

    def rename_current(self):
        active = next((lib for lib in self.index.libraries() if lib["active"]), None)
        if not active:
            return
        name, ok = QInputDialog.getText(
            self, self.words["kb_rename"], self.words["kb_name_prompt"],
            text=active["name"])
        if ok and name.strip():
            self.commit(lambda: self.index.rename_library(active["id"], name))
            self.refresh()

    def delete_current(self):
        active = next((lib for lib in self.index.libraries() if lib["active"]), None)
        if not active:
            return
        if not self.window.confirm(self.words["kb_delete_confirm"].format(
                name=self.library_label(active))):
            return
        if self.commit(lambda: self.index.delete_library(active["id"])):
            self.reset_results()
        self.refresh()

    def choose_folder(self):
        folder = QFileDialog.getExistingDirectory(
            self, self.words["folder"],
            options=QFileDialog.Option.ShowDirsOnly | QFileDialog.Option.DontResolveSymlinks
        )
        if folder:
            self.start(folder)

    def run_query(self):
        if self.search.isEnabled():
            self.start(query=self.query.text().strip())

    def start(self, folder=None, query=None):
        if self.worker:
            return
        if query is None:
            # Rebuilding replaces the stored index. Preview-confirm
            # when an index already exists; the first indexing of a
            # folder the user just picked needs no second question.
            # Source files are never modified, and rebuild commits
            # only at the end, so a failure keeps the previous index.
            data = self.index.file.data
            count = len(data.get("files", {}))
            target = folder or self.index.root
            if count and target and not self.window.confirm(
                    self.words["index_replace"].format(
                        count=count, root=self.index.root, folder=target)):
                self.refresh()
                return
        self.reset_results()
        self.worker = IndexWorker(self.index, folder, query,
                                  self.scope.currentData())
        self.worker.progress.connect(
            lambda done, total: self.notice.setText(
                self.words["kb_indexing"].format(done=done, total=total)))
        self.worker.finished.connect(self.finished_work)
        self.refresh()
        self.notice.setText(self.window.t[14])
        self.worker.start()

    def finished_work(self):
        worker, self.worker = self.worker, None
        worker.deleteLater()
        if self.closing:
            self.reject()
            return
        self.refresh()
        if worker.error:
            self.set_notice(self.words["failed"] + " · " + worker.error, "error")
        elif worker.cancelled:
            self.set_notice(self.words["kb_cancelled"], "warning")
        elif worker.query is not None:
            if worker.skipped:
                self.set_notice(self.words["kb_skipped"].format(n=worker.skipped), "warning")
            elif not worker.results:
                self.notice.setText(self.words["none"])
            include_library = worker.scope == "all"
            for hit in worker.results:
                citation = format_citation(hit, include_library)
                item = QListWidgetItem(citation + chr(10) + hit.snippet,
                                       self.results)
                item.setData(Qt.UserRole, citation + chr(10) + hit.snippet)
            self.results.setCurrentRow(0)

    def insert_snippet(self):
        self.window.insert_attachment(self.results.currentItem().data(Qt.UserRole))
        self.accept()

    def reject(self):
        if self.worker:
            self.closing = True
            self.worker.requestInterruption()
            self.notice.setText(self.window.extra[23])
        else:
            super().reject()

class McpTestWorker(QThread):
    def __init__(self, client):
        super().__init__()
        self.client = client
        self.error = ""
        self.tools = []
        self.cancel = threading.Event()

    def run(self):
        try:
            self.client.start(self.cancel)
            self.tools = [t["name"] for t in self.client.tools]
        except Exception as exc:
            # Never report "OK · 0 tools" for a crashed test: any
            # exception type becomes a visible failure.
            self.error = str(exc) or type(exc).__name__
            self.tools = []
        finally:
            self.client.close()


class McpPanel(Panel):
    """Configure MCP stdio servers. Adding one never starts it; the main
    window toggle plus per-call approval gate every execution."""

    def __init__(self, window):
        super().__init__(window, "mcp")
        self.config = window.mcp_config
        self.worker = None
        self.entries = SmoothListWidget()
        self.body.addWidget(self.entries, 1)
        self.name = self.field("server_name")
        self.command = self.field("command")
        self.args = QPlainTextEdit()
        self.args.setAccessibleName(self.words["args"])
        self.args.setPlaceholderText(self.words["args"])
        self.args.setFixedHeight(70)
        self.body.addWidget(self.name)
        self.body.addWidget(self.command)
        self.body.addWidget(self.args)
        self.add = self.button("add_server", self.add_server)
        self.test = self.button("test_server", self.test_server)
        self.delete = self.button("delete", self.remove_server)
        self.toggle = self.button("enable_server", self.toggle_server)
        self.row(self.add, self.test, self.delete, self.toggle)
        self.entries.setAccessibleName(self.words["mcp"])
        self.entries.currentItemChanged.connect(self.select)
        self.refresh()

    def refresh(self):
        self.entries.clear()
        for name, cfg in sorted(self.config.servers.items()):
            mark = "●" if cfg["enabled"] else "○"
            item = QListWidgetItem(
                "%s %s · %s" % (mark, name, cfg["command"]),
                self.entries)
            item.setData(Qt.UserRole, name)
        self.notice.setText(self.config.error or ("" if self.config.servers else self.words["no_servers"]))
        self.delete.setEnabled(bool(self.config.servers))
        self.toggle.setEnabled(bool(self.config.servers))
        self.entries.setCurrentRow(0)

    def current(self):
        item = self.entries.currentItem()
        return item.data(Qt.UserRole) if item else None

    def select(self, item):
        name = item.data(Qt.UserRole) if item else None
        cfg = self.config.servers.get(name) if name else None
        if cfg:
            self.toggle.setText(self.words["disable_server" if cfg["enabled"] else "enable_server"])
            self.name.setText(name)
            self.command.setText(cfg["command"])
            self.args.setPlainText("\n".join(cfg["args"]))

    def form_cfg(self):
        name = self.name.text().strip()
        existing = self.config.servers.get(name, {})
        command = self.command.text().strip()
        args = [a for a in self.args.toPlainText().splitlines() if a.strip()]
        same = name == self.current() and command == existing.get("command")
        return {"command": command, "args": args,
                "cwd": existing.get("cwd", "") if same else "",
                "env": existing.get("env", {}) if same and args == existing.get("args") else {},
                "enabled": existing.get("enabled", True)}

    def add_server(self):
        name = self.name.text().strip()
        if self.commit(lambda: self.config.add(name, self.form_cfg())):
            self.refresh()

    def remove_server(self):
        name = self.current()
        if name and self.commit(lambda: self.config.remove(name)):
            self.refresh()

    def toggle_server(self):
        name = self.current()
        if name:
            enabled = not self.config.servers[name]["enabled"]
            if self.commit(lambda: self.config.set_enabled(name, enabled)):
                self.refresh()

    def test_server(self):
        if self.worker:
            return
        name = self.name.text().strip() or "test"
        from mcp import McpClient
        try:
            client = McpClient(name, self.form_cfg(), timeout=20)
            details = client.review()
        except (ValueError, OSError) as exc:
            self.notice.setText(self.words["failed"] + " · " + str(exc))
            return
        if not approval_dialog(self.window, self.words["start_servers"] + "\n" + details):
            return
        for field in (self.name, self.command, self.args, self.entries, self.add,
                      self.delete, self.toggle, self.test):
            field.setEnabled(False)
        self.notice.setText(self.window.t[14])
        self.worker = McpTestWorker(client)
        self.worker.finished.connect(self.test_done)
        self.worker.start()

    def test_done(self):
        worker, self.worker = self.worker, None
        worker.deleteLater()
        if worker.cancel.is_set():
            self.reject()
            return
        for field in (self.name, self.command, self.args, self.entries, self.add, self.test):
            field.setEnabled(True)
        self.delete.setEnabled(bool(self.current()))
        self.toggle.setEnabled(bool(self.current()))
        self.notice.setText(
            (self.words["failed"] + " · " + worker.error) if worker.error
            else ("OK · " + ", ".join(worker.tools) if worker.tools else "OK · 0 tools"))

    def reject(self):
        if self.worker:
            self.worker.cancel.set()
            self.notice.setText(self.window.t[14])
        else:
            super().reject()


def approval_dialog(window, text, preview=None, title=None):
    """Scrollable plain text preserves the complete target. Escape always rejects."""
    box = QDialog(window)
    box.setWindowTitle(title or window.words["approve_tool"])
    box.setMinimumSize(480, 300)
    layout = QVBoxLayout(box)
    layout.setContentsMargins(*([SPACE["lg"]] * 4))
    layout.setSpacing(SPACE["md"])
    if preview:
        pixmap = QPixmap()
        if not pixmap.loadFromData(preview, "PNG"):
            box.deleteLater()
            return False
        image = QLabel()
        image.setPixmap(pixmap.scaled(660, 360, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        layout.addWidget(image)
    details = QPlainTextEdit()
    details.setAccessibleName(title or window.words["approve_tool"])
    details.setReadOnly(True)
    details.setPlainText(text)
    layout.addWidget(details)
    yes, no = QPushButton(window.t[17]), QPushButton(window.t[18])
    yes.setAutoDefault(False)
    no.setDefault(True)
    no.setFocus()
    yes.clicked.connect(box.accept)
    no.clicked.connect(box.reject)
    buttons = QHBoxLayout()
    buttons.addWidget(no)
    buttons.addWidget(yes)
    layout.addLayout(buttons)
    box.resize(700, 620 if preview else 380)
    try:
        return box.exec() == QDialog.Accepted
    finally:
        box.deleteLater()


class DesktopPanel(Panel):
    def __init__(self, window):
        super().__init__(window, "actions")
        self.computer = window.computer
        enable = GlassCheckBox(self.words["control"])
        enable.setChecked(self.computer.enabled)
        dry = GlassCheckBox(self.words["dry"])
        dry.setChecked(self.computer.dry_run)
        dry.setEnabled(sys.platform == "win32")
        enable.toggled.connect(self.enable)
        dry.toggled.connect(lambda value: setattr(self.computer, "dry_run", value))
        self.body.addWidget(enable)
        self.body.addWidget(dry)
        self.entries = SmoothListWidget()
        self.entries.setAccessibleName(self.words["actions"])
        self.entries.addItems(list(reversed(self.computer.log.data)))
        self.body.addWidget(self.entries)
        self.body.addWidget(self.button("clear", self.clear))
        self.notice.setText(self.computer.log.error or self.words["limit"] + " · Windows")

    def enable(self, value):
        self.computer.enabled = value
        self.window.desktopButton.setText(("● " if value else "") + self.words["desktop"])

    def clear(self):
        if self.commit(lambda: self.computer.log.commit([])):
            self.entries.clear()


class TaskPanel(Panel):
    """Agent task timeline: redacted records from task_history.

    Shows lifecycle state, wall-clock time, tool-call count and the
    capped event log (tool names / states only). Nothing here can
    contain tool arguments, results or chat content by construction.
    """

    def __init__(self, window):
        super().__init__(window, "task_history")
        self.store = window.task_history
        self.notice.setText(self.store.error or self.words["task_privacy"])
        self.entries = SmoothListWidget()
        self.entries.setAccessibleName(self.words["task_history"])
        self.entries.setTextElideMode(Qt.ElideRight)
        self.body.addWidget(self.entries, 2)
        self.detail = QPlainTextEdit()
        self.detail.setReadOnly(True)
        self.detail.setAccessibleName(self.words["task_history"])
        self.body.addWidget(self.detail, 3)
        self.body.addWidget(self.button("task_clear", self.clear))
        self.entries.currentRowChanged.connect(self.select)
        self.refresh()

    def refresh(self):
        self.entries.clear()
        for record in self.store.records:
            when = time.strftime("%Y-%m-%d %H:%M",
                                 time.localtime(record["started"]))
            duration = record["ended"] - record["started"]
            self.entries.addItem(
                f"{when} · {record['state']} · {record['calls']} "
                f"{self.words['task_calls']} · {duration:.0f}s")
        if self.entries.count():
            self.entries.setCurrentRow(0)
        else:
            self.detail.setPlainText(self.words["task_empty"])

    def select(self, row):
        records = self.store.records
        if not 0 <= row < len(records):
            return
        lines = []
        counts = records[row].get("counts")
        if counts:
            lines.append(
                f"admitted {counts['admitted']} · ok {counts['ok']} · "
                f"failed {counts['failed']} · denied {counts['denied']}")
        for event in records[row]["events"]:
            detail = (" · " + event["detail"]) if event["detail"] else ""
            lines.append(f"+{event['t']:.1f}s  {event['kind']}{detail}")
        self.detail.setPlainText("\n".join(lines))

    def clear(self):
        if self.commit(self.store.clear):
            self.refresh()


class PrivacyPanel(Panel):
    """Permissions & privacy centre: aggregate counts, file sizes and
    switch states only. The inventory stats profile files without
    opening them, so no chat/memory/credential text can appear here.
    Clear actions reuse the existing stores (memory clear tombstones
    against resurrection; task history clear commits an empty list)."""

    def __init__(self, window):
        super().__init__(window, "privacy")
        self.set_default_notice(self.words["privacy_hint"])
        self.entries = SmoothListWidget()
        self.entries.setAccessibleName(self.words["privacy"])
        self.entries.setTextElideMode(Qt.ElideRight)
        self.body.addWidget(self.entries, 1)
        self.clear_tasks = self.button("task_clear", self.clear_task_history)
        self.clear_memory = self.button(
            "privacy_clear_memory", self.clear_memories)
        self.row(self.clear_tasks, self.clear_memory)
        self.refresh()

    def _report(self):
        window = self.window
        return privacy.inventory(
            window.directory,
            counts={
                "chats": len(window.chats),
                "memories": len(window.memory.entries),
                "tasks": len(window.task_history.records),
                "skills": len(window.skills.file.data),
                "servers": len(window.mcp_config.servers),
            },
            switches={
                "tools": window.agent.isChecked(),
                "web": window.webToggle.isChecked(),
                "mcp": window.mcpToggle.isChecked(),
                "desktop": bool(window.computer.enabled),
                "memory": bool(window.memory.enabled),
            })

    def refresh(self):
        report = self._report()
        words = self.words
        rows = [words["privacy_switches"]]
        switch_labels = {
            "tools": words["tools_short"], "web": words["web"],
            "mcp": words["mcp_on"], "desktop": words["control"],
            "memory": words["enable"],
        }
        for key, label in switch_labels.items():
            state = words["switch_on" if report["switches"].get(key)
                          else "switch_off"]
            rows.append(f"  {label} · {state}")
        # No terminal or model file-write tool exists to enable:
        # say so plainly instead of implying a switch is merely off.
        # (MCP servers and desktop launch are separate, above.)
        rows.append(f"  {words['terminal_tool']} · {words['not_enabled']}")
        rows.append(f"  {words['file_write_tool']} · {words['not_enabled']}")
        rows.append(words["privacy_counts"])
        for key in ("chats", "memories", "tasks", "skills", "servers"):
            rows.append(f"  {words['count_' + key]} · "
                        f"{report['counts'].get(key, 0)}")
        rows.append(words["privacy_files"])
        for entry in report["files"]:
            size = (words["privacy_missing"] if entry["size"] is None
                    else privacy.format_bytes(entry["size"]))
            rows.append(f"  {entry['name']} · {size}")
        rows.append(f"  {words['privacy_total']} · "
                    f"{privacy.format_bytes(report['total_bytes'])}")
        self.entries.clear()
        self.entries.addItems(rows)
        self.clear_tasks.setEnabled(report["counts"].get("tasks", 0) > 0)
        self.clear_memory.setEnabled(report["counts"].get("memories", 0) > 0)

    def clear_task_history(self):
        if self.window.confirm(self.words["confirm_clear_tasks"]) \
                and self.commit(self.window.task_history.clear):
            self.refresh()

    def clear_memories(self):
        if self.window.confirm(self.words["confirm_clear"]) \
                and self.commit(self.window.memory.clear):
            self.refresh()


class SettingsPanel(Panel):
    """Appearance settings. The slider previews live on this panel and the
    main window, then persists to settings.json (debounced). The theme
    picker persists first, then applies to the running window at once."""

    def __init__(self, window):
        super().__init__(window, "settings")
        self.set_default_notice(self.words["glass_opacity_hint"])
        self.value = QLabel()
        self.value.setObjectName("metric")
        heading = QLabel(self.words["glass_opacity"])
        heading.setObjectName("sectionTitle")
        self.row(heading, self.value)
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setObjectName("glassOpacity")
        self.slider.setRange(GLASS_OPACITY["minimum"], GLASS_OPACITY["maximum"])
        self.slider.setSingleStep(1)
        self.slider.setPageStep(5)
        self.slider.setAccessibleName(self.words["glass_opacity"])
        self.slider.setValue(self.glass_opacity())
        self.body.addWidget(self.slider)
        self.reset = self.button("glass_reset", self.reset_opacity)
        self.body.addWidget(self.reset)
        theme_heading = QLabel(self.words["theme"])
        theme_heading.setObjectName("sectionTitle")
        self.body.addWidget(theme_heading)
        self.theme = GlassComboBox()
        self.theme.setAccessibleName(self.words["theme"])
        for key in ("auto", "dark", "light"):
            self.theme.addItem(self.words["theme_" + key], key)
        self.theme.setCurrentIndex(
            max(0, self.theme.findData(self.window.memory.theme)))
        self.theme.currentIndexChanged.connect(self.change_theme)
        self.body.addWidget(self.theme)
        theme_hint = QLabel(self.words["theme_hint"])
        theme_hint.setObjectName("notice")
        self.body.addWidget(theme_hint)
        self.low_performance = GlassCheckBox(self.words["low_performance"])
        self.low_performance.setChecked(self.window.memory.low_performance)
        self.low_performance.toggled.connect(self.change_low_performance)
        self.body.addWidget(self.low_performance)
        low_hint = QLabel(self.words["low_performance_hint"])
        low_hint.setObjectName("notice")
        low_hint.setWordWrap(True)
        self.body.addWidget(low_hint)
        self.routing = GlassCheckBox(self.words["routing_suggestions"])
        self.routing.setChecked(self.window.memory.routing_suggestions)
        self.routing.toggled.connect(self.change_routing)
        self.body.addWidget(self.routing)
        routing_hint = QLabel(self.words["routing_hint"])
        routing_hint.setObjectName("notice")
        routing_hint.setWordWrap(True)
        self.body.addWidget(routing_hint)
        self.body.addStretch(1)
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(250)
        self._save_timer.timeout.connect(self.save_opacity)
        self.slider.valueChanged.connect(self.preview)
        self.slider.sliderReleased.connect(self.save_opacity)
        self.preview(self.slider.value())

    def preview(self, value):
        value = clamp_glass_opacity(value)
        self.value.setText(f"{value}%")
        self.backdrop.set_tint(value)
        apply = getattr(self.window, "apply_glass_opacity", None)
        if apply is not None:
            apply(value)
        if value != self.glass_opacity():
            self._save_timer.start()

    def save_opacity(self):
        self._save_timer.stop()
        self.commit(lambda: self.window.memory.set_glass_opacity(self.slider.value()))

    def _flush_opacity(self):
        # The debounce timer is a child of this dialog: closing the
        # panel within 250ms of a keyboard/wheel change used to
        # destroy the timer and silently lose the new opacity.
        if self._save_timer.isActive() or \
                self.slider.value() != self.glass_opacity():
            self.save_opacity()

    def done(self, result):
        self._flush_opacity()
        super().done(result)

    def closeEvent(self, event):
        self._flush_opacity()
        super().closeEvent(event)

    def change_theme(self, _index):
        choice = self.theme.currentData()
        if not choice:
            return
        if not self.commit(lambda: self.window.memory.set_theme(choice)):
            # Persisting failed: keep showing the theme still in effect.
            with QSignalBlocker(self.theme):
                self.theme.setCurrentIndex(
                    max(0, self.theme.findData(self.window.memory.theme)))
            return
        # Saved; now switch the running window without a restart.
        apply = getattr(self.window, "apply_theme", None)
        if apply is not None:
            apply(choice)

    def change_low_performance(self, checked):
        if not self.commit(
                lambda: self.window.memory.set_low_performance(checked)):
            with QSignalBlocker(self.low_performance):
                self.low_performance.setChecked(
                    self.window.memory.low_performance)
            return
        # Persisted; now degrade/restore the running window at once.
        apply = getattr(self.window, "apply_low_performance", None)
        if apply is not None:
            apply(checked)
        self.backdrop.activate(int(self.winId()))

    def change_routing(self, checked):
        if not self.commit(
                lambda: self.window.memory.set_routing_suggestions(checked)):
            with QSignalBlocker(self.routing):
                self.routing.setChecked(
                    self.window.memory.routing_suggestions)

    def reset_opacity(self):
        self.slider.setValue(GLASS_OPACITY["default"])
        self.save_opacity()


class CompareWorker(QThread):
    """Sequential same-prompt runs on two installed local models.

    chat_once has no mid-request cancel, so cancellation is checked
    between models and a result that lands after cancel is reported
    as cancelled, never shown as a fresh answer. The manually
    selected chat model is untouched: models run by name only.
    """

    progress = Signal(str)
    done = Signal(list)

    def __init__(self, models, prompt):
        super().__init__()
        self.models = models
        self.prompt = prompt
        self.cancel_event = threading.Event()

    def cancel(self):
        self.cancel_event.set()

    def run(self):
        results = []
        for model in self.models:
            if self.cancel_event.is_set():
                results.append({"model": model, "status": "cancelled"})
                continue
            self.progress.emit(model)
            started = time.monotonic()
            try:
                text = model_client.select_client().chat_once(
                    model, [{"role": "user", "content": self.prompt}],
                    timeout=(2, 120))
            except Exception as exc:
                status = "cancelled" if self.cancel_event.is_set() else "error"
                results.append({"model": model, "status": status,
                                "error": str(exc)[:400],
                                "elapsed": time.monotonic() - started})
                continue
            if self.cancel_event.is_set():
                results.append({"model": model, "status": "cancelled",
                                "elapsed": time.monotonic() - started})
            else:
                results.append({"model": model, "status": "ok", "text": text,
                                "elapsed": time.monotonic() - started})
        try:
            rows = model_center.compare_rows(results)
        except Exception:
            rows = [{"model": r["model"], "status": "error",
                     "error": "result formatting failed"} for r in results]
        self.done.emit(rows)


class ComparePanel(Panel):
    """Two installed models, one prompt, side-by-side answers."""

    def __init__(self, window, installed):
        super().__init__(window, "compare")
        self.installed = [name for name in installed
                          if not core.known_non_chat(name)
                          and not core.cloud_model(name)]
        self.worker = None
        self.notice.setText(self.words["compare_hint"]
                            if len(self.installed) >= 2
                            else self.words["compare_need_two"])
        self.pickers = []
        picker_row = QHBoxLayout()
        picker_row.setSpacing(SPACE["sm"])
        for index in range(2):
            picker = GlassComboBox()
            picker.addItems(self.installed)
            if len(self.installed) > index:
                picker.setCurrentIndex(index)
            picker.setAccessibleName(self.words["compare"])
            self.pickers.append(picker)
            picker_row.addWidget(picker, 1)
        self.body.addLayout(picker_row)
        self.prompt = QPlainTextEdit()
        self.prompt.setPlaceholderText(self.words["compare_prompt"])
        self.prompt.setAccessibleName(self.words["compare_prompt"])
        self.prompt.setMaximumHeight(72)
        self.body.addWidget(self.prompt)
        self.run_button = self.button("compare_run", self.run_compare)
        self.run_button.setObjectName("primary")
        self.cancel_button = self.button("compare_cancel", self.cancel_compare)
        self.cancel_button.setEnabled(False)
        self.row(self.run_button, self.cancel_button)
        columns = QHBoxLayout()
        columns.setSpacing(SPACE["sm"])
        self.outputs = []
        self.output_labels = []
        for _index in range(2):
            column = QVBoxLayout()
            label = QLabel()
            label.setObjectName("sectionTitle")
            output = QPlainTextEdit()
            output.setReadOnly(True)
            column.addWidget(label)
            column.addWidget(output, 1)
            self.output_labels.append(label)
            self.outputs.append(output)
            columns.addLayout(column, 1)
        self.body.addLayout(columns, 1)
        self.prompt.textChanged.connect(self._refresh_enabled)
        self._refresh_enabled()

    def _refresh_enabled(self):
        running = self.worker is not None
        self.run_button.setEnabled(
            not running and len(self.installed) >= 2
            and bool(self.prompt.toPlainText().strip()))
        self.cancel_button.setEnabled(running)
        for picker in self.pickers:
            picker.setEnabled(not running)
        self.prompt.setEnabled(not running)

    def run_compare(self):
        prompt = self.prompt.toPlainText().strip()
        if not prompt or self.worker is not None:
            return
        try:
            pair = model_center.validate_compare(
                [picker.currentText() for picker in self.pickers],
                self.installed)
        except ValueError as exc:
            self.notice.setText(self.words["compare_need_two"]
                                if len(self.installed) < 2 else str(exc))
            return
        for label, output, model in zip(
                self.output_labels, self.outputs, pair):
            label.setText(model)
            output.clear()
        self.worker = CompareWorker(pair, prompt)
        self.worker.progress.connect(
            lambda model: self.notice.setText(
                self.words["compare_running"].format(model=model)))
        self.worker.done.connect(self.compare_done)
        self.worker.finished.connect(self._worker_finished)
        self._refresh_enabled()
        self.worker.start()

    def cancel_compare(self):
        if self.worker is not None:
            self.worker.cancel()
            self.cancel_button.setEnabled(False)

    def compare_done(self, rows):
        for label, output, row in zip(
                self.output_labels, self.outputs, rows):
            label.setText(row["model"])
            if row["status"] == "ok":
                output.setPlainText(row["text"])
                self.notice.setText(self.words["compare_done"].format(
                    seconds=row["elapsed"], chars=row["chars"]))
            elif row["status"] == "cancelled":
                output.setPlainText(self.words["compare_cancelled"])
            else:
                output.setPlainText(self.words["compare_failed"].format(
                    error=row["error"] or row["status"]))

    def _worker_finished(self):
        worker, self.worker = self.worker, None
        if worker is not None:
            worker.deleteLater()
        self._refresh_enabled()

    def done(self, result):
        # Closing mid-run cancels between models. A request already
        # in flight can outlive the dialog (chat_once timeout 120s),
        # so hand the worker to the main window instead of letting
        # it be destroyed while running; its signals are detached.
        if self.worker is not None:
            worker = self.worker
            worker.cancel()
            if not worker.wait(3000):
                for signal in (worker.progress, worker.done,
                               worker.finished):
                    try:
                        signal.disconnect()
                    except (RuntimeError, TypeError):
                        pass
                self.window._adopt_compare_worker(worker)
            self.worker = None
        super().done(result)


class ModelCatalogPanel(Panel):
    """Browse downloadable Ollama models; accept() leaves .chosen set."""

    def __init__(self, window, installed, hardware):
        super().__init__(window, "catalog")
        self.chosen = ""
        # Only models verified installed by the caller; the combo box
        # also holds the suggested/last-used name, which is not proof.
        self.installed = {core._model_key(name) for name in installed}
        self.hardware = hardware
        self.set_default_notice(self.words["catalog_hint"])
        self.query = self.field("catalog_filter")
        self.query.setClearButtonEnabled(True)
        self._filter_timer = QTimer(self)
        self._filter_timer.setSingleShot(True)
        self._filter_timer.setInterval(core.SEARCH_DEBOUNCE_MS)
        self._filter_timer.timeout.connect(self.refresh)
        # Clearing the filter restores the full list at once; typing debounces.
        self.query.textChanged.connect(
            lambda text: self.refresh() if core.debounce_immediate(text)
            else self._filter_timer.start())
        self.favorites_only = GlassCheckBox(self.words["catalog_favorites_only"])
        self.favorites_only.toggled.connect(lambda _value: self.refresh())
        self.row(self.query, self.favorites_only)
        self.entries = SmoothListWidget()
        self.entries.setObjectName("catalogList")
        self.entries.setAccessibleName(self.words["catalog"])
        self.entries.setItemDelegate(ModelCardDelegate(self.entries))
        self.entries.setUniformItemSizes(True)
        self.entries.setSpacing(2)
        self.entries.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.entries.itemDoubleClicked.connect(lambda _item: self.choose())
        self.body.addWidget(self.entries, 1)
        self.download = self.button("catalog_download", self.choose)
        self.download.setObjectName("primary")
        self.favorite = self.button("catalog_favorite", self.toggle_favorite)
        self.compare = self.button("compare", self.open_compare)
        self.entries.currentItemChanged.connect(
            lambda item, _old: self._selection_changed(item))
        self.row(self.download, self.favorite, self.compare)
        self.refresh()

    def _selection_changed(self, item):
        self.download.setEnabled(item is not None)
        self.favorite.setEnabled(item is not None)
        tag = item.data(Qt.UserRole) if item is not None else ""
        self.favorite.setText(self.words[
            "catalog_unfavorite"
            if tag in self.window.memory.model_favorites
            else "catalog_favorite"])

    def toggle_favorite(self):
        item = self.entries.currentItem()
        if item is None:
            return
        tag = item.data(Qt.UserRole)
        if self.commit(lambda: self.window.memory.toggle_model_favorite(tag)):
            self.refresh()

    def refresh(self):
        needle = self.query.text().strip().casefold()
        current = self.entries.currentItem()
        selected = current.data(Qt.UserRole) if current else ""
        scroll = self.entries.verticalScrollBar().value()
        self.entries.setUpdatesEnabled(False)
        try:
            self.entries.clear()
            favorites = set(self.window.memory.model_favorites)
            for entry in core.MODEL_CATALOG:
                tag, size, _need, category, caps = entry
                if self.favorites_only.isChecked() and tag not in favorites:
                    continue
                haystack = " ".join((tag, category, *caps)).casefold()
                if needle and needle not in haystack:
                    continue
                installed = core._model_key(tag) in self.installed
                fit_key = core.catalog_fit(entry, self.hardware)
                fit = self.words["catalog_" + fit_key]
                marks = [self.words["cat_" + category],
                         *(self.words["cap_" + cap] for cap in caps)]
                if installed:
                    marks.append("✓ " + self.words["catalog_installed"])
                star = "★ " if tag in favorites else ""
                item = QListWidgetItem(
                    f"{star}{tag}  ·  ≈{size:g} GiB  ·  {' / '.join(marks)}  ·  {fit}"
                )
                item.setData(Qt.UserRole, tag)
                item.setData(MODEL_CARD_ROLE, {
                    "tag": tag, "size": f"≈{size:g} GiB",
                    "meta": "  ·  ".join(marks), "fit": fit, "fit_key": fit_key,
                })
                item.setToolTip(item.text())
                self.entries.addItem(item)
                if tag == selected:
                    self.entries.setCurrentItem(item)
            if self.entries.count() and self.entries.currentRow() < 0:
                self.entries.setCurrentRow(0)
        finally:
            self.entries.setUpdatesEnabled(True)
        bar = self.entries.verticalScrollBar()
        bar.setValue(min(scroll, bar.maximum()))
        self.entries._scroll_target = bar.value()
        self._selection_changed(self.entries.currentItem())

    def open_compare(self):
        # Verified installs only; the catalog itself lists downloads.
        panel = ComparePanel(self.window, list(self.window.installed_models))
        try:
            panel.exec()
        finally:
            panel.deleteLater()

    def choose(self):
        item = self.entries.currentItem()
        if item is not None:
            self.chosen = item.data(Qt.UserRole)
            self.accept()
