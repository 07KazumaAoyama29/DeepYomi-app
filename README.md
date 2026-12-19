<div align="center">
  <h1>
    <img src="docs/DeepYomi-mascot.png" width="56" align="absmiddle" alt="葉っぱをかぶり、本を読む DeepYomi のキャラクター">&nbsp;DeepYomi
  </h1>
  <p><strong>AIが答えを出す時代に、自分の頭で考えるための相棒</strong></p>
  <p>
    <a href="docs/tour.md">画面ツアー</a> ·
    <a href="docs/windows-preview.md">Windows 先行版</a> ·
    <a href="docs/linux-preview.md">Linux 先行版</a> ·
    <a href="docs/guide.md">利用ガイド</a>
  </p>
</div>

本や記事、論文などを読んでいて、こんな困りごとはありませんか？

- ふと疑問が浮かんだ
- 誰かと議論してみたくなった
- 自分の考えをうまく言葉にできなかった

DeepYomi は、そうした問いをめぐって AI と議論を深め、思考の深淵へと進んでいくのを支えるローカルアプリです。<br>
手元のブラウザで動き、メモや考察はすべて自分のパソコンに保存されます。

![DeepYomiの使い方。01 メモ・資料を入れる、02 論点ごとに分けて議題を選ぶ、03 左でAIと議論しながら右で自分の考察を書く、の3ステップ。](docs/DeepYomi-overview.jpg)

## 主な特長

- **話が枝分かれしても、最初の問いを見失わない**: 議題ごとにチャットが独立しているので、別の問いに寄り道しても、いつでも元の議論の続きを始められます。
- **普段の AI をそのまま使い、自分流に拡張できる**: ChatGPT・Claude・Codex CLI など手持ちの AI をつないで動かせ、カスタム指示や自作の Skill で対話の仕組みを自分で設計できます。
- **対話スタイルを好みに設定できる**: 「反論・批判」「問いかけ」など、目的に合わせて AI の返し方を切り替えられます。
- **論点の整理を AI に手伝ってもらえる**: 自分の疑問を登録するだけでなく、メモから新しい視点の問いを提案してもらうこともできます。

実際の使い方は [画面ツアー](docs/tour.md) でご覧いただけます（[お試し用メモ](examples/walk.md) もあります）。

## 始め方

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

ご意見・不具合は <kazuma-a@akamafu.com> までお送りください（バージョン、OS、架空のメモを使った再現手順を添えてください）。<br>
※メモや考察、認証情報は送らないでください。セキュリティ上の問題は [SECURITY.md](SECURITY.md) を参照してください。

## プロジェクト情報

- **ドキュメント**: [変更履歴](CHANGELOG.md) · [設計メモ](docs/product-notes.md) · [仕様](docs/REQUIREMENTS.md) · [既知の問題と改善候補](docs/roadmap.md) · [テスト](docs/guide.md#開発と検証) · [ビルド](docs/build.md)
- **ライセンス**: DeepYomi 本体および同梱のイラスト（[キャラクター](docs/DeepYomi-mascot.png)・[概要図](docs/DeepYomi-overview.jpg)・[紹介イラスト](docs/DeepYomi-intro.png)・[読書の流れ](docs/DeepYomi-flow.png)）は [MIT ライセンス](LICENSE) です。[同梱ライブラリ](notices/THIRD_PARTY.md) と各 AI サービスにはそれぞれの利用条件があります。

**Acknowledgement**\
This material was reviewed and refined with the assistance of ChatGPT, Codex (OpenAI), and Gemini (Google).

Kazuma Aoyama ([kazuma-a@akamafu.com](mailto:kazuma-a@akamafu.com))
