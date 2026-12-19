# Mac・Linux のブラウザ検証と配布前の確認

[Phase 13 の基本テスト](phase13-macos-linux.md) に、実際のブラウザでの操作と同梱物の照合を追加しました。検証ブランチでは署名用の証明書、Apple アカウント、外部 AI を使用しません。ビルド結果はアップロードしません。

## 確認できた範囲

[ブラウザテストの初回実行](https://github.com/07KazumaAoyama29/DeepYomi-app/actions/runs/50463814006) では次の4環境で起動・復元・画面操作に成功しました。最新の結果は [検証ワークフロー](https://github.com/07KazumaAoyama29/DeepYomi-app/actions/workflows/verify-posix.yml) で対象コミットを選んで確認してください。

| 環境 | ブラウザ | 起動ファイルの調査結果 |
| --- | --- | --- |
| macOS 15 Apple Silicon | Chrome | 実行ファイルはアドホック署名 |
| macOS 15 Intel | Chrome | 実行ファイルはアドホック署名 |
| Ubuntu 22.04 x86_64 | Chrome | 同梱 ELF が要求する GLIBC の最大値は 2.35 |
| Ubuntu 22.04 ARM64 | Chromium | 同梱 ELF が要求する GLIBC の最大値は 2.35 |

テストは tar.gz から展開したプログラムを一時プロファイルで2回起動します。2回目の起動後、画面を表示しないモードのブラウザで次の操作を行います。

1. 復元した資料を開き、濁点と空白を含むタイトルに変更します。テストで生成した PDF と PNG を添付します。
2. 手動で議題を追加して考察を書き、Mac は ⌘S と ⌘F、Linux は Ctrl+S と Ctrl+F で保存・検索します。検索結果が2件あることと、次の一致に移動できることを確認します。
3. 再読み込み後に保存した考察を確認します。サーバー側でもタイトル、添付数、議題、考察、PDF から抽出された文字列を確認します。

再現には [ワークフロー](../.github/workflows/verify-posix.yml) のブラウザ準備手順と `.venv/bin/python tests/check_posix_release.py --browser <自分で作成したアーカイブ>` を使用します。通常の起動に Node.js や Playwright は不要です。

キーチェーンと Secret Service は連携用ライブラリの読み込みまでを確認します。認証情報の保存・再利用は実行していません。テスト用ブラウザは直接起動するため、既定ブラウザの自動起動、OS の警告画面、IME 変換、実際の OAuth 認可も [デスクトップでの確認](phase13-macos-linux.md#デスクトップでの確認) に残ります。

## 同梱物の照合

- cryptography と rpds-py の版、cryptography の Rust 部品表、拡張モジュールから読み取れる Rust パッケージ名・版とコンパイラのリビジョンを [追加表記](../THIRD_PARTY.md) に照合します。Rust パッケージの追加分は [crates.io](https://crates.io/) の索引と照合した SHA-256 を同梱文書に記録しています。
- Python と cryptography の OpenSSL は、ビルド時と展開後の実行時に取得した版を照合します。既製の wheel が持つ OpenSSL 部品表も照合します。Intel Mac でソースからビルドした場合はこの部品表がないため、配布前に実行時の版に加えてリンク先と同梱ライブラリの出典を個別に確認してください。
- 検出できる識別子の照合には限界があります。最終版では両 OS の CPython、OpenSSL、Pillow 内部の画像ライブラリ、Rust の静的リンク分も配布元の文書と照合します。Linux はシステム由来の共有ライブラリについて、対応するソースとその提供方法も確認します。
- Ubuntu 24.04 のローカル試作版では GLIBC 2.38 の要求がありました。22.04 用には 22.04 で作成した候補を使い、別のディストリビューションでの互換性は実測してから案内します。

## Mac の一般配布を判断する前に

今の検証版は端末から起動し、Ctrl+C で終了します。一般配布で Finder から開ける .app に移す場合は、終了操作、起動失敗の表示、二重起動時の案内を先に設計します。ブラウザ上の読書画面はそのまま利用できます。

Developer ID を利用する場合は、配布用の独立した環境で、同梱の実行コードを含めた署名と公証を行います。検証用ブランチに秘密鍵や公証用の認証情報は置きません。

1. [Apple の公証要件](https://developer.apple.com/documentation/security/notarizing-macos-software-before-distribution/) に沿って Developer ID Application、Hardened Runtime、セキュアタイムスタンプを確認します。[PyInstaller のアドホック署名](https://pyinstaller.org/en/stable/feature-notes.html#macos-binary-code-signing) のまま配布用署名済みと表示しないでください。
2. [Apple の公証手順](https://developer.apple.com/documentation/security/customizing-the-notarization-workflow/) に沿って、配布形式を決めてから notarytool で提出し、Accepted とログを確認します。チケットを添付できる形式に stapler で添付し、検証します。ZIP にする場合は .app にチケットを添付してから再圧縮します。
3. 最終ファイルの SHA-256 を計算し、開発用の設定をしていない Mac に実際にダウンロードします。[Gatekeeper](https://support.apple.com/ja-jp/102445) を有効にしたまま、初回起動から終了・再起動までを確認します。
