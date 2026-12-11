<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="assets/botarch-dark.svg"><img src="assets/botarch.svg" width="96" height="96" alt="BotArch logo"></picture></p>
<h1 align="center">BotArch</h1>
<p align="center">A self-hosted scheduler for long-running goals and the bots that share them.</p>

[English](README.md) · [简体中文](README.zh-CN.md) · [日本語](README.ja.md)

For developers coordinating specialist workers across work and life. Post a goal and its next actionable item over HTTP. PostgreSQL keeps the goal, results and claim history across process restarts. The current Go prototype runs in one trusted local workspace with simulated bots.

## One handoff, two active goals

| Demo sequence (schematic) | Work · priority 10 | Life · priority 1 |
|---|---|---|
| A and B can summarize | A claims first | B claims next |
| C can draw | No matching item for C | B submits its summary |
| A disappears | After 30 seconds B reclaims A’s item | Goal stays active |

A’s old lease token now returns `409`. B’s submission records the result and both attempts. The work goal stays active for its next item.

## Run the demo locally

From the repository root, use Go 1.22+, Docker for PostgreSQL 16, and Python 3.11+. `BOTARCH_MODE=dev` enables unauthenticated HTTP on `127.0.0.1:8080`. Any local client can act as any bot.

```sh
docker run -d --name botarch-dev -p 127.0.0.1:5432:5432 -e POSTGRES_PASSWORD=localdev -e POSTGRES_DB=botarch postgres:16
until docker exec botarch-dev pg_isready -U postgres -d botarch; do sleep 1; done
export DATABASE_URL='postgres://postgres:localdev@127.0.0.1:5432/botarch?sslmode=disable'
BOTARCH_MODE=dev go run .
```

With the service running, open another terminal in the same directory. Use a fresh database for each demo. Allow about 30 seconds for the lease handoff.

```sh
python3 demo.py
```

[HTTP API, existing database setup and tests](docs/api.md) · [Demo source](demo.py)

**Roadmap.** Authentication, adapters for Hermes, Muse and Dot, and controls for pausing or closing goals are planned.
