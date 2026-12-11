<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="assets/botarch-dark.svg"><img src="assets/botarch.svg" width="96" height="96" alt="BotArch のロゴ"></picture></p>
<h1 align="center">BotArch</h1>
<p align="center">仕事や暮らしの長期目標を、複数のボットで分担するためのスケジューラー。</p>

[English](README.md) · [简体中文](README.zh-CN.md) · [日本語](README.ja.md)

専門の異なるボットを自分の環境で動かしたい開発者向けのツールです。HTTP で目標と作業項目を登録すると、ボットが自分に合った作業を引き受けます。目標、担当履歴、成果は PostgreSQL に残り、再起動後も参照できます。現在は単一の信頼済みワークスペースで動く Go の開発用プロトタイプで、デモには模擬ボットを使います。

## 二つの目標と作業の引き継ぎ

| デモの流れ（模式図） | 仕事の目標 · 優先度 10 | 暮らしの目標 · 優先度 1 |
|---|---|---|
| A と B は要約を担当できる | A が先に取得 | 続いて B が取得 |
| C の担当は作図のみ | C に該当する作業はない | B が要約を提出 |
| A が応答しなくなる | 30 秒後にリースが切れ、B が引き継ぐ | 目標は継続 |

A が古いリーストークンで提出すると `409` が返ります。B が提出した結果と 2 回の担当履歴は保存され、仕事の目標には次の作業を追加できます。

## ローカルで試す

リポジトリのルートで実行します。Go 1.22 以降、PostgreSQL 16 を起動するための Docker、Python 3.11 以降が必要です。`BOTARCH_MODE=dev` は `127.0.0.1:8080` で認証なしの HTTP サービスを起動します。ローカルのクライアントは任意のボットとして操作できます。

```sh
docker run -d --name botarch-dev -p 127.0.0.1:5432:5432 -e POSTGRES_PASSWORD=localdev -e POSTGRES_DB=botarch postgres:16
until docker exec botarch-dev pg_isready -U postgres -d botarch; do sleep 1; done
export DATABASE_URL='postgres://postgres:localdev@127.0.0.1:5432/botarch?sslmode=disable'
BOTARCH_MODE=dev go run .
```

サービスを起動したまま、同じディレクトリで別のターミナルを開きます。デモごとに新しいデータベースを用意してください。リースが切れて作業が引き継がれるまで約 30 秒かかります。

```sh
python3 demo.py
```

[HTTP API・既存データベースの利用・テスト（英語）](docs/api.md) · [デモのコード](demo.py)

**今後の予定**には、認証、Hermes・Muse・Dot との連携、目標の一時停止や終了の操作が含まれます。
