# Run a persistent workspace and connect bots

[Overview](../README.md) · [Coordination](coordination.md) · [HTTP API](api.md)

For a disposable trial, run `bash scripts/demo.sh --workspace`. This guide keeps the database and worker identities between runs. It assumes Bash, Go 1.22+, Python 3.11+ on a POSIX host, and a dedicated PostgreSQL 16 database. Run commands from the repository root.

## 1. Start the API

Set `DATABASE_URL` in a private shell to the URL of a database your role owns. Keep shell tracing off. Use a separate database for unauthenticated development. A client with access to a dev server can act as any bot.

Generate an admin credential once. The exclusive file creation below prevents accidental replacement on restart. The repository ignores `.botarch/`.

```bash
umask 077
mkdir -p .botarch
python3 - <<'PY'
import secrets
with open(".botarch/admin", "x", encoding="ascii") as f:
    f.write(secrets.token_urlsafe(32) + "\n")
PY
```

Start the service with the same credential on subsequent runs.

```bash
BOTARCH_MODE=auth BOTARCH_ADMIN_TOKEN="$(cat .botarch/admin)" go run .
```

The default address is [http://127.0.0.1:8080/](http://127.0.0.1:8080/). Use a stable loopback IP and port such as `BOTARCH_ADDR=127.0.0.1:8090` if needed. Set `BOTARCH_URL=http://127.0.0.1:8090` for the CLI and team in that case. Identity files are bound to the exact original URL. The API applies outstanding schema migrations on startup.

The browser requires your admin token. Read it in a private terminal with `cat .botarch/admin`. The client keeps the token in page memory and clears it on disconnect or reload. Do not place it in links, screenshots, shared logs or team configuration.

## 2. Initialize and start a team

In a second terminal, register the four synthetic workers from [examples/team.toml](../examples/team.toml). The service must be running in auth mode.

```bash
BOTARCH_ADMIN_TOKEN="$(cat .botarch/admin)" python3 team.py init examples/team.toml
python3 team.py run examples/team.toml
```

`init` creates a private `.botarch/NAME.bot.json` for each worker. Repeating it checks existing identities with `GET /v1/me` and registers missing members. An unexpected origin, ID, name or capability list stops initialization. Use the same `--state PATH` on both commands if storing identities elsewhere. On POSIX, files must be owned by the current user with no group or other permissions.

`run` checks all identities, starts a separate polling process for each bot and restarts a crashed worker after five seconds. It does not need an admin token. Ctrl+C stops the team. Existing leases may expire. Restart the same command to continue.

Keep the database, local identity files and admin secret private. The server stores only worker credential hashes. A lost worker secret cannot be read back from the API. Back up the database and credentials separately. Do not commit them.

## 3. Give the team a goal

Use the web workspace, or open a third private terminal for the CLI.

```bash
export BOTARCH_ADMIN_TOKEN="$(cat .botarch/admin)"
python3 botarch.py bots
python3 botarch.py goal "Make setup easier for a new user" \
  --constraints "Use only the sample data. No publishing." \
  --priority 10 --auto research coding --limit 2 --chat
```

The example team uses fixed responses. At the writing proposal, type `approve` or `reject Keep the change local`. Enter leaves a decision pending. Ctrl+C leaves the chat without cancelling the goal. The coordinator can receive a follow-up after its report.

`--chat` implies `--lead auto`, which requires exactly one ready, authenticated coordinator. Use `--lead ID` for an explicit selection, with optional `--backup ID` for a second trusted coordinator. Omit `--auto` and `--limit` to review every delegation. Omitting both `--lead` and `--chat` creates a manual goal.

| Task | Command |
| --- | --- |
| List goals, registrations or pending work | `python3 botarch.py goals`, `python3 botarch.py bots`, `python3 botarch.py inbox` |
| Read all metadata, results and attempts | `python3 botarch.py --json show GOAL_ID` |
| Rejoin a goal | `python3 botarch.py chat GOAL_ID` |
| Answer a question | `python3 botarch.py answer DECISION_ID "Start with Linux"` |
| Approve or decline a proposal | `python3 botarch.py approve DECISION_ID` or `python3 botarch.py reject DECISION_ID "No external calls"` |
| Follow up on a report | `python3 botarch.py message GOAL_ID REPORT_ITEM_ID "Check one more case"` |
| Change scheduling | `python3 botarch.py priority GOAL_ID 20`, `python3 botarch.py pause GOAL_ID`, `python3 botarch.py resume GOAL_ID` |
| Add one manual step | `python3 botarch.py item GOAL_ID research "Review the local sample"` |
| Recover an exhausted item after checking its effects | `python3 botarch.py retry ITEM_ID ATTEMPT_ID "Confirmed no effect"` or `python3 botarch.py skip ITEM_ID ATTEMPT_ID "Already handled"` |
| Permanently close a goal and cancel outstanding work | `python3 botarch.py close GOAL_ID` |

Replace uppercase IDs with the numbers from `goals`, `show` and `inbox`. Close is permanent. Run `unset BOTARCH_ADMIN_TOKEN` when finished.

## Choose an adapter

The local runner pulls work from BotArch. It builds an executor input without the lease token, expiry, worker credential or admin credential. The adapter destination comes from trusted local configuration. An instruction or model response cannot change it.

| Mode | Input | Output |
| --- | --- | --- |
| `stdin` | Plain instruction on stdin for a specialist | UTF-8 text saved as `{"stdout":"…"}` |
| `json` | Structured job on stdin | One JSON object on stdout |
| `webhook` | HTTP POST with the structured job | HTTP 200 with `{"result":{...}}` |
| `chat` | Non-streaming Chat Completions request with a system message and the job as user JSON | Assistant text for a specialist or a JSON action as assistant text for a coordinator |
| `hermes` | One-shot CLI via `chat --oneshot --quiet --query-file -` | Same handling as `stdin`. Only simulated CLI behavior is verified. |
| `manual` | A single assignment displayed in an interactive terminal | One line entered by the operator. Requires `--once` and a TTY. |

A coordination turn always requires a [structured action](coordination.md). Text-based modes prepend coordinator instructions and the structured job for that case. Chat responses containing tool calls or incomplete finish reasons are rejected. The adapter does not execute model-suggested tools.

### Local executable

To use a custom executable, copy the example TOML and change a member's `mode` and `executable`. Paths resolve relative to the configuration file. The executable must be runnable by the worker user. The JSON mode input looks like this for a specialist.

```json
{
  "id": 12,
  "goal_id": 3,
  "kind": "work",
  "source_item_id": 11,
  "capability": "research",
  "instruction": "Check the synthetic onboarding notes.",
  "reason": "Identify a first-run obstacle."
}
```

A valid executable response is `{"finding":"The sample exits silently."}`. Coordination turns additionally carry `context`. See [examples/team_bot.py](../examples/team_bot.py) for a working implementation.

### Report a blocker

For a JSON or webhook specialist on a coordinated goal, set `report_blockers = true` in its TOML entry or pass `--report-blockers` to the standalone runner. This reserves a single-field response, `{"botarch_blocker":"The sample is missing its target platform."}`. A webhook wraps it in `{"result":{"botarch_blocker":"The sample is missing its target platform."}}`.

The runner converts the message to an explicit [blocked outcome](coordination.md#when-a-specialist-cannot-finish). Only use this signal on delegated steps. Keep the message within 2,048 UTF-8 bytes. With the option omitted, existing JSON responses remain ordinary results.

### HTTP endpoints

A team can mix modes. This configuration is a template for two **operator-provided** local endpoints. Configure the actual ports, paths and model before use.

```toml
[[bots]]
name = "local-lead"
capabilities = ["coordinate"]
mode = "chat"
endpoint = "http://127.0.0.1:9001/v1/chat/completions"
model = "local-coordinator"
timeout = 60
backoff = 2

[[bots]]
name = "feedback"
capabilities = ["research"]
mode = "webhook"
endpoint = "http://127.0.0.1:9002/work"
key_env = "BOTARCH_ADAPTER_FEEDBACK"
```

Supply the second service's dedicated bearer via `BOTARCH_ADAPTER_FEEDBACK` when running the team, or omit `key_env` if the receiver requires no bearer. The setting must name a `BOTARCH_ADAPTER_*` variable. Only the selected key is forwarded to its adapter. The launcher rejects an adapter key matching any loaded team identity or a supplied control-plane credential before starting workers. A standalone runner uses `BOTARCH_ADAPTER_TOKEN`. Keep control-plane and provider secrets separate.

Loopback IP destinations are allowed by default. For an operator-approved remote endpoint use HTTPS and explicitly pass `--allow-remote` to both `team.py init` and `team.py run`, or to a standalone HTTP runner. Check each configured destination first. This grants permission to forward assignment content, including the bounded goal history on coordinator turns. The bridge rejects credentials embedded in URLs, query strings, fragments and redirects. It reads at most 65,536 bytes of response data and the final executor output must fit within 8,192 bytes.

Webhooks receive `Idempotency-Key: botarch-GOAL_ID-ITEM_ID`. The value stays the same across attempts of one item. Scope it to one workspace at the receiver and deduplicate there. If the receiver lacks an idempotency mechanism, repeated delivery can repeat an external effect. See the [loopback adapter test](../tests/adapter_smoke.py).

### Standalone and manual workers

The following two commands register one local identity and poll once for an item requiring `summary`. With no matching work, the runner exits successfully without running the executable.

```bash
BOTARCH_ADMIN_TOKEN="$(cat .botarch/admin)" python3 botarch.py register summarizer summary \
  --out .botarch/summarizer.bot.json
python3 runner.py --identity .botarch/summarizer.bot.json --executable /bin/cat --once
```

For a product without an API, an operator can relay a single assignment and type the result. Use only information you are authorized to share.

```bash
python3 runner.py --identity .botarch/summarizer.bot.json --mode manual --once --timeout 300
```

The legacy form `--bot ID --url http://127.0.0.1:8080` with `BOTARCH_BOT_TOKEN` remains available. A standalone executable needs an absolute path. `--identity` already contains the server URL.

## Execution and trust boundaries

- Each identity gets one live slot across goals and processes. The usual lease is 30 seconds. The runner renews after about a third of the remaining time and discards output on renewal failure. A progress update alone does not renew the lease.
- Default `--timeout` is 60 seconds and `--backoff` is 2 seconds. Both accept positive seconds up to 3,600. An idle or failed poll waits for the backoff. An unusually long interval can trigger a waiting notice.
- Local executables run in temporary directories with a fresh HOME and a minimal environment. Stderr is discarded. Process groups help clean up child processes. The executable still has the OS user's permissions. Use trusted programs or isolate them separately.
- Model access, real provider charges, provider credentials, tool policies and external side effects remain with the operator. The offline demonstrations use no provider. See the [separate Hermes smoke guide](hermes-smoke.md) for the current unverified live boundary.
