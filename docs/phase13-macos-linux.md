# Mac・Linux の配布前チェック

Phase 13 当時の手順です。現在のバージョンと Mac の起動形式は [Phase 15](phase15.md) を参照してください。GitHub Actions で作成したファイルは配布しません。

追加のブラウザ操作と同梱物の照合は [Phase 14 の検証記録](phase14-macos-linux.md) を参照してください。

## ビルドと自動テスト

[検証ワークフロー](../.github/workflows/verify-posix.yml) は `ci/phase13-macos-linux` への push で実行します。対象ごとに空の作業フォルダを用意し、異なる CPU 用の仮想環境を使い回さないでください。

| 検証環境 | ファイル名 |
| --- | --- |
| macOS 15・Apple Silicon | DeepYomi-macOS-arm64.tar.gz |
| macOS 15・Intel | DeepYomi-macOS-x86_64.tar.gz |
| Ubuntu 22.04・x86_64 | DeepYomi-Linux-x86_64.tar.gz |
| Ubuntu 22.04・ARM64 | DeepYomi-Linux-arm64.tar.gz |

[ビルド環境](build.md) と Node.js 24 を用意します。ソースのルートで次のコマンドを実行してください。例は Apple Silicon 用です。最後のファイル名を表から選びます。

```sh
sh ./Build.command
.build-venv/bin/python -m pip check
sh ./DeepYomi.command test
python3 tests/check_posix_release.py dist/DeepYomi-macOS-arm64.tar.gz
```

最後のコマンドは展開したプログラムを実行します。自分で作ったアーカイブだけを指定してください。隣の SHA-256 と照合し、日本語と空白を含む場所に展開して、リンク先・権限・CPU・同梱文書を確認します。一時プロファイルで起動し、資料・議題・カスタム指示・考察と過去版・振り返りを保存して、再起動後に読み出します。外部 AI は使いません。

## デスクトップでの確認

1. ビルド用の開発環境がない一般ユーザーの端末で、対象 CPU と OS 版を記録します。テスト用の空のフォルダと、公開しても問題のない架空の資料を用意します。
2. 配布候補とチェックサムを同じフォルダに置きます。Mac は `shasum -a 256 -c DeepYomi-macOS-arm64.tar.gz.sha256`、Linux は `sha256sum -c DeepYomi-Linux-x86_64.tar.gz.sha256` のファイル名を対象に合わせ、結果が OK であることを確認します。公開時には配布ページの値とも照合します。
3. 新しい空の場所にリンクと実行権限を保って展開します。Mac は Finder で DeepYomi.command を開き、Linux は展開先の DeepYomi フォルダ内で `./DeepYomi` を実行します。OS の保護機能により起動できない場合は解除せず、警告内容を記録して中断します。
4. ブラウザが自動で開くこと、[起動ガイド](../START.md) に従って保存先を選べることを確認します。日本語の濁点・空白を含む資料名を変更し、画像・PDF の読み込み、議題の追加、考察の編集・検索・保存を試します。Mac では ⌘F と ⌘S も確認します。端末で Ctrl+C を押して終了し、再起動後に内容を確認します。
5. 実接続を行う場合は送信先と利用枠を確認し、テスト専用プロファイルで架空の資料だけを使います。認可後の対話、再起動、ログアウトを確認します。Mac のキーチェーン、Linux の資格情報保管庫で保存できたか、保管庫が使えないときに起動中のみの扱いになるかを記録します。認可 URL・トークン・個人の読書内容をログや報告に含めないでください。

## 公開を判断する前に

- Mac は [Developer ID と公証](https://developer.apple.com/documentation/security/notarizing-macos-software-before-distribution) の方針を決め、実際のダウンロード経路から取得した最終形式で Gatekeeper の挙動を確認します。
- Linux は対象ディストリビューションと CPU ごとに動作を確認します。`licenses/linux/libraries.tsv` の出典・版・著作権表示を照合し、対応するソースの提供方法も確認します。`REVIEW` が残る場合は配布を保留します。
- 両 OS で Python、Pillow、暗号ライブラリ、Rust 依存物などの同梱物を最終版と照合します。Windows 用の追加表記だけで他 OS の確認を済ませないでください。
- 版番号・対応環境・起動手順を確定し、最終ファイルで再検証します。署名や再圧縮をした場合は SHA-256 も更新します。
