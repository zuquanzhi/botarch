# Try your own goals with local workers

[English](#start-a-team) · [简体中文](#中文速用) · [日本語](#日本語の手順) · [Connect other bots](runner.md)

## Start a team

Use Bash, Go 1.22+, POSIX Python 3.11+ and Docker. From the repository root, run the following command.

```bash
bash scripts/demo.sh --workspace --personal --keep
```

The first run creates an empty, authenticated workspace. Open the printed loopback URL and follow the terminal instructions to read the private token. Choose **New goal → Try a local example**. The form fills in a title and a small sample. You can edit them before submitting. No example grants automatic permission.

One [team](../examples/personal.toml) has a coordinator, four analysts and a shared writer. The coordinator routes on the title. The specialists use [local rules](../examples/personal_bot.py) and only process text you supply. There are no model calls, external accounts or messages. Results and the input you submit are saved locally. Use synthetic or redacted samples.

| Goal title | Starting input | What you get |
| --- | --- | --- |
| Group user feedback | One comment per line | Topic counts using the first matching keyword group, with ties ordered by first appearance |
| Plan weekend tasks | One task per line with optional `P1`, `P2` or `P3` | Stable priority order, with unmarked tasks at P2 and `[x]` entries excluded |
| Total sample expenses | One `category,amount` per line | Exact category totals for nonnegative amounts with up to two decimal places in one unit |
| Check Python syntax | A short Python snippet | Parse error line or function and docstring counts. The snippet is never executed. |

Inputs are limited to 24 nonempty lines and 1,200 UTF-8 bytes in this example. If the title is ambiguous, put one of `feedback`, `tasks`, `expenses` or `python` alone on the first line and the data below it. A missing or invalid input prompts for clarification. Two blocked attempts stop the round. The calculations have no bank, trading or payment integration.

## Get a result

1. Approve the analyst step in the workspace. After its result arrives, review the proposal for `local.write`.
2. Approve the writing step. Open **Messages & memory** to download the private Markdown file. Each round leaves the goal active.
3. Choose **Follow up** on the same goal to submit another batch. The report can include the previous round's summary. A second goal can use the same writer, with one live lease across both goals.
4. Press Enter to stop. Run the same launch command to reopen the goal history and files. This preset uses `.botarch/personal` and its own named database volume. To discard the workspace on exit, omit `--keep` from the start.

To avoid repeated approvals for a trusted team, explicitly allow its analyst capability and `local.write` under **Preauthorized capabilities**. Two successful steps use two grants. A blocker can consume an additional step. Inspect the roles and restrict eligible identities under **Scheduling and access** if other bots use the same skills. [Approval and budget rules](coordination.md) apply throughout.

## Use the CLI

In a second private terminal, while the retained team is running, this example authorizes two routine steps for one batch. It assumes the default state path and one trusted supervisor team.

```bash
state=".botarch/personal"
export BOTARCH_URL="http://127.0.0.1:$(cat "$state/port")"
export BOTARCH_ADMIN_TOKEN="$(cat "$state/admin")"
python3 botarch.py goal "Total sample expenses" --kind life --lead auto \
  --request $'Books,24.50\nTravel,5.60\nBooks,10.00' \
  --auto local.expenses local.write --limit 2
python3 botarch.py overview
unset BOTARCH_ADMIN_TOKEN
```

The final report totals 40.10. The file contains 34.50 for Books and 5.60 for Travel. The [integration test](../tests/personal_smoke.py) checks four concurrent goals, a corrected input, a second feedback round, file digests and writer identity.

## 中文速用

在仓库根目录运行 `bash scripts/demo.sh --workspace --personal --keep`。按终端提示读取令牌，打开本机工作区，选择 **新建目标 → 试用本地样例**。也可以自己填写。

| 目标 | 首轮资料 |
| --- | --- |
| 整理用户反馈 | 每行一条反馈，根据关键词归类 |
| 安排周末待办 | 每行一项，可用 `P1`、`P2`、`P3` 标记优先级 |
| 汇总示例开支 | 每行一笔，如 `书籍,24.50`，使用同一单位 |
| 检查 Python 语法 | 一小段代码，只解析，不执行 |

选择样例不会自动授权。默认需要分别确认分析和写作。只想提前授权一轮时，可勾选对应的分析能力和 `local.write`，把自动步数设为 2。完成后进入 **消息与记忆** 下载 Markdown 文件，选择 **继续对话** 即可提交下一批资料。

资料最多 24 行、1,200 个 UTF-8 字节。请使用合成或脱敏数据。六个本地进程按规则工作，不访问真实账户。按 Enter 停止，再运行同一条命令即可继续。省略 `--keep` 则使用退出即清理的临时工作区。

## 日本語の手順

リポジトリのルートで `bash scripts/demo.sh --workspace --personal --keep` を実行します。端末に表示された手順でトークンを確認し、ローカルの画面から **新しい目標 → ローカルのサンプル** を選びます。

フィードバックの分類、タスクの優先度順の整理、同じ単位の支出合計、Python の構文確認を試せます。入力は空行を除く 24 行、UTF-8 で 1,200 バイトまでです。個人情報を含まないサンプルを使用してください。

初期設定では分析と執筆を個別に承認します。完了後、**メッセージと記憶** から Markdown ファイルを保存できます。目標は進行中のままです。Enter で停止し、同じコマンドを再実行すると作業を再開できます。
