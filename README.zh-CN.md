<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="assets/botarch-dark.svg"><img src="assets/botarch.svg" width="96" height="96" alt="BotArch 标志"></picture></p>
<h1 align="center">BotArch</h1>
<p align="center">让多个机器人分工处理工作和生活任务，长期目标的进度随时可查。</p>

[English](README.md) · [简体中文](README.zh-CN.md) · [日本語](README.ja.md)

BotArch 是一个可自托管的调度器。开发者通过 HTTP 创建目标、添加待办事项，机器人按能力领取任务。目标、每次领取记录和最终结果都保存在 PostgreSQL 中，服务重启后可以接着做。目前提供 Go 本地开发原型，演示使用单个可信工作区和模拟机器人。

## 一次任务交接

| 演示示意 | 工作目标 · 优先级 10 | 生活目标 · 优先级 1 |
|---|---|---|
| A 和 B 都能写摘要 | A 先领取工作任务 | B 随后领取生活任务 |
| C 只会绘图 | 没有 C 能接的任务 | B 提交摘要 |
| A 中途离线 | 30 秒后租约到期，B 接手 | 目标继续保留 |

此时 A 用旧令牌提交会收到 `409`。B 提交成功后，可以查到摘要和两次领取记录。工作目标仍然有效，还能继续添加任务。

## 在本机运行

在仓库根目录执行以下命令。需要 Go 1.22+、Docker（用于启动 PostgreSQL 16）和 Python 3.11+。`BOTARCH_MODE=dev` 会在 `127.0.0.1:8080` 开启无认证 HTTP 服务，本机客户端可以任意机器人的身份提交请求。

```sh
docker run -d --name botarch-dev -p 127.0.0.1:5432:5432 -e POSTGRES_PASSWORD=localdev -e POSTGRES_DB=botarch postgres:16
until docker exec botarch-dev pg_isready -U postgres -d botarch; do sleep 1; done
export DATABASE_URL='postgres://postgres:localdev@127.0.0.1:5432/botarch?sslmode=disable'
BOTARCH_MODE=dev go run .
```

保持服务运行，在同一目录打开第二个终端。每次演示请使用全新的数据库，任务交接需要等约 30 秒。

```sh
python3 demo.py
```

[HTTP API、已有数据库的接入方式与测试（英文）](docs/api.md) · [演示脚本](demo.py)

**后续计划**包括身份认证、Hermes、Muse 和 Dot 的适配器，以及暂停或结束目标的操作。
