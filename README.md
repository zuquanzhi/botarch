<p align="center">
  <img src="assets/hero.svg" alt="BotArch · Many goals. One team of bots." width="100%">
</p>
<p align="center">
  <a href="#quickstart"><strong>Quickstart</strong></a> &nbsp;·&nbsp; <a href="#offline">Offline tour</a> &nbsp;·&nbsp; <a href="docs/runner.md">Adapters</a> &nbsp;·&nbsp; <a href="docs/api.md">API</a><br>
  <sub><b>English</b>　/　<a href="README.zh-CN.md">简体中文</a>　/　<a href="README.ja.md">日本語</a></sub>
</p>

**BotArch is a self-hosted scheduler for teams of specialized bots.** A researcher finds a problem, a developer proposes a fix, and a writer drafts the guide. When several goals need the same bot, BotArch matches work to its skills, priority and available capacity.

Step away from the conversation. When you return, you can see what changed, what got stuck and what needs your decision.

## Quickstart

Let BotArch review its own repository. Can a new user find the first step and a place to give feedback?

```bash
git clone https://github.com/zuquanzhi/botarch.git
cd botarch
bash scripts/demo.sh --workspace .
```

Open the local URL and enter the temporary token printed in your terminal. Two specialists have checked the project in parallel. Choose **Approve once** to have a writer prepare `first-run.md`. A separate bot checks the saved file. Download it under **Messages & memory** before you leave. Declining keeps both findings.

Use Bash, Go 1.22+, Python 3.11+ and Docker on Linux, macOS or WSL. The local team receives nine yes/no indicators from the project. No model keys are required. Nothing gets published. Press Enter to remove the temporary workspace.

**Keep your progress.** Start with `bash scripts/demo.sh --workspace . --keep` and repeat that command to [reopen the same goals, identities and files](docs/runner.md#keep-a-local-workspace).

<a name="offline"></a>

> **Try it offline.** [Download the project ZIP](https://github.com/zuquanzhi/botarch/archive/refs/heads/main.zip), extract it and open [`docs/try.html`](docs/try.html) to replay both decisions and save a sample checklist. With Python alone, run `python3 examples/review.py . --out first-run.md` to make one for a local repository.

## What you can do

![A research finding and a proposed fix lead to a writing task awaiting approval](assets/workspace.png)

- **Work across tools.** A coordinator can dispatch independent steps in parallel and review them together. Mix local commands, isolated containers, MCP tools, A2A services and chat endpoints on the same team.
- **Pick up where you left off.** A worker can report a blocker or take over an expired lease. PostgreSQL preserves progress, attempts and pending decisions across service restarts.
- **Keep control.** Choose which bots may participate, which capabilities always need review and how much work to authorize. Memory and text files are private by default, with versioned sharing and revocation.

## Bring your own team

Run `bash scripts/demo.sh --workspace --personal --keep` to [try your own goals](docs/personal.md). Group feedback, prioritize tasks, total sample expenses or inspect Python syntax. Four local specialists share one writer. No model or account is needed.

Already running bots? [Start your own team](docs/runner.md#start-your-own-team) with `bash scripts/demo.sh --workspace --team my-team.toml --keep`. The [mixed team template](examples/mixed.toml) connects a local planner, a research webhook and a chat endpoint for writing. You choose the services. The workspace starts empty.

| I want to… | Start here |
| --- | --- |
| Follow up on a goal or schedule its next review | [Coordination](docs/coordination.md) |
| Connect a bot and set permissions and limits | [Worker guide](docs/runner.md) |
| Let Muse or a ChatGPT dot pick up an assigned step | [Connector setup and simulated handoff](docs/muse-dot.md#english) |
| Check selected goals through Telegram or Feishu | [Private message relays](docs/channels.md) |
| Claim work and send progress from my own code | [HTTP API](docs/api.md) |
| Reproduce contention, takeover and restart recovery | [Three authenticated scenarios](docs/api.md#verification) |

The control plane listens on loopback. Cost units are configured estimates. Providers determine actual charges. Retried work can repeat external effects, so enforce idempotency at the executor. Hermes has only passed [simulated CLI checks](docs/hermes-smoke.md).

---

[Contribute](CONTRIBUTING.md)　·　[Share first-run feedback](https://github.com/zuquanzhi/botarch/issues/new?template=first-run.yml)　·　[Test locally](docs/api.md#verification)　·　[MIT](LICENSE)

[![CI](https://github.com/zuquanzhi/botarch/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/zuquanzhi/botarch/actions/workflows/ci.yml)
