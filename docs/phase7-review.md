# Phase 7　公開前の点検記録

2026年12月18日。対象は DeepYomi のローカルリポジトリ、公開準備中のソースと Windows 配布版、旧 Linux 配布版。個人版の読書データと実際の認証情報は対象外。今回の AI 通信は模擬で検証した。

**判定**　Windows 版は次の実機検証に進める。公開の承認、各社の認定、法的な適合性の保証は含まない。旧 Linux 版は新しいコードとライセンス表記を含まないため配布候補から外す。

## 公開を決める前に

| 対象 | 確認したこと | 残る作業 |
| --- | --- | --- |
| 本体と画像 | 本体に [MIT](../LICENSE) を採用。紹介画像2枚は目視で個人情報が見当たらず、生成画像を示す来歴情報がある | 紹介画像の素材・権利関係と、掲載する著作権表示を作者が最終確認する。来歴情報だけでは権利を証明できない |
| 利用者への説明 | ログイン前の案内、保存・送信範囲、ログアウトと連携解除の説明を更新 | 配布主体、問い合わせ・問題報告窓口、想定地域に応じてプライバシー通知の内容を確定する |
| Windows ZIP | Python 配布元のライセンス、依存物の表記とバージョンを収録。含まれる DLL 7点はビルド元 Python の同名ファイルとバイト単位で一致 | 下記の Microsoft コードの再配布条件と利用者向けの条件提示を確認し、クリーンな PC で試す |
| Linux | 旧版で GNU Readline を検出。対話型 Python シェルを使わないため次のビルドから除外する設定を追加 | 最新版を Linux 上で作成し、実物で除外を確認。残る共有ライブラリのライセンス、表示、対応ソース提供の要否を確認する |
| macOS | ビルド手順のみ | Mac でビルドし、同梱物・署名・公証・キーチェーン・動作を確認する |

## 認証・送信・保存

- OAuth はシステムブラウザ、ループバック、state、PKCE、nonce、ID トークンの署名・発行元・対象・期限、登録先と本人の照合、プラン権限の確認を使用。更新処理はサーバー内で直列化する。OS の資格情報保管庫が使えるときのみ、トークンを暗号化して設定フォルダに保存する。既存の記録を読めない場合は上書きを止める。新規接続で鍵を保存できない場合は起動中のみ認証を保持する。
- 「ログインを中止」と「ログアウト」を分離。中止操作が認可完了と重なっても、完了した接続を取り消さない。ログアウトでは更新トークンの失効を試み、失効を確認できない場合は ChatGPT 側での解除を案内する。端末・登録の識別子と照合用ハッシュは再ログイン用に残る。
- API キーは接続先ごとにサーバーのメモリに保持し、解除または終了時に破棄する。切り替えだけでは破棄されない。既知の他社キー形式を拒否し、HTTPS の送信先を固定し、転送には追従しない。利用者自身も入力先の確認が必要。失敗時に別の課金先へ自動切り替えしない。
- ChatGPT 直接接続では、会話完了時の関連判定を初期オフにした。明示的に保存済みの設定は維持する。手動・派生議題の追加時に採点を選べる。発言からの問いの提案、議題生成、対話、AI 振り返りはそれぞれの操作で送信が発生する。接続先の切り替え後は、以前の会話もその接続先へ送られ得る。
- サーバーは 127.0.0.1 で待ち受け、Host・Origin などを確認する。端末上のほかのプロセスや利用者を認証する仕組みはない。本人専用の信頼できる環境で使い、外部に転送しない。ブラウザのタブを閉じるだけでは停止しない。
- 読書データとカスタム指示は端末上で平文。考察の保存直前の版と保存直後の内容を確認し、競合と同名の異なるバックアップを検出したら保存成功として扱わない。OS 全体での排他制御はない。別アプリとの同時編集は避ける。端末故障に備えて終了後にデータ一式を別媒体へ複製し、復旧時は別の親フォルダで確認する。

## サービスごとの確認根拠

以下は無料のローカル OSS として、各利用者が自分のアカウントと利用枠を使う前提での判断。アプリの MIT ライセンスだけでサービスの利用権は得られない。提供形態や規約が変わる場合は再点検する。

