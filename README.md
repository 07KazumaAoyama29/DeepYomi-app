<img align="right" src="docs/DeepYomi-mascot.png" width="144" alt="葉っぱをかぶり、本を読む DeepYomi のキャラクター">

# DeepYomi

**一冊の本に、いくつもの対話と一つの考察。**

DeepYomi は、本や記事を読んで生まれた問いを AI と掘り下げ、自分の言葉で考察を書く読書アプリです。手元のブラウザで動き、タイトルと短いメモがあれば始められます。

[画面で見る読書の流れ](docs/tour.md) · [紹介 PDF](docs/DeepYomi.pdf) · [Windows 先行版](https://github.com/07KazumaAoyama29/DeepYomi-app/releases/tag/v0.2.0-preview.2) · [Linux 先行版](https://github.com/07KazumaAoyama29/DeepYomi-app/releases/tag/v0.2.0-preview.3) · [利用ガイド](docs/guide.md)

![DeepYomiの使い方。読書メモを登録し、論点ごとにカードに分け、問いごとにAIと対話しながら、一冊の考察を自分の言葉で書きます。](docs/DeepYomi-overview.jpg)

## 話が枝分かれしても、最初の問いに戻れる

> 旅先のパン屋の青いひさしは描けるのに、毎朝通る駅前の店が何色か、私は知らない。

この一節を読んで「初めて見る景色だから、よく覚えているのかな」と思った。ところが、近所にある時計屋の赤い扉は、目を閉じても思い出せる。どうしてだろう。

**左に、問いごとの対話。右に、一冊で共通の考察。** 「旅先の記憶」について話す途中で「行きと帰りの違い」に寄り道しても、最初の問いに戻れば、さっきの会話の続きから話せます。

![実際の対話画面。左ではパン屋と時計屋の共通点を問い、右では二つの議題を通じた気づきを書いている](docs/dialogue.png)

*架空の随筆『遠回りの地図』と紹介用の対話例を使った画面です。*

パン屋は宿へ曲がる目印。時計屋は友人との待ち合わせ場所。二つの問いを行き来するうちに、最初の仮説が少し変わりました。

> 私が覚えていたのは、何かを探すときの目印だった。

[この読書を画面で追う](docs/tour.md) · [同じメモで試す](examples/walk.md)

## 自分の読み方に合わせる

- **問いを選ぶ。** 自分の疑問をそのまま登録できます。AI にメモを渡すと、見落としていた視点からも問いが届きます。
- **自分の読みを試す。** 「反論・批判」や「問いかけ」など、対話の進め方を選べます。「私の解釈に合わない箇所を一つ挙げて」といった指示を、毎回の対話に適用することもできます。
- **読み返す。** 考察と対話ログは別々に Markdown で書き出せます。読了時には、作品と、その本を読んで考えた時間に、それぞれ星をつけられます。

## Windows で始める

**[Windows 先行版 v0.2.0-preview.2 をダウンロード](https://github.com/07KazumaAoyama29/DeepYomi-app/releases/tag/v0.2.0-preview.2)**（Windows x64）

未署名のため警告が表示されたり、起動が制限されたりする場合があります。配布元を確認できない場合は実行せず、保護機能は無効にしないでください。ダウンロード前に [Windows 版の追加条件と起動手順](docs/START.md) を確認し、条件に同意する場合のみご利用ください。

1. 先行版の ZIP と `DeepYomi-Check.html` を保存します。HTML をブラウザで開き、「ZIP を選ぶ」で配布用 ZIP を指定します。**「一致しました」と表示されたら**、ZIP をすべて展開し、`DeepYomi.exe` を開きます。Python や Node.js のインストールは不要です。
2. 初回は同梱の Microsoft のコードに関する条件を確認し、同意する場合は「はい」を選びます。「いいえ」を選ぶとアプリは終了します。ブラウザが開いたら、アプリの外に用意した保存先フォルダを指定します。起動時の端末は開いたままにします。
3. 「＋ 資料登録」でタイトルとメモを入力し、「保存して議題一覧へ」→「＋ 手動追加」で最初の問いを登録します。同梱の `examples/walk.md` を使って、**ログインせずに考察まで書けます。**
4. 終了時は考察の「保存済み」を確認し、タブを閉じて起動時の端末で **Ctrl+C** を押します。

[ZIP の照合方法と動作確認の範囲](docs/windows-preview.md)

## Linux で始める

**[Linux 先行版 v0.2.0-preview.3 をダウンロード](https://github.com/07KazumaAoyama29/DeepYomi-app/releases/tag/v0.2.0-preview.3)**（Ubuntu 22.04 デスクトップ向け）

端末で `uname -m` を実行します。`x86_64` なら x86_64 版、`aarch64` なら arm64 版を選び、`.tar.gz` と同名の `.sha256` を保存してください。[照合と展開の手順](docs/linux-preview.md) に沿って展開し、DeepYomi フォルダで `./DeepYomi` を実行します。Python と Node.js の追加インストールは不要です。

**実機のデスクトップでの操作は未確認です。** 両 CPU とも Ubuntu 22.04 で起動・保存・再起動とブラウザ操作を自動検証しました。既定ブラウザの自動起動、日本語 IME、ChatGPT の実際の認可と資格情報の保存、各 AI への実接続、他のディストリビューションでの動作は未確認です。

## ソースから起動する

[Windows・macOS・Linux のセットアップ手順](docs/guide.md#ソース版を使う場合)を参照してください。Mac アプリは検証中で、配布ファイルはまだありません。

## AI と読書データ

記録は選んだフォルダの `DeepYomiData` に平文で保存します。**AI を使うと、操作に応じてメモ、考察、会話、本文、添付などが選択したサービスに送信されます。** Web 検索では検索語も外部に送られます。

初期選択は ChatGPT（公式 OAuth）です。「保存先・AI設定」から本人のアカウントで認可します。Codex CLI、OpenAI API、Claude API も選べます。ChatGPT はプランの利用枠を使い、各社の API は別途料金がかかります。

[送信内容と接続の解除](docs/privacy.md) · [AI 接続の手順](docs/guide.md#ai接続を選ぶ) · [保存と復元](docs/guide.md#保存と復元)

## 問い合わせ

ご意見・不具合は <kazuma-a@akamafu.com> まで。バージョン、OS、架空のメモを使った再現手順を添えてください。読書記録や認証情報は送らないでください。[セキュリティ上の問題の報告](SECURITY.md)

## プロジェクト情報

[変更履歴](CHANGELOG.md) · [設計メモ](docs/product-notes.md) · [仕様](docs/REQUIREMENTS.md) · [既知の問題と改善候補](docs/roadmap.md) · [テスト](docs/guide.md#開発と検証) · [ビルド](docs/build.md)

DeepYomi 本体、[キャラクター](docs/DeepYomi-mascot.png)、[紹介イラスト](docs/DeepYomi-intro.png)、[読書の流れのイラスト](docs/DeepYomi-flow.png) は [MIT ライセンス](LICENSE) です。[同梱ライブラリ](notices/THIRD_PARTY.md) と各 AI サービスにはそれぞれの利用条件があります。

**Acknowledgement**\
This material was reviewed and refined with the assistance of ChatGPT and Codex (OpenAI).

Kazuma Aoyama([kazuma-a@akamafu.com](mailto:kazuma-a@akamafu.com))
