<div align="center">
  <h1>
    <img src="docs/DeepYomi-mascot.png" width="56" align="absmiddle" alt="葉っぱをかぶり、本を読む DeepYomi のキャラクター">&nbsp;DeepYomi
  </h1>
  <p><strong>AIが答えを出す時代に、自分の頭で考えるための相棒</strong></p>
  <p>
    <a href="docs/tour.md">画面ツアー</a> ·
    <a href="docs/windows-preview.md">Windows 先行版</a> ·
    <a href="docs/linux-preview.md">Linux 先行版</a> ·
    <a href="docs/guide.md">利用ガイド</a> ·
    <a href="docs/faq.md">よくある質問</a>
  </p>
</div>

本や記事、論文などを読んでいて、こんな困りごとはありませんか？

- ふと疑問が浮かんだ
- 誰かと議論してみたくなった
- 自分の考えをうまく言葉にできなかった

DeepYomi は、そうした問いをめぐって AI と議論を深め、思考の深淵へと進んでいくのを支えるローカルアプリです。<br>
手元のブラウザで動き、メモや考察はすべて自分のパソコンに保存されます。

**17秒で見る DeepYomi｜問いごとにAIと話し、一冊の考察にまとめる**

https://github.com/user-attachments/assets/a168664a-8ab6-4e66-9985-9127f52fa573

[使い方を1枚で見る](docs/DeepYomi-overview.jpg)

## 主な特長

- **話が枝分かれしても、最初の問いを見失わない**: 議題ごとにチャットが独立しているので、別の問いに寄り道しても、いつでも元の議論の続きを始められます。
- **普段の AI をそのまま使い、自分流に拡張できる**: ChatGPT・Claude・Codex CLI など手持ちの AI をつないで動かせ、カスタム指示や自作の Skill で対話の仕組みを自分で設計できます。
- **対話スタイルを好みに設定できる**: 「反論・批判」「問いかけ」など、目的に合わせて AI の返し方を切り替えられます。
- **論点の整理を AI に手伝ってもらえる**: 自分の疑問を登録するだけでなく、メモから新しい視点の問いを提案してもらうこともできます。

実際の使い方は [画面ツアー](docs/tour.md) でご覧いただけます（[お試し用メモ](examples/walk.md) もあります）。

## 始め方

[Windows・Linux 先行版 v0.2.0-preview.6](https://github.com/07KazumaAoyama29/DeepYomi-app/releases/tag/v0.2.0-preview.6) では、公開記事や PDF の本文を URL から取り込めます。対話の歯車から今回使う本文を選び、「送信内容」で AI に渡す文章を確認できます。[変更履歴](CHANGELOG.md) · [更新前のバックアップと注意点](docs/update.md)

### Windows

- **Python 環境がない方・手軽に試したい方**<br>
  **Python 同梱版**: [セットアップ手順](docs/windows-preview.md)<br>
  ※未署名のため警告が表示される場合があります。ダウンロード前に [追加条件](docs/START.md) とセットアップ手順を確認し、条件に同意する場合のみご利用ください。
- **Python 環境がある方・コードから動かしたい方**<br>
  **ソースから起動**: [セットアップ手順](docs/guide.md#ソース版を使う場合)

### Linux

- **Python 環境がない方・手軽に試したい方（Ubuntu 22.04）**<br>
  **Python 同梱版**: [セットアップ手順](docs/linux-preview.md)<br>
  ※実機デスクトップでの操作、日本語 IME、外部 AI への実接続、他ディストリビューションでの動作は未確認です。
- **Python 環境がある方・他ディストリビューションの方**<br>
  **ソースから起動**: [セットアップ手順](docs/guide.md#ソース版を使う場合)

### macOS

- **ソースから起動**: [セットアップ手順](docs/guide.md#ソース版を使う場合)<br>
  ※Mac 向けアプリは検証中のため、配布ファイルはまだありません。

## AI 接続とデータの扱い

- **データの保存**: 記録は指定したフォルダ内の `DeepYomiData` に平文で保存されます。
- **外部への送信**: **AI を使うと、操作に応じてメモ・考察・会話・本文・添付などが選択したサービスに送信されます。** Web 検索では検索語も外部に送られます。
- **対応 AI と料金**: 初期選択は ChatGPT（公式 OAuth・「保存先・AI設定」から本人のアカウントで認可）です。ほか Codex CLI・OpenAI API・Claude API を選べます。ChatGPT はプランの利用枠を消費し、各社 API は別途料金がかかります。

詳細：[送信内容と接続の解除](docs/privacy.md) · [AI 接続の手順](docs/guide.md#ai接続を選ぶ) · [保存と復元](docs/guide.md#保存と復元)

## 問い合わせ

料金や AI 接続、読書データの保存については、[よくある質問](docs/faq.md) をご覧ください。

DeepYomi を使って、読書にどんな変化がありましたか？ 使いにくかったところも、ぜひ教えてください。一言でも歓迎します。

**GitHub への投稿は誰でも読めます。** タイトルや本文に個人情報、読書記録、認証情報を含めないでください。

[読書体験の感想を書く](https://github.com/07KazumaAoyama29/DeepYomi-app/issues/new?template=feedback.yml) · [機能を提案する](https://github.com/07KazumaAoyama29/DeepYomi-app/issues/new?template=feature_request.yml) · [不具合を報告する](https://github.com/07KazumaAoyama29/DeepYomi-app/issues/new?template=bug_report.yml)

GitHub アカウントがない方や非公開で相談したい方は、<kazuma-a@akamafu.com> へメールでご連絡ください。不具合の際は、わかる範囲で版番号、OS、架空のメモでの再現手順をお知らせください。メールにも読書記録や認証情報は添えないでください。

**セキュリティ上の問題は公開せず、[専用の報告手順](SECURITY.md) に沿ってメールでお知らせください。**

## プロジェクト情報

- **ドキュメント**: [ロードマップと既知の問題](docs/roadmap.md) · [変更履歴](CHANGELOG.md) · [設計メモ](docs/product-notes.md) · [仕様](docs/REQUIREMENTS.md) · [テスト](docs/guide.md#開発と検証) · [ビルド](docs/build.md)
- **ライセンス**: DeepYomi 本体および同梱のイラスト（[キャラクター](docs/DeepYomi-mascot.png)・[概要図](docs/DeepYomi-overview.jpg)・[紹介イラスト](docs/DeepYomi-intro.png)・[読書の流れ](docs/DeepYomi-flow.png)）は [MIT ライセンス](LICENSE) です。[同梱ライブラリ](notices/THIRD_PARTY.md) と各 AI サービスにはそれぞれの利用条件があります。

**Acknowledgement**\
This material was reviewed and refined with the assistance of ChatGPT, Codex (OpenAI), and Gemini (Google).

Kazuma Aoyama ([kazuma-a@akamafu.com](mailto:kazuma-a@akamafu.com))
