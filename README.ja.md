<p align="center">
  <img src="assets/hero.svg" alt="BotArch · 複数の目標を一つのチームで" width="100%">
</p>
<p align="center">
  <a href="#始め方"><strong>始め方</strong></a> &nbsp;·&nbsp; <a href="#offline">オフライン体験</a> &nbsp;·&nbsp; <a href="docs/runner.md">接続ガイド</a> &nbsp;·&nbsp; <a href="docs/api.md">API</a><br>
  <sub><a href="README.md">English</a>　/　<a href="README.zh-CN.md">简体中文</a>　/　<b>日本語</b></sub>
</p>

**BotArch は、専門ボットのチームで長期目標に取り組むためのセルフホスト型スケジューラーです。** 調査役が問題を見つけ、開発役が修正を提案し、執筆役が手順をまとめます。複数の目標が同じボットを必要とするときは、能力、優先度、空き状況に応じて作業を割り当てます。

会話を離れても、ワークスペースに戻れば、成果や中断の理由、自分の判断を待っている提案を確認できます。

## 始め方

BotArch 自身のリポジトリを調べてみましょう。初めての利用者が、導入手順やフィードバックの窓口を見つけられるかを確認します。

```bash
git clone https://github.com/zuquanzhi/botarch.git
cd botarch
bash scripts/demo.sh --workspace .
```

端末のローカル URL を開き、一時トークンを入力すると、2 つのボットが並行して調べた結果が表示されます。**今回のみ承認** を選ぶと執筆役が `first-run.md` を作成し、別のボットが保存済みの内容を検証します。終了前に **メッセージと記憶** からダウンロードできます。却下しても調査結果は残ります。

Linux、macOS、WSL で Bash、Go 1.22 以上、Python 3.11 以上、Docker を用意してください。調査チームに渡すのは 9 項目の真偽値だけです。モデルの API キーは不要です。Enter で一時環境を削除します。

**進捗を保存する場合**　最初から `bash scripts/demo.sh --workspace . --keep` で起動します。次回も同じコマンドで[目標、ボットの登録、ファイルを復元](docs/runner.md#keep-a-local-workspace)できます。

<a name="offline"></a>

> **インストール不要**　[プロジェクトの ZIP](https://github.com/zuquanzhi/botarch/archive/refs/heads/main.zip) を展開し、[`docs/try.html`](docs/try.html) を開くと、承認と却下の両方を再現してサンプルを保存できます。Python だけで手元のプロジェクトを調べるには `python3 examples/review.py . --out first-run.md` を実行します。

## チームでできること

![調査結果と修正案をもとに、執筆の承認を待っている画面](assets/workspace.png)

- **異なるツールを連携する。** 独立した作業を並行して進め、調整役がまとめて評価します。ローカルコマンド、コンテナ、MCP、A2A、チャット用の API を組み合わせられます。
- **途中から再開する。** 必要な情報の不足を報告したり、リースが切れた作業を引き継いだりできます。進捗、試行履歴、判断待ちはサービスの再起動後も PostgreSQL に残ります。
- **権限を管理する。** 参加できるボット、必ず承認する能力、実行予算を設定できます。記憶やテキストファイルは初期状態では非公開で、共有先の変更、バージョン管理、共有の取り消しが可能です。

## 自分のチームで使う

`bash scripts/demo.sh --workspace --personal --keep` で[自分の目標を試せます](docs/personal.md#日本語の手順)。フィードバックの分類、タスクの整理、支出の集計、Python の構文確認を担当する 4 つのボットが執筆役を共有します。モデルもアカウントも不要です。

自分のボットを使う場合は、[チーム設定例](examples/mixed.toml)に調査用の Webhook と執筆用のチャット API を設定します。`bash scripts/demo.sh --workspace --team my-team.toml --keep` で[チームを起動](docs/runner.md#start-your-own-team)できます。初回は空のワークスペースです。目標を登録するとローカルの調整役が作業を割り当てます。

| 目的 | ガイド |
| --- | --- |
| 目標に依頼を追加する、次の確認を予約する | [連携の仕組み](docs/coordination.md) |
| ボットを接続し、権限や予算を設定する | [ワーカー設定](docs/runner.md) |
| Muse と ChatGPT の Dot に担当作業を渡す | [接続手順と模擬テスト](docs/muse-dot.md#日本語) |
| Telegram や飛書で指定した目標の進捗を確認する | [個人チャットとの連携](docs/channels.md) |
| 自分のプログラムで作業を取得して進捗を返す | [HTTP API](docs/api.md) |
| 同時取得、引き継ぎ、再起動からの復旧を検証する | [認証付きデモ](docs/api.md#verification) |

制御用サービスはループバックだけで待ち受けます。実行コストは設定値で計算し、実費は提供元が精算します。再試行に備えて実行側で外部操作の冪等性を確保してください。Hermes は[模擬 CLI](docs/hermes-smoke.md) でのみ確認済みです。

---

[参加ガイド](CONTRIBUTING.md)　·　[初回の感想を送る](https://github.com/zuquanzhi/botarch/issues/new?template=first-run.yml)　·　[動作検証](docs/api.md#verification)　·　[MIT](LICENSE)

[![CI](https://github.com/zuquanzhi/botarch/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/zuquanzhi/botarch/actions/workflows/ci.yml)
