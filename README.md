<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="assets/botarch-dark.svg"><img src="assets/botarch.svg" width="96" height="96" alt="BotArch logo"></picture></p>
<h1 align="center">BotArch</h1>
<p align="center">A self-hosted scheduler for long-running goals and the bots that share them.</p>

[English](README.md) · [简体中文](README.zh-CN.md) · [日本語](README.ja.md)

BotArch lets specialist bots share long-running goals in one trusted workspace. A bot can serve several goals and several bots can contribute to one goal. The Go HTTP service assigns work by capability, priority and available capacity. PostgreSQL keeps results and claim history. Finishing a step leaves the goal active.

## Run the authenticated demo

From the repository root, use Bash, Go 1.22+, Python 3.11+ (`python3`) and Docker. To use an existing local PostgreSQL 16 instance instead of Docker, set `BOTARCH_TEST_DATABASE_URL` to a test database URL with permission to create schemas.

```sh
bash scripts/demo.sh
```

By default the script starts a disposable PostgreSQL 16 container bound to loopback. Each run creates an isolated schema, a random admin credential and two worker credentials. It cleans up on exit. No external accounts or models are involved. The demo uses a two-second lease. The service default stays at 30 seconds.

| Sequence | Work · improve project adoption (priority 10) | Life · plan weekly reading (priority 1) |
|---|---|---|
| Create Life first, then Work | A claims feedback research first | A is busy, B completes reading research |
| A stops renewing | B takes over, A’s stale submission gets `409` | Result persists |
| Coordinator adds follow-ups | Only A can draft a setup note from the finding | After writing, A researches a reading slot |
| Read back after API restart | Active, two results, three attempts | Active, two results, two attempts |

With two eligible steps, concurrent requests from A get one lease. Each bot has one live slot. Expired work can repeat. Database fencing rejects stale writes. External effects need their own idempotency controls.

## Coordination today

The aim is to give one coordinator a desired outcome. It would track progress and propose steps for specialist bots to research, code, write or plan daily tasks. You would decide changes in direction, spending, permission increases and irreversible actions.

The demo coordinator uses the admin API to read a result and pass the source item ID and a relevant finding to the next worker. An operator wrote both rules. Real goals, capabilities and next steps still need a person or a trusted client. Autonomous planning, cross-platform chat and budget approvals are future work. Hermes has been exercised with a simulated CLI only.

[HTTP API and tests](docs/api.md) · [Authenticated local workers](docs/runner.md) · [Demo source](demo.py) · [Hermes smoke guide](docs/hermes-smoke.md)
