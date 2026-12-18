# Windows 先行版の最終確認

2026年12月19日。対象は **v0.2.0-preview.1 / Windows x86_64**。未署名のローカル配布候補。この時点では別 PC での導入と公開判断は未完了。

> 追記　[Phase 11](phase11-windows.md) で別 PC での導入確認が完了し、添付予定のファイルに確認用 HTML が加わった。以下は Phase 10 時点の記録。

## 配布するファイル

| ファイル | 内容 |
| --- | --- |
| `DeepYomi-Windows-x86_64.zip` | 22,822,858 バイト、294 エントリ。配布フォルダ直下の `VERSION` で版を確認できる |
| `DeepYomi-Windows-x86_64.zip.sha256` | ZIP の SHA-256 とファイル名を収録 |

ZIP の SHA-256 は `7ae8668519fd9b46ba0bb7519613a3dcc2efa891c477096057da59b8b589967f`。実行ファイルの SHA-256 は `30893cc7dfe9afb4b9ec8c10b7cf5eba8347cf0007d48d7f0d4dc12cf9b9fb11`。再ビルド・署名・差し替えをした場合は実物を再検証し、照合値と [リリースノート](windows-preview.md) を更新する。

## 開発機での確認結果

- [Phase 8](phase8-windows.md) の ZIP をハッシュで特定し、別の場所に展開して再梱包した。既存の展開済みフォルダは別ビルドを含むため使用していない。実行ファイルとライブラリを含む190ファイルはバイト単位で一致した。差分は `VERSION`、`START.md`、`THIRD_PARTY.md` の更新、メモと追加ライセンス文書2本の追加。
- 最終候補を日本語と空白がある別フォルダへ展開。新規設定と一時ポートを使用し、PATH を Windows と System32 に限定して自己テスト、初回起動、2回の保存、再起動、考察の過去版、手動議題、振り返り、カスタム指示の読み出しを確認した。Python のテスト104件中102件成功、OS 依存の2件はスキップ。画面関連の3組も成功。
- ChatGPT の実通信は同一の実行ファイルで行った Phase 8 の結果を参照。今回は外部 AI に接続していない。API キー方式、長期経過後の認証更新、別 PC での結果は未確認。
- 画像3枚は作者の指定で [MIT](../LICENSE) に含めた。問い合わせ先は [README](../README.md)、[データの扱い](privacy.md)、[報告手順](../SECURITY.md)、起動ガイド、リリースノートに掲載。公開点検では指定された連絡先と、内容を照合した CPython の著作権表示にあるメールを分けて集計する。

## 同梱物の追加確認

- [CPython 3.12.5](https://github.com/python/cpython/blob/v3.12.5/Doc/license.rst) のローカル公式文書から第三者表記20項目を収録し、[Expat の COPYING](https://github.com/python/cpython/blob/v3.12.5/Modules/expat/COPYING) を追加した。[libmpdec](https://github.com/python/cpython/blob/v3.12.5/Modules/_decimal/libmpdec/mpdecimal.h) の表記も含む。
- cryptography 51.0.1 の SBOM、[rpds-py 2026.9.1](https://pypi.org/project/rpds-py/2026.9.1/) の Cargo.lock、同梱バイナリのビルドパスから抽出した46件の Rust パッケージを照合。43件は SBOM またはロックファイル、残り3件は crates.io のインデックスの SHA-256 と比較した。重複するライセンスはグループ化し、Rust 本体と [OpenSSL 4.1.1](https://github.com/openssl/openssl/blob/openssl-4.1.1/LICENSE.txt) の文書も収録した。ビルド専用依存物を含む。すべての再配布条件を満たすとの法的判断は行っていない。

## 別の Windows PC で試す

1. Windows 11 x64 の標準ユーザー環境で、上記 ZIP と照合ファイルを用意する。入手経路と OS の版を記録する。ローカルコピーではインターネットからのダウンロード時と異なる警告になることがある。
2. [先行版の案内](windows-preview.md) で追加条件を確認し、SHA-256 を照合する。警告が出た場合は文言と、どの段階で出たかを記録する。保護機能を無効にせず、起動が制限された場合はそこで止める。
3. 「すべて展開」後、通常のダブルクリックで起動する。ブラウザの自動起動、既定ポート 8766、アプリ外の保存先指定を確認する。別の DeepYomi が同時に動いていない環境を使う。
4. AI 未接続のまま [起動ガイド](../START.md) に沿って同梱のメモを読み込み、手動で問いを2件追加する。考察を保存して別の問いでも続きを書き、保存後にタブを閉じて端末で Ctrl+C を押す。再起動後に最新版と過去版を確認する。

## 公開の判断

- [Microsoft の追加条件](https://github.com/python/cpython/blob/v3.12.5/PC/crtlicense.txt) を配布前の案内と起動ガイドに記載した。ダウンロードページから添付ファイルへ直接アクセスできるため、条件への同意をどう求めるかを公開前に確定する。
- 別 PC の結果を見て、[未署名版で起こり得る警告](https://learn.microsoft.com/en-us/windows/apps/package-and-deploy/smartscreen-reputation) を踏まえた配布範囲を決める。必要なら署名後に再検証する。
- 公開の承認後に、公開準備中の表記とリンクを更新する。GitHub の先行リリース候補は `v0.2.0-preview.1`。手動で添付するのは上記2ファイルのみ。旧 Linux 版や開発機の展開済みフォルダは添付しない。
