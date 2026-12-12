# 在 Ubuntu 上做一次 Hermes 验收

**验收状态**　已通过本地 PostgreSQL 和模拟 CLI 验收。真实 Hermes 推理尚未验证通过。此前广州主机的冷启动停在依赖安装阶段，超时原因尚未确认。下面的成功输出仅作验收标准。只验证调度和接管可运行 [离线演示](../README.zh-CN.md)，无需模型密钥。

在 BotArch 工作副本根目录运行。需要 Bash、Python 3.11+、可用的本机 Docker Engine、当前用户运行 Docker 的权限，以及现有 Hermes CLI（核对版本 `4d40213`）。无需安装 Go。Docker 需要空间拉取 Go 和 PostgreSQL 镜像，构建器需要下载 go.mod 声明的模块。真实推理需要能从主机访问 DeepSeek 官方接口、有余额且可使用 `deepseek-flash` 的独立测试密钥。可单独创建、限额，验收后撤销。请勿使用日常 Hermes 账号的密钥。

```sh
bash scripts/hermes-smoke.sh
```

在终端的隐藏输入提示中输入专用密钥。默认 CLI 路径为 `/home/ubuntu/.local/bin/hermes`，可通过 `HERMES_BIN` 指定其他绝对路径。脚本只运行一次，最长执行时间 90 秒。模型会收到固定的合成指令 `Return exactly BOTARCH-SMOKE-2026`。以下为验收成功时的输出示例，编号以实际结果为准：

```text
claim bot=1 item=1 attempts=1
completion stdout=BOTARCH-SMOKE-2026
goal status=active completed=1
```

三行都来自持久化进度的校验：领取者、领取次数、完成时间、返回值和目标状态必须同时匹配。CLI 未成功退出、输出有额外文字或租约失效都会使验收失败。服务不保存不匹配的输出。

**主机资源与清理。** 先在单核、640 MiB 上限的 Docker 构建器中串行生成 Linux 二进制，再启动单独命名、240 MiB 上限的 PostgreSQL 16 容器。两个阶段错开。主机仍需为操作系统、Docker 和现有 Hermes 进程留出可用内存。数据库和 API 都只绑定回环地址，默认自动选端口，也可指定空闲的 `BOTARCH_SMOKE_PG_PORT` 和 `BOTARCH_SMOKE_API_PORT`。退出或 Ctrl-C 时按本次容器 ID、进程 PID 清理测试实例、匿名卷和临时目录。镜像保留在 Docker 缓存中。脚本无需修改 systemd 或防火墙。

**执行边界。** 子进程使用临时 HOME 和 HERMES_HOME，仅接收专用的 `DEEPSEEK_API_KEY` 和最小运行环境。管理员及机器人凭据不会传给 Hermes。固定参数选择内置 DeepSeek 提供商（官方 API 位于 `https://api.deepseek.com`）、Flash 模型、safe mode 和仅含澄清提问的 `clarify` 工具集。命令和地址均不从任务内容解析。safe mode 禁用用户配置与第三方扩展；临时目录本身不限制当前 Unix 用户的文件读取或网络权限，只应使用可信的 Hermes 安装。运行真实推理将产生提供商费用。

验收脚本通过本机 PostgreSQL、HTTP 服务和模拟 CLI 验证；广州主机上的 Docker 构建和真实模型回复需由操作者验证。[Hermes 提供商](https://hermesagent.com/docs/integrations/providers) · [该版本的 CLI 参数](https://github.com/NousResearch/hermes-agent/blob/4d40213/hermes_cli/_parser.py) · [该版本的工具集](https://github.com/NousResearch/hermes-agent/blob/4d40213/tools/toolsets.py) · [DeepSeek 模型与端点](https://api-docs.deepseek.com/)
