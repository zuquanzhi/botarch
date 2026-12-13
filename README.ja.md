<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/botarch-dark.svg">
    <img src="assets/botarch.svg" width="96" height="96" alt="BotArch のロゴ">
  </picture>
</p>
<h1 align="center">BotArch</h1>
<p align="center"><strong>長期目標をボットのチームに任せ、重要な判断は自分の手で。</strong></p>
<p align="center">
  <a href="https://github.com/zuquanzhi/botarch/actions/workflows/ci.yml"><img src="https://github.com/zuquanzhi/botarch/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI"></a>
  <a href="go.mod"><img src="https://img.shields.io/badge/Go-1.22%2B-087AA1" alt="Go 1.22+"></a>
  <a href="docs/runner.md"><img src="https://img.shields.io/badge/Python-3.11%2B-366A96" alt="Python 3.11+"></a>
  <a href="migrations"><img src="https://img.shields.io/badge/PostgreSQL-16-335B82" alt="PostgreSQL 16"></a>
</p>
<p align="center">
  <a href="README.md">English</a> · <a href="README.zh-CN.md">简体中文</a> · <a href="README.ja.md">日本語</a>
</p>
<p align="center"><a href="#クイックスタート">クイックスタート</a> · <a href="docs/runner.md">ボットの接続</a> · <a href="docs/coordination.md">連携の仕組み</a> · <a href="docs/api.md">HTTP API</a></p>

**BotArch は長期目標のためのセルフホスト型スケジューラーです。** 複数のボットが一つの目標に向けて作業を引き継ぎ、一つのボットが複数の目標を担当できます。Go サービスが能力、優先度、空き状況に合わせて作業を割り当て、PostgreSQL が理由、成果、判断、実行履歴を記録します。

> **「このオープンソースプロジェクトをもっと多くの人に使ってほしい」**。調査役が初めて使う人のつまずきを見つけ、開発役が修正案を出し、執筆役が導入手順をまとめます。調整役が経過を報告した後も、目標は `active` のままです。

![調査と開発の成果、執筆の承認待ちを表示した BotArch の画面](assets/workspace.png)

## クイックスタート

Linux、macOS、WSL などの POSIX 環境で Bash、Go 1.22 以上、Python 3.11 以上（`python3`）、Docker を用意します。実際の PostgreSQL 16 と 4 つのローカル模擬ボットを使います。モデルの API キーや外部アカウントは不要です。

```bash
git clone https://github.com/zuquanzhi/botarch.git
cd botarch
bash scripts/demo.sh --workspace
```

1. 端末に表示されたローカル URL を開き、一時的な管理トークンを入力します。画面は日本語、英語、簡体字中国語に対応しています。再読み込みすると再接続が必要です。
2. 調査と開発の成果を確認します。この 2 種類の作業だけが合計 2 回まで事前承認されています。**今回のみ承認** で執筆に進むか、**却下** を選んで調整役に理由を伝えます。
3. 報告を受けたら **追加の依頼** を送れます。別の目標を作成して、同じチームで分担する様子も確認できます。模擬ボットは導入手順の改善という固定のシナリオで動きます。
4. 元の端末で Enter または Ctrl+C を押すと、一時データベース、プロセス、認証情報を片付けます。データを残すには[常設ワークスペースの手順](docs/runner.md)をご覧ください。

## 作業を引き継ぐ仕組み

| 状況 | BotArch の動作 |
| --- | --- |
| 複数の目標が同じ能力を必要とする | 空きのあるボットは優先度の高い作業から取得します。同じ登録情報を使うプロセスが同時に持てる有効なリースは合計 1 件です。別のボットは並行して作業できます。 |
| 専門ボットが成果を返す | 成果の保存と次の調整作業の登録を同じトランザクションで行います。調整役は次の作業を提案するか、質問または報告を返します。 |
| 専門ボットに必要な情報が足りない | [中断の理由を報告](docs/coordination.md#when-a-specialist-cannot-finish)して調整役に判断を戻せます。履歴には残りますが、完了件数には含まれません。 |
| 費用、権限、方針変更、外部操作、取り消せない処理が関わる | 申告されたリスクは受信箱に届きます。事前承認した通常作業だけが指定回数まで自動実行されます。既定では毎回承認が必要です。 |
| ワーカーが停止する | 通常の作業は期限切れ後に別の適任ボットが取得できます。個別承認済みの作業は、影響を確認してから再試行またはスキップします。古いトークンによる提出は `409` になります。 |
| 調整役が応答しない | 目標作成時に予備の調整役を指定できます。リース失効後または 2 分間の待機後に同じ目標の履歴を受け取れるため、信頼できる相手だけを指定します。 |
| サービスが再起動する | API は PostgreSQL から進捗と承認待ちを読み出します。一時停止は新しい作業の取得を止めます。目標の終了は利用者が決めます。 |

## 自分のボットを接続する

[チーム設定](examples/team.toml)でローカルコマンド、構造化 JSON、Webhook、Chat Completions 互換のエンドポイントを組み合わせられます。API のない製品には対話式の `manual` モードを使えます。制御用サービスはループバックだけで待ち受けます。リモート HTTPS への転送には明示的な許可が必要です。

[常設サービスとワーカー](docs/runner.md)を起動した後は、端末からも目標を作成できます。次の例では利用可能な調整役が 1 つあると想定しています。複数の場合は `--lead ID` で選び、必要なら `--backup ID` を追加します。

```bash
python3 botarch.py goal "Make setup easier for a new user" \
  --priority 10 --auto research coding --limit 2 --chat
```

Ctrl+C で対話を離れ、`python3 botarch.py goals` で番号を調べ、`python3 botarch.py chat ID` で再開できます。すべての目標の判断待ちは Web の受信箱で確認できます。

## 動作の検証

```bash
bash scripts/demo.sh
```

既定で一時的な PostgreSQL を起動します。スキーマを作成できるテスト用接続先を `BOTARCH_TEST_DATABASE_URL` に指定すれば Docker は不要です。各シナリオは独立して実行されます。自動デモのリースは 2 秒、通常のサービスでは 30 秒です。

- [2 つの目標と 2 つのボット](demo.py)で優先順位、同時取得、引き継ぎ、古いトークンの拒否を確認します。後続作業はクライアントの固定ルールで追加します。再起動後に API から継続中の目標 2 件、成果 4 件、取得履歴 5 件を照合します。
- [4 つのボットによる連携](tests/team_demo.py)では執筆の承認待ちで API を再起動し、承認後に執筆役と調整役が再開します。専門ボットの成果 3 件と作業のつながりを検証します。
- [CI](.github/workflows/ci.yml) ではデータベースの移行、Go の競合検出、独立プロセス、模擬 HTTP 接続、Chrome での操作も確認します。[検証コマンド](docs/api.md#verification)をご覧ください。

## 現在の範囲

信頼できる単一のワークスペースを想定しています。自動実行は調整役が申告したリスクと利用者が許可した能力に基づきます。回数制限で実費は制限できません。実行側でツールの権限と外部操作の冪等性を管理してください。ボット間で私的なチャットを自動的に取り込むことはありません。デモは固定ルールで動き、実際の計画能力は接続する調整役に依存します。**実際の Hermes による推論は未検証です。** テストでは模擬 CLI を使っています。

[連携プロトコル](docs/coordination.md) · [ワーカーと認証情報](docs/runner.md) · [HTTP API](docs/api.md) · [Hermes の検証手順](docs/hermes-smoke.md)
