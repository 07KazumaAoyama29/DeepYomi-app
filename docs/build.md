# DeepYomi の同梱版を作る

[PyInstaller の仕様](https://pyinstaller.org/en/stable/operating-mode.html)に合わせ、配布先の OS で作成します。ソース版を展開し、Python 3.12 と venv・pip を用意してください。初回は依存パッケージの取得にネット接続が必要です。ビルドで AI への接続や公開は行いません。

## Windows

PowerShell でリポジトリのルートから実行します。

```powershell
python -m venv .build-venv
.\.build-venv\Scripts\python.exe -m pip install -r requirements-build.txt
.\.build-venv\Scripts\python.exe build_release.py
```

## macOS・Linux

Mac では `Build.command` を開きます。ターミナルからは両 OS とも次のコマンドを使えます。

```sh
sh ./Build.command
```

Linux では binutils が必要です。古い環境にも配布する場合は、サポートする最も古い glibc 環境でビルドして対象環境で動作を確認してください。Mac では実行する Python のアーキテクチャが対象の Mac と一致することを確認します。

## 成果物と検証

ビルドごとに一時フォルダで同梱版を作成し、実行ファイルの `--self-test` が成功した場合だけ `dist/` の同じ OS・CPU のアーカイブを更新します。Windows は ZIP、macOS と Linux は実行権限とリンクを維持する tar.gz です。仮想環境・認証設定・個人の読書データは配布対象外です。

1. 自動確認はソース版で [README](../README.md) のテストを実行します。Mac では Ctrl に加えて ⌘S・⌘Enter・⌘F、濁点入り日本語タイトルのフォルダ改名、認証時のキーチェーン画面を確認します。
2. 配布物を別の場所に展開します。既存のサーバーを終了し、ソース版のルートから `python tests/check_release.py "展開したDeepYomiフォルダの絶対パス"` を実行します（Mac・Linux では python3）。一時プロファイルを使って2回起動し、ローカル HTTP、画面資材、資料登録、再起動後の復元を確認します。ブラウザと外部 AI は使いません。
3. 展開したフォルダの [起動ガイド](../START.md) に従い、一般ユーザー権限で日本語と空白を含む場所から起動します。ブラウザの自動起動・ダミー資料の編集・考察の保存・PDF と画像の読み込み・終了を実機で確認します。
4. AI の実接続は別途、利用枠と送信内容を確認してからダミー資料で行います。OS の資格情報保管庫が使用できない場合は認証情報が起動中のみ保持されることを確認します。

このビルドは署名・公証・公開を行いません。第三者への配布前に、本体・画像・同梱依存物の配布条件、各 OS の署名要件と実機検証結果を確認してください。
