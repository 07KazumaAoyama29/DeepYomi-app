# DeepYomi の同梱版を作る

[PyInstaller の仕様](https://pyinstaller.org/en/stable/operating-mode.html)に合わせ、配布先の OS で作成します。ソース版を展開し、Python 3.12 と venv・pip を用意してください。初回は依存パッケージの取得にネット接続が必要です。ビルドで AI への接続や公開は行いません。

## Windows

旧 Windows 先行版（preview.2）の検査を再現するときは、対応する [v0.2.0-preview.2 のソース](https://github.com/07KazumaAoyama29/DeepYomi-app/tree/v0.2.0-preview.2) を使います。その版の手順は同じタグの [ビルドガイド](https://github.com/07KazumaAoyama29/DeepYomi-app/blob/v0.2.0-preview.2/docs/build.md) を参照してください。

現在のソースでは版番号を `app/VERSION` で確認し、PowerShell でリポジトリのルートから実行します。

```powershell
python -m venv .build-venv
.\.build-venv\Scripts\python.exe -m pip install -r scripts/requirements-build.txt
.\.build-venv\Scripts\python.exe scripts/build_release.py
```

ZIP と同じ場所に `.zip.sha256` が生成されます。公開するバイナリに署名したり、同梱物を変えたりした場合は、最終 ZIP のハッシュを再計算してください。ハッシュの一致は作成者の署名を代替しません。

先行版の ZIP を作り直した場合は、最終版を検証した後で `docs/DeepYomi-Check.html` の版番号、バイト数（`expectedSize`）、SHA-256（`id="expected"`）と [リリースノート](windows-preview.md) を更新します。HTML は ZIP の外に置きます。新しいフォルダに ZIP、同名の `.zip.sha256`、確認用 HTML の3点だけをコピーし、次のように照合します。フォルダ名は対象の版に合わせます。

```powershell
.\.build-venv\Scripts\python.exe -B tests/check_windows_preview.py dist/v0.2.0-preview.4/windows
```

確認用 HTML もブラウザで開いて ZIP を選び、正しいファイルだけが「一致しました」と表示されることを確認します。

Windows 先行版用の追加表記は `notices/` にあります。Python、cryptography、rpds-py を更新した場合、ビルド時に警告が表示されます。公開前に実際の依存物と照合し、表記と `scripts/build_release.py` の対象バージョンを更新してください。[配布候補の確認記録](phase10-windows.md) も参照してください。

## macOS・Linux

Mac では `scripts/Build.command` を開きます。ターミナルからは両 OS とも次のコマンドを使えます。

```sh
sh ./scripts/Build.command
```

Linux では binutils が必要です。古い環境にも配布する場合は、サポートする最も古い glibc 環境でビルドして対象環境で動作を確認してください。Mac では実行する Python のアーキテクチャが対象の Mac と一致することを確認します。

ビルド後は同じ OS・CPU 上で、生成した tar.gz と隣の `.sha256` を使って検証します。[Linux 先行版の確認と Mac アプリの検査](phase15.md) を参照してください。

## 成果物と検証

ビルドごとに一時フォルダで同梱版を作成し、実行ファイルの `--self-test` が成功した場合だけ `dist/` の同じ OS・CPU のアーカイブを更新します。Windows は ZIP、macOS と Linux は実行権限とリンクを維持する tar.gz です。仮想環境・認証設定・個人の読書データは配布対象外です。

1. 自動確認はソース版で [利用ガイド](guide.md#開発と検証) のテストを実行します。Mac では Ctrl に加えて ⌘S・⌘Enter・⌘F、濁点入り日本語タイトルのフォルダ改名、認証時のキーチェーン画面を確認します。
2. 配布物を別の場所に展開します。ソース版のルートから `python tests/check_release.py "展開したDeepYomiフォルダの絶対パス"` を実行します（Mac・Linux では python3）。一時プロファイルと空きポートで2回起動し、資料・議題・カスタム指示・考察・過去版・振り返りを再確認します。Windows では同意済みの状態をテスト専用の一時フォルダ内だけに作ります。子プロセスの PATH を Windows と System32 に限定します。ブラウザと外部 AI は使いません。
3. 展開したフォルダの [起動ガイド](START.md) に従い、一般ユーザー権限で日本語と空白を含む場所から起動します。ブラウザの自動起動・ダミー資料の編集・考察の保存・PDF と画像の読み込み・終了を実機で確認します。
4. AI の実接続は別途、利用枠と送信内容を確認してからダミー資料で行います。OS の資格情報保管庫が使用できない場合は認証情報が起動中のみ保持されることを確認します。

このビルドは配布者証明書による署名・公証・公開を行いません。Mac では [PyInstaller が行うアドホック署名](https://pyinstaller.org/en/stable/feature-notes.html#macos-binary-code-signing) と区別してください。第三者への配布前に、本体・画像・同梱依存物の配布条件、各 OS の署名要件と実機検証結果を確認してください。

検証用に手動起動するときは `--test-port 18768` のように未使用のポートを指定できます。通常の 8766 は指定できません。設定は設定フォルダ内の `test-18768` に分かれます。保存先、ブラウザ、OS の資格情報保管庫、Codex CLI までは隔離しません。専用の空フォルダを選び、利用中のライブラリを同時に開かないでください。Windows 版の初回は追加条件の確認画面が開きます。