- **ChatGPT**　利用者の管理下で本人のために動かす。利用枠の共有・転売や制限回避を認めず、連携機能に支払いを要求しない。個人情報の処理前の説明、同意、解除手段を用意する。利用者に影響し得る連携上の脆弱性や事故を認識した場合は速やかに OpenAI に連絡する。[連携規約 §§1–5](https://openai.com/policies/sign-in-with-chatgpt-terms/)・[OSS 実装](https://developers.openai.com/siwc/token-sharing-open-source)・[登録と認証](https://developers.openai.com/siwc/token-sharing-open-source/sign-in)・[アカウント管理](https://developers.openai.com/siwc/token-sharing-open-source/profiles-and-sessions)・[利用画面](https://developers.openai.com/siwc/ui-ux-guidelines)・[プレビューの制限](https://developers.openai.com/siwc/token-sharing-open-source/preview-limitations)
- **Codex CLI**　利用者が別途用意する CLI に標準の app-server 経由で接続する。DeepYomi に CLI の認証ファイルをコピーしない。CLI 側に履歴が残る可能性と個人指示の送信に注意する。[公式インターフェース](https://learn.chatgpt.com/docs/app-server)・[利用規約](https://openai.com/policies/terms-of-use/)・[サービス別条件](https://openai.com/policies/service-terms/)
- **OpenAI API**　API 経由のアプリ連携と、アカウント共有やキー譲渡の禁止を確認。作者のキーは配布しない。[Services Agreement §§2–3](https://openai.com/policies/services-agreement/)・[利用ポリシー](https://openai.com/policies/usage-policies/)
- **Claude API**　利用者本人の API キーを使用。対応地域・利用条件に従い、AI の主張は原典で確認するよう画面と起動ガイドに記載した。[Commercial Terms §§A・D](https://www.anthropic.com/legal/commercial-terms)・[利用ポリシー](https://www.anthropic.com/legal/aup)・[サービス別条件](https://www.anthropic.com/legal/service-specific-terms)

## 同梱物と検査方法

- [第三者表記](../notices/THIRD_PARTY.md) とは別に、同梱版の `licenses/` に Python とパッケージの表記を収録する。同名のライセンスがある場合はディレクトリを分けて残す。ビルド環境の一覧は、ネイティブライブラリを含む完全な部品表ではない。
- Windows 10・11 で OS が提供する [Universal CRT](https://learn.microsoft.com/en-us/cpp/windows/universal-crt-deployment?view=msvc-170) の重複分は ZIP から除外。Python に付属する VCRUNTIME140 と VCRUNTIME140_1 は収録。配布時は `licenses/Python.txt` の Windows 固有の追加条件と [Microsoft の再配布条件](https://learn.microsoft.com/en-us/cpp/windows/redistributing-visual-cpp-files?view=msvc-170) を照合する。Linux は [GNU Readline の配布条件](https://tiswww.case.edu/php/chet/readline/rltop.html) も参照。
- Windows の自動試験は Python 102 件中100件成功・2件スキップ、画面関連3組成功。Windows 同梱版のオフライン自己テストと ZIP の整合性検査に成功。PyInstaller は pycparser の lextab・yacctab に警告を出した。今回の自己テストでは失敗していない。外部サービスへの実接続は [Phase 6](phase6-windows.md) の範囲で、再ビルド後の実接続は次の確認項目。
- 公開前はリポジトリのルートで次を実行する。結果の候補は内容を外部に貼り付けず、出典を個別に確認する。

```powershell
.\scripts\DeepYomi.cmd test
git status --short
git diff --check
python -B tests/check_public.py --archives
```

検査対象は全 Git 参照から到達可能な履歴、追跡中の作業ファイル、dist の ZIP と tar.gz の直下および配下の各エントリ。キー形式、ホームパス、設定や読書データのファイル名などを検出する。既知の上流バイナリ3点に含まれるビルドパスはファイルのハッシュが一致する場合だけ別集計する。入れ子の実行形式、画像内容、自由記述、未追跡ファイルを網羅しない。公開候補の差分・画像・同梱物は人も確認する。個人情報や秘密がなかったことの証明にはならない。
