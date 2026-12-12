<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="assets/botarch-dark.svg"><img src="assets/botarch.svg" width="96" height="96" alt="BotArch 标志"></picture></p>
<h1 align="center">BotArch</h1>
<p align="center">让多个机器人分工处理工作和生活任务，长期目标的进度随时可查。</p>

[English](README.md) · [简体中文](README.zh-CN.md) · [日本語](README.ja.md)

BotArch 是自托管的多 Bot 调度器。一个长期目标可以由不同 Bot 接力，一个 Bot 也可以服务多个目标。Go 服务按能力、优先级和空闲槽位分配工作，PostgreSQL 保存目标、结果和每次领取记录。完成一个步骤后，目标仍然有效。

## 运行鉴权演示

在仓库根目录执行以下命令。需要 Bash、Go 1.22+、Python 3.11+（`python3`）和 Docker。已有本地 PostgreSQL 16 时，可以设置 `BOTARCH_TEST_DATABASE_URL` 跳过 Docker。测试账号需要建 schema 的权限。

```sh
bash scripts/demo.sh
```

默认启动仅绑定回环地址的一次性 PostgreSQL 16。每次运行都使用独立 schema、随机管理凭据和两个不同的 Bot 凭据，结束时清理。演示只用合成数据，不调用模型或线上账号。测试租约为 2 秒，正常服务默认为 30 秒。

| 顺序 | 工作目标 · 提高项目采用率（优先级 10） | 生活目标 · 每周阅读（优先级 1） |
|---|---|---|
| 先建生活目标，再建工作目标 | A 先领取反馈研究 | A 已满，B 领取并完成书单研究 |
| A 中断续租 | B 接管，A 用旧令牌写回得到 `409` | 研究结果保留 |
| 协调者按预设规则追加工作 | 只有 A 能根据研究结果撰写入门说明 | A 完成写作后领取阅读时间研究 |
| 重启服务后通过 API 复核 | 目标仍为 `active`，2 项结果、3 次领取 | 目标仍为 `active`，2 项结果、2 次领取 |

当两项工作都能交给 A 时，同一身份的两次并发领取只成功一次。每个 Bot 默认只有一个有效租约。过期任务可能重做，数据库能拒绝旧令牌，外部动作仍需自行保证幂等。

## 协作边界

长期目标是让你通过一个总 Bot 说明想达成的结果。总 Bot 跟进进度、提出下一步，调度器把工作分给合适的研究、编程、写作或生活助手。涉及方向、预算、权限或不可逆操作时，由你决定。

演示中的协调者用管理接口读取结果，把来源编号和必要信息写进下一项指令。两条接续规则由人预先编写。实际使用时仍需人工或可信客户端定义目标、能力和下一步。自动规划、跨平台对话和预算审批尚未实现。Hermes 仅完成模拟 CLI 验证。

[HTTP API 与测试](docs/api.md) · [鉴权与本地执行器](docs/runner.md) · [演示代码](demo.py) · [Hermes 验收说明](docs/hermes-smoke.md)
