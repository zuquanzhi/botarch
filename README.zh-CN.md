<p align="center">
  <img src="assets/hero.svg" alt="BotArch · 多个长期目标共享一组专业 Bot" width="100%">
</p>
<p align="center">
  <a href="#快速开始"><strong>快速开始</strong></a> &nbsp;·&nbsp; <a href="#offline">离线体验</a> &nbsp;·&nbsp; <a href="docs/runner.md">接入指南</a> &nbsp;·&nbsp; <a href="docs/api.md">API</a><br>
  <sub><a href="README.md">English</a>　/　<b>简体中文</b>　/　<a href="README.ja.md">日本語</a></sub>
</p>

**BotArch 让一组专业 Bot 共同推进你的长期目标。** 研究 Bot 整理反馈，编程 Bot 提出修复，写作 Bot 更新说明。几个目标同时需要同一个 Bot 时，调度器按优先级和可用容量派工。

你可以随时离开对话。下次打开工作区，已完成的成果、遇到的阻碍和需要你决定的事情都还在。

## 快速开始

让 BotArch 检查自己的仓库，看看新用户能否找到入门步骤和反馈入口。

```bash
git clone https://github.com/zuquanzhi/botarch.git
cd botarch
bash scripts/demo.sh --workspace .
```

用终端显示的地址和临时令牌打开工作区。两位 Bot 已经并行完成检查。点击 **仅批准本次**，写作 Bot 会生成 `first-run.md`，再由另一位 Bot 复核文件。退出前可在 **消息与记忆** 下载清单。即使拒绝，原来的两份检查结果也会保留。

需要 Bash、Go 1.22+、Python 3.11+ 和 Docker，支持 Linux、macOS 或 WSL。团队从项目中只接收九项检查的布尔值，无需模型密钥，也不会对外发布。按 Enter 退出并清理临时数据。

**想保留进度？** 首次就用 `bash scripts/demo.sh --workspace . --keep` 启动，下次运行同一条命令即可[继续使用原来的目标、身份和文件](docs/runner.md#keep-a-local-workspace)。

<a name="offline"></a>

> **免安装体验**　[下载项目 ZIP](https://github.com/zuquanzhi/botarch/archive/refs/heads/main.zip)，解压后双击 [`docs/try.html`](docs/try.html)，即可回放两种审批结果并下载样例。只有 Python 时，运行 `python examples/review.py . --out first-run.md` 就能为本地项目生成清单。

## 一个工作区，跟进多个目标

![工作区里的研究结果、编程建议和等待审批的写作任务](assets/workspace.png)

- **让不同的 Bot 一起做事。** 本地命令、容器、MCP 工具、A2A 服务和兼容聊天接口的 Bot 可以加入同一团队。总 Bot 可以并行派工，再汇总各分支的结果。
- **不用盯着每个进程。** 租约过期后，合格的 Bot 可以接手。缺资料时，执行者能把问题交回总 Bot。服务重启后，PostgreSQL 保留工作进度和待办。
- **把关键决定留给自己。** 限定可参与的 Bot、必须审批的能力和执行额度。记忆和文本附件默认私有，可以按身份授权、更新版本和撤销共享。

## 从试用到自己的团队

运行 `bash scripts/demo.sh --workspace --personal --keep`，[试试自己的目标](docs/personal.md#中文速用)。四个本地 Bot 分别处理反馈归类、待办排序、示例开支汇总和 Python 语法检查，共用一个写作 Bot 交付文件。无需模型或账号。

已有自己的 Bot？参考[混合团队模板](examples/mixed.toml)配置研究用的 Webhook 和写作用的聊天接口，再用 `bash scripts/demo.sh --workspace --team my-team.toml --keep` [启动自己的团队](docs/runner.md#start-your-own-team)。工作区初始为空。你提交目标后，本地总 Bot 才开始派工。

| 想做什么 | 从这里开始 |
| --- | --- |
| 给现有目标追加请求，安排下一次复查 | [目标与协作](docs/coordination.md) |
| 接入本地或远程 Bot，配置权限和额度 | [执行器指南](docs/runner.md) |
| 让 Muse 和 ChatGPT 的 Dot 领取指定目标的工作 | [连接步骤与模拟接力](docs/muse-dot.md) |
| 从 Telegram 或飞书查看指定目标的进度 | [私聊转发接入](docs/channels.md) |
| 用自己的程序领取工作、回报进度 | [HTTP API](docs/api.md) |
| 验证并发、接管和重启恢复 | [运行三组鉴权演示](docs/api.md#verification) |

控制面仅监听回环地址。执行额度按配置记账，实际费用由提供商结算。外部动作可能因重试而重复，需要执行端保证幂等。Hermes 目前只通过了[模拟 CLI 验收](docs/hermes-smoke.md)。

---

[贡献指南](CONTRIBUTING.md)　·　[反馈首次体验](https://github.com/zuquanzhi/botarch/issues/new?template=first-run.yml)　·　[测试与验证](docs/api.md#verification)　·　[MIT](LICENSE)

[![CI](https://github.com/zuquanzhi/botarch/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/zuquanzhi/botarch/actions/workflows/ci.yml)
