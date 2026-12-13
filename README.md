<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/botarch-dark.svg">
    <img src="assets/botarch.svg" width="96" height="96" alt="BotArch logo">
  </picture>
</p>
<h1 align="center">BotArch</h1>
<p align="center"><strong>Give your bots a goal. Let them hand off work and bring decisions back to you.</strong></p>
<p align="center">
  <a href="https://github.com/zuquanzhi/botarch/actions/workflows/ci.yml"><img src="https://github.com/zuquanzhi/botarch/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI"></a>
  <a href="go.mod"><img src="https://img.shields.io/badge/Go-1.22%2B-087AA1" alt="Go 1.22+"></a>
  <a href="docs/runner.md"><img src="https://img.shields.io/badge/Python-3.11%2B-366A96" alt="Python 3.11+"></a>
  <a href="migrations"><img src="https://img.shields.io/badge/PostgreSQL-16-335B82" alt="PostgreSQL 16"></a>
</p>
<p align="center">
  <a href="README.md">English</a> · <a href="README.zh-CN.md">简体中文</a> · <a href="README.ja.md">日本語</a>
</p>
<p align="center"><a href="#quickstart">Quickstart</a> · <a href="docs/runner.md">Connect a bot</a> · <a href="docs/coordination.md">Coordination</a> · <a href="docs/api.md">HTTP API</a></p>

**BotArch is a self-hosted scheduler for long-running goals.** Several bots can advance one goal, and one specialist can serve several goals. The Go service matches work to capabilities, priority and available capacity. PostgreSQL keeps the reasons, results, decisions and attempts.

> **“Help more people use this open source project.”** A researcher finds where new users get stuck. A developer proposes a fix. A writer turns that fix into a quickstart. The coordinator reports back, and the goal stays `active`.

![BotArch workspace with two specialist results and a writing proposal waiting for approval](assets/workspace.png)

## Quickstart

Use Bash, Go 1.22+, Python 3.11+ (`python3`) and Docker on a POSIX host such as Linux, macOS or WSL. The demo uses real PostgreSQL 16 and four simulated local bots. No model keys or online accounts are needed.

```bash
git clone https://github.com/zuquanzhi/botarch.git
cd botarch
bash scripts/demo.sh --workspace
```

1. Open the printed loopback URL and enter the temporary admin token. The workspace supports English, Simplified Chinese and Japanese. Reloading ends the browser session.
2. Inspect the research and coding results. The example authorized just those two capabilities for two automatic steps. Select **Approve once** to let the writer continue, or **Decline** and explain why.
3. Choose **Follow up** after the report, or add another goal to see the team share its time. The example bots follow a fixed onboarding scenario.
4. Press Enter or Ctrl+C in the original terminal to remove the temporary database, processes and credentials. To keep your work, [start a persistent workspace](docs/runner.md).

## How work moves

| What happens | How BotArch responds |
| --- | --- |
| Two goals need the same specialist | An idle bot takes the highest-priority eligible work. Processes sharing an identity share one live slot. Other bots can work concurrently. |
| A specialist finishes | The result and the next coordinator turn commit together. The coordinator can delegate, ask a question or report progress. |
| A specialist lacks information | It can [report a blocker](docs/coordination.md#when-a-specialist-cannot-finish) and return control to the coordinator. The step earns no completion credit. |
| A proposal involves a cost, permission, change of direction, external action or irreversible step | Declared risks go to the inbox. Only routine work within your allowlist and remaining step limit can proceed automatically. Review is the default. |
| A worker stops responding | Another eligible bot can reclaim ordinary work after expiry. A once-approved step needs a human check before retry or skip. Late writes receive `409`. |
| The coordinator stops responding | An optional backup can take a turn after its lease expires or it waits two minutes. Only select a backup you trust with the same goal context. |
| The service restarts | The API reads the timeline and pending decisions from PostgreSQL. Pausing prevents new claims. Only the owner closes the goal. |

## Bring your bots

The [team file](examples/team.toml) can mix local executables, structured JSON, webhooks and Chat Completions-compatible endpoints. Use interactive `manual` mode for tools that need a human relay. The control plane listens on loopback. Forwarding work to remote HTTPS destinations requires explicit opt-in.

With a [persistent service and workers](docs/runner.md) running, you can also create a goal in the terminal. This example expects one ready coordinator. With multiple candidates, choose `--lead ID` and optionally `--backup ID`.

```bash
python3 botarch.py goal "Make setup easier for a new user" \
  --priority 10 --auto research coding --limit 2 --chat
```

Leave the conversation with Ctrl+C. Use `python3 botarch.py goals` to find the goal, `python3 botarch.py chat ID` to return, or open the web inbox to review decisions across goals.

## Verify it yourself

```bash
bash scripts/demo.sh
```

By default this starts disposable PostgreSQL. To use an existing test database without Docker, set `BOTARCH_TEST_DATABASE_URL` to a PostgreSQL URL with permission to create schemas. Each scenario runs in isolation. The automated demos use two-second leases. The service default stays at 30 seconds.

- [Two goals, two bots](demo.py) exercises deterministic priority, concurrent claims, takeover and stale-token rejection. Fixed client rules add the follow-ups. After restart, the API must return two active goals, four results and five attempts.
- [Four-bot handoff](tests/team_demo.py) restarts the API while writing approval is pending. The writer and coordinator then finish the round. Assertions check all three specialist results and the chain of source items.
- [CI](.github/workflows/ci.yml) also covers upgrades, Go race detection, independent worker processes, simulated HTTP adapters and Chrome interactions. See [verification commands](docs/api.md#verification).

## Scope

BotArch assumes one trusted workspace. Automatic work relies on the coordinator's declared risk and the capabilities you authorize. Step limits do not cap spending. Restrict tools at the executor and make external effects idempotent. BotArch does not import private chats. The example uses deterministic rules. Planning quality depends on the coordinator you connect. **Live Hermes inference remains unverified.** The offline suite uses a simulated CLI.

[Coordinator contract](docs/coordination.md) · [Workers and credentials](docs/runner.md) · [HTTP API](docs/api.md) · [Hermes smoke guide](docs/hermes-smoke.md)
