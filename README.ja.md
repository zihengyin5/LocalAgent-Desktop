# LocalAgent Desktop

[English](README.md) · [简体中文](README.zh-CN.md) · [日本語](README.ja.md)

[Ollama](https://ollama.com/download) 用のダークテーマのデスクトップアプリです。PySide6 を使用し、複数の会話と計算ごとの承認に対応します。

## Windows x64 で起動する

1. [Ollama](https://ollama.com/download/windows) をインストールして起動し、[リリースページ](https://github.com/zihengyin5/LocalAgent-Desktop/releases/latest)から **LocalAgent.exe** と **SHA256SUMS.txt** を取得します。
2. 保存先の PowerShell で `Get-FileHash .\LocalAgent.exe -Algorithm SHA256` を実行し、値が一致したら未署名の EXE を起動します。Python は不要です。
3. 日本語を選び、モデルを取得して更新し、「12 掛ける 7 は？」と送信します。`http://127.0.0.1:11434/api/tags` で接続を確認できます。一覧が空ならモデルを取得します。ツール非対応の場合は計算依頼を無効にして新しい会話を開始します。
4. 終了して EXE を削除しても履歴とモデルは残ります。不要な場合は個別に削除してください。

Ubuntu ではソースから起動する前に `sudo apt install libegl1 libgl1 libxkbcommon0 libdbus-1-3 libxcb-cursor0` で Qt の依存ライブラリを用意します。

## 使い方

Ollama をインストールして起動し、pip 付きの Python 3.12 を用意します。ソースを展開し、main.py のあるフォルダーで端末を開きます。仮想環境を推奨します。

```sh
python -m pip install -r requirements.txt
python main.py
```

サイドバーで日本語を選びます。推奨モデルか軽量な `qwen2.5:0.5b` を入力し、「モデル取得」でダウンロードを承認します。「更新」でモデルを選び、Ctrl+Enter で送信します。取得には通信と空き容量が必要です。推奨値は nvidia-smi が返す最初の GPU の VRAM または RAM の半分から推定します。メモリが足りない場合は小さなモデルを選んでください。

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
