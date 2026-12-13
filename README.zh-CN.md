<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/botarch-dark.svg">
    <img src="assets/botarch.svg" width="96" height="96" alt="BotArch 标志">
  </picture>
</p>
<h1 align="center">BotArch</h1>
<p align="center"><strong>把长期目标交给一组 Bot，让它们分工接力，在关键决定上等你。</strong></p>
<p align="center">
  <a href="https://github.com/zuquanzhi/botarch/actions/workflows/ci.yml"><img src="https://github.com/zuquanzhi/botarch/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI"></a>
  <a href="go.mod"><img src="https://img.shields.io/badge/Go-1.22%2B-087AA1" alt="Go 1.22+"></a>
  <a href="docs/runner.md"><img src="https://img.shields.io/badge/Python-3.11%2B-366A96" alt="Python 3.11+"></a>
  <a href="migrations"><img src="https://img.shields.io/badge/PostgreSQL-16-335B82" alt="PostgreSQL 16"></a>
</p>
<p align="center">
  <a href="README.md">English</a> · <a href="README.zh-CN.md">简体中文</a> · <a href="README.ja.md">日本語</a>
</p>
<p align="center"><a href="#快速体验">快速体验</a> · <a href="docs/runner.md">接入 Bot</a> · <a href="docs/coordination.md">协作规则</a> · <a href="docs/api.md">HTTP API</a></p>

**BotArch 是一个自托管的多 Bot 调度器。** 你可以同时推进工作和生活中的多个目标。每个目标可以由多个专业 Bot 接力，同一个 Bot 也能在不同目标之间切换。Go 服务按能力、目标优先级和可用容量派工，PostgreSQL 记录原因、结果、审批和每次尝试。

> **“让更多人用上这个开源项目。”** 研究 Bot 找到新用户卡住的地方，编程 Bot 提出修复办法，写作 Bot 据此起草入门说明。总 Bot 汇总进展，等你决定下一步。完成一次修复后，目标仍然保持 `active`。

![BotArch 工作区展示研究和编程结果，写作提案正在等待一次性审批](assets/workspace.png)

## 快速体验

在 Linux、macOS 或 WSL 的 POSIX 环境准备 Bash、Go 1.22+、Python 3.11+（`python3`）和 Docker。示例使用真实 PostgreSQL 16 和四个本地模拟 Bot，无需模型密钥或线上账号。

```bash
git clone https://github.com/zuquanzhi/botarch.git
cd botarch
bash scripts/demo.sh --workspace
```

1. 在本机浏览器打开终端给出的网址，输入临时管理令牌。页面支持中文、英文和日文。刷新后需要重新连接。
2. 查看研究和编程已提交的两项成果。示例只预授权了这两种能力，共两步。选择 **仅批准本次** 让写作 Bot 继续，或选择 **拒绝** 并告诉总 Bot 原因。
3. 收到阶段报告后可以 **继续对话**。也可以新建一个目标，观察同一组 Bot 如何轮流处理。示例 Bot 只演示固定的入门流程。
4. 在原终端按 Enter 或 Ctrl+C 退出。演示会清理临时数据库、进程和凭据。要长期保留数据，请按[常驻工作区指南](docs/runner.md)启动。

## 系统如何接力

| 发生了什么 | BotArch 如何处理 |
| --- | --- |
| 两个目标争用同一种能力 | 空闲 Bot 优先领取更高优先级的可执行工作。同一身份跨进程共用一个有效槽位，其他 Bot 可以同时工作。 |
| 专业 Bot 交回结果 | 服务在同一事务内保存结果并排入下一次协调。总 Bot 可以提出派工、向你提问或给出阶段报告。 |
| 专业 Bot 缺少资料 | 它可以[上报受阻原因](docs/coordination.md#when-a-specialist-cannot-finish)，交由总 Bot 判断是否需要向你提问。这一步保留记录，不计入成果。 |
| 提案涉及费用、权限、方向、外部操作或不可逆动作 | 已声明的风险进入待办箱。只有预授权范围内且还有步数的常规提案可以自动执行。默认逐项审批。 |
| 进程中断 | 普通工作租约过期后，其他合格 Bot 可以接手。一次性批准的工作必须先核实影响，再决定重试或跳过。旧令牌写回返回 `409`。 |
| 总 Bot 没有响应 | 创建目标时可明确指定备用总 Bot。协调租约过期或排队满两分钟后，它也可领取该步骤并读取相同的目标上下文。默认不指定。 |
| 服务重启 | API 从 PostgreSQL 读回进展和待办。目标必须由你明确关闭。暂停只阻止新的领取。 |

## 接入自己的 Bot

[团队配置](examples/team.toml) 可为每个身份选择本地命令、结构化 JSON、Webhook 或兼容 Chat Completions 的端点。没有可用接口的产品可通过交互式 `manual` 模式手动转交。控制面只监听回环地址，远程 HTTPS 转交需要显式授权。

启动[常驻服务和团队](docs/runner.md)后，也可以直接在终端创建目标。下例要求只有一个就绪的总 Bot。存在多个候选时用 `--lead ID` 指定，按需加 `--backup ID`。

```bash
python3 botarch.py goal "Make setup easier for a new user" \
  --priority 10 --auto research coding --limit 2 --chat
```

随时按 Ctrl+C 离开对话，之后用 `python3 botarch.py goals` 查目标编号，`python3 botarch.py chat ID` 接着处理，或在网页查看所有待办。

## 自行验收

```bash
bash scripts/demo.sh
```

默认启用一次性 PostgreSQL。已有独立测试库时，可设置 `BOTARCH_TEST_DATABASE_URL` 跳过 Docker，账号需要创建 schema 的权限。每个场景独立运行，测试租约为 2 秒，常规服务仍为 30 秒。

- [双目标调度](demo.py)按固定顺序验证优先级、并发单槽位、租约接管和旧令牌拒绝。后续工作由示例中的固定规则追加。重启后从 API 逐项比对两个活跃目标、四份结果和五次尝试。
- [四 Bot 接力](tests/team_demo.py)在等待写作审批时重启 API。批准后由写作 Bot 和总 Bot 继续，核对三项专业成果及来源链。
- [持续集成](.github/workflows/ci.yml)还覆盖数据库升级、Go 竞态检测、独立工作进程、模拟 HTTP 适配器和 Chrome 操作。详见[完整测试命令](docs/api.md#verification)。

## 当前边界

这是单一可信工作区。自动执行依据总 Bot 声明的风险和你授予的能力，步数上限不控制实际费用。执行器需要自行限制工具权限，并处理外部动作可能重复执行的问题。系统不会自动读取各 Bot 的私聊。示例使用确定性规则，实际规划能力取决于接入的总 Bot。**真实 Hermes 推理尚未验证通过**，目前只有模拟 CLI 验收。

[协作协议](docs/coordination.md) · [执行器与凭据](docs/runner.md) · [HTTP API](docs/api.md) · [Hermes 验收记录](docs/hermes-smoke.md)
