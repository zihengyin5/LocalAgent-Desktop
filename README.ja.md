# LocalAgent Desktop

[English](README.md) · [简体中文](README.zh-CN.md) · [日本語](README.ja.md)

[Ollama](https://ollama.com/download) 用のダークテーマのデスクトップアプリです。PySide6 を使用し、複数の会話と計算ごとの承認に対応します。


![LocalAgent Desktop](docs/screenshot.png)

## 特長

- **ガラステーマ** — Windows 11 では標準の Acrylic と Mica に対応し、既定で Acrylic を使用します。Windows 10 では互換の Acrylic を試し、利用できない場合はアプリが背景を描画します。環境変数 `LOCALAGENT_GLASS` は既定で `auto` です。`painted` でアプリ描画、`off` で単色背景になります。
- **ハードウェアに合わせたモデル提案** — CPU/RAM/GPU/VRAM をリアルタイム表示し、動かせるモデルサイズを推定します。
- **承認制ツール** — 計算ツールは初期状態で無効、有効化しても呼び出しごとに承認が必要です。シェルやモデル主導のファイルアクセスはありません。
- **プライバシー優先** — 会話はローカルファイルのみ、リクエストは `127.0.0.1:11434` 宛てだけです。
- **3言語UI** — English、简体中文、日本語。
- **Windows ポータブル版** — 単体 EXE（SHA256 チェックサム付き）、Python 不要。

## v0.2.0 の新機能

- **統合初回セットアップ（Windows）** — 初回起動時に Ollama を検出し、確認後に公式インストーラー（約2GB）をダウンロード、署名を検証してサイレントインストールし、エンジンを起動、モデルがなければ `qwen2.5:7b`（約4.7GB）を取得します。中止可能で案内は繰り返されません。再試行は「Ollama を導入」から。他のプラットフォームでは先に手動で導入してください。
- CPU、RAM、最初の NVIDIA GPU の使用率と使用中の VRAM を約 2 秒ごとに表示します。取得できない値は「—」です。推奨モデルをクリックすると選択できます。システムとコンテキスト用の余裕を残し、空き RAM と空き VRAM のうち余裕がある方から推定します。長い会話では不足する場合があります。
- 進捗はレイヤー単位です。中止すると接続が切れ、再試行で同じモデルを要求します。キャッシュは Ollama が管理します。
- 返信完了後は Markdown と Python、JavaScript、JSON、Bash のコード強調に対応します。生成中や長大な返信はプレーンテキストです。画像やリンクは無効です。

[Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [Roadmap](ROADMAP.md)

## Windows x64 で起動する

1. [リリースページ](https://github.com/zihengyin5/LocalAgent-Desktop/releases/latest)から **LocalAgent.exe** と **SHA256SUMS.txt** を取得します。
2. 保存先の PowerShell で `Get-FileHash .\LocalAgent.exe -Algorithm SHA256` を実行し、値が一致したら未署名の EXE を起動します。Python は不要です。
3. 初回起動時に統合セットアップを確認し（Ollama の導入と `qwen2.5:7b` の取得）、日本語を選んで、「12 掛ける 7 は？」と送信します。`http://127.0.0.1:11434/api/tags` で接続を確認できます。一覧が空ならモデルを取得します。ツール非対応の場合は計算依頼を無効にして新しい会話を開始します。
4. 終了して EXE を削除しても履歴とモデルは残ります。不要な場合は個別に削除してください。

Ubuntu ではソースから起動する前に `sudo apt install libegl1 libgl1 libxkbcommon0 libdbus-1-3 libxcb-cursor0` で Qt の依存ライブラリを用意します。

## 使い方

Ollama をインストールして起動し、pip 付きの Python 3.12 を用意します。ソースを展開し、main.py のあるフォルダーで端末を開きます。仮想環境を推奨します。

```sh
python -m pip install -r requirements.txt
python main.py
```

サイドバーで日本語を選びます。推奨モデルか軽量な `qwen2.5:0.5b` を入力し、「モデル取得」でダウンロードを承認します。「更新」でモデルを選び、Ctrl+Enter で送信します。取得には通信と空き容量が必要です。メモリが足りない場合は小さなモデルを選んでください。

## 権限とプライバシー

接続先は `127.0.0.1:11434` です。接続できない場合は Ollama を起動するか `ollama serve` を実行して更新します。クラウドモデルには会話全体が送信される場合があります。機密情報にはローカルモデルを使用してください。履歴は `~/.localagent-desktop/chat.json` に平文で保存されます。旧形式は保存時に移行するため、更新前にバックアップしてください。削除対象は選択中の会話だけです。破損時は保存を停止します。修復後に再起動してください。

ファイルの読み込みでは UTF-8 テキストを最大 64 KiB まで下書きに追加します。送信前に確認してください。モデルからの計算依頼は初期状態で無効です。対応モデルが必要で、式ごとに承認します。拒否するとモデルに拒否が通知されます。モデルはコマンドの実行やファイルの読み込みを行えません。

## テストと Windows ビルド

先にテストを実行します。環境変数 LOCALAGENT_TEST_MODEL に取得済みのモデル名を指定すると実際の会話もテストできます。最後の 2 行は Windows x64 で実行します。GitHub Actions は Linux と Windows でテストし、Windows ビルド成功時に未署名の EXE をアップロードします。Ollama とモデルは別途必要です。

```sh
python -m unittest -v
python -m pip install "pyinstaller>=6.10,<7"
python build.py
```

`dist/LocalAgent.exe` · [MIT](LICENSE)

## ローカルエージェント機能

- **長期メモリ（ローカル）**：述べた事実・好み（または「覚えて…」）を `~/.localagent-desktop/memory.json` に保存し、後の会話で関連度順に想起します。メモリパネルで検索・編集・削除・全消去・オフができます。長い会話は要約エントリ化されます。
- **ファイル検索**：検索パネルでフォルダーを選び、テキスト系ファイルをローカル索引（隠し/バイナリ/巨大ファイルは除外）、スニペット付き検索、挿入は選択時のみ。
- **スキルと計画**：要約/翻訳/コード説明/メール作成の内蔵スキル＋自作スキル保存。「計画」で始めると永続チェックリストを生成。
