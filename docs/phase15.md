# Phase 15｜Linux 先行公開と Mac アプリの準備

Phase 15 の検証では配布ファイルを保存しませんでした。Phase 16 からは、検証ブランチでコミットメッセージが `Stage Linux preview ` から始まるときだけ、[ワークフロー](../.github/workflows/verify-posix.yml) が検査済みの Linux アーカイブと照合ファイルを1日間保管します。GitHub Releases への公開は自動化していません。

## Linux の配布候補

1. Ubuntu 22.04 x86_64 と ARM64 のそれぞれで、同じコミットから [ビルド](build.md) します。検証対象は GitHub Actions の [Python 3.12.16](https://github.com/actions/python-versions/releases/tag/3.12.16-40260402378) の 22.04 用です。ビルド前に Python と CPU が一致することを確認してください。
2. [ワークフロー](../.github/workflows/verify-posix.yml) と同じ手順でブラウザを準備し、ビルドに使用した CPU 上で以下の確認を行います。これは自分で作った信頼できるファイルだけに使用してください。

```sh
# ARM64 は cpu=arm64、arch=arm64
cpu=x86_64
arch=x64
archive="dist/DeepYomi-Linux-$cpu.tar.gz"
.venv/bin/python tests/check_posix_release.py --preview --browser "$archive"
python3 tests/check_public.py --linux-preview "$archive" "python-3.12.16-linux-22.04-$arch.tar.gz"
```

第2引数には上記の Python 配布元から取得した元の圧縮ファイルを指定します。チェックサム、版番号、Git 履歴とアーカイブの外側のファイルを検査します。Python に埋め込まれたビルド環境のパスは、公開済みの Python アーカイブ自体のハッシュ、内部のファイル名と内容、検出したパスの種類を照合します。機械検査には検出漏れがあり得ます。

3. `licenses/linux/libraries.tsv` で直下の同梱ライブラリ、`system.tsv` で OS から取得するライブラリを区別します。既知のシステムライブラリでも内容とパッケージが一致しないものは自動除外しません。検査の際は GLIBC 2.35 を超える要求、未解決の依存関係、開発用 Python ディレクトリへの参照がないことを確認します。
4. v0.2.0-preview.3 は Ubuntu 22.04 上のブラウザ自動テストと、開発環境のないコンテナでの自己テストを行い、[デスクトップ実機で未確認の範囲](linux-preview.md) を明記します。再ビルドのたびに SHA-256 は変わり得ます。CI の一時ファイルの値を別のビルドに流用しないでください。
5. 同梱物の出典、利用条件、対応ソースの提供が必要なものを確認し、検証した CPU だけを対象にします。配布対象は各 CPU の `.tar.gz` と `.tar.gz.sha256` のペアです。リリースページに実ファイルの SHA-256 と確認した範囲を明記します。

## Mac の検証用アプリ

Apple Silicon と Intel で別々に `sh ./scripts/Build.command` を実行します。Mac のビルド環境にだけ PyObjC を追加します。ソースからの起動には従来どおり `scripts/DeepYomi.command` を使えます。

- [macos.spec](../scripts/macos.spec) で既存のキャラクターをアイコンにした `DeepYomi.app` を生成します。アプリの識別子の候補は `com.akamafu.DeepYomi` です。Developer ID で署名する前に、利用する開発者アカウントでこの識別子を確認してください。
- `--preview --browser` の検査では、展開したアプリの構成、アイコン、版、CPU、署名の整合性と、AppKit の起動・終了、終了後のポート閉鎖を確認します。テスト専用のポートと一時設定を使用し、ブラウザ操作は別に検証します。
- Finder で開いたときに既定ブラウザが起動すること、Dock または ⌘O で再表示できること、⌘Q で終了して再起動できることを手動でも確かめます。既にポートが使われている場合は別のサービスを開かず警告を出します。
- 署名はビルドツールが行うアドホック署名です。一般配布前に [Developer ID と公証の手順](phase14-macos-linux.md#mac-の一般配布を判断する前に) に沿って配布形式を確定し、ダウンロードした最終ファイルで確認します。証明書や認証情報は検証用ジョブに渡しません。
