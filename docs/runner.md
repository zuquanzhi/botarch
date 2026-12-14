# Run a persistent workspace and connect bots

[Overview](../README.md) · [Coordination](coordination.md) · [HTTP API](api.md) · [Message relays](channels.md) · [Recovery](operations.md)

For a disposable project review, run `bash scripts/demo.sh --workspace .`. To keep your progress, choose the local starter below or [bring your own database](#1-start-the-api). Both assume Bash, Go 1.22+ and Python 3.11+ on a POSIX host. Run commands from the repository root.

## Keep a local workspace

With Docker running, start a project review and keep it between sessions. Replace the dot with another project directory if desired.

For an empty workspace with six local workers and sample inputs, see [personal goals](personal.md). That preset uses a separate state directory and stores no goals until you submit one.

```bash
bash scripts/demo.sh --workspace . --keep
```

The first launch creates a dedicated, named PostgreSQL 16 Docker volume, a private `.botarch/local` directory, five local workers and a single goal. The terminal shows the loopback URL and the command for reading your admin token privately. Press Enter to stop the local processes and database. Run the same command to reopen the existing goal, including pending decisions and files. Reopening does not rescan the project or submit a second goal.

Use a separate private terminal for owner commands while the workspace is running.

```bash
state=".botarch/local"
export BOTARCH_URL="http://127.0.0.1:$(cat "$state/port")"
export BOTARCH_ADMIN_TOKEN="$(cat "$state/admin")"
python3 botarch.py overview
python3 botarch.py inbox
unset BOTARCH_ADMIN_TOKEN
```

Use `--state "$state/team"` for [manual follow-up snapshots](#review-a-local-project) with this team. For a second independent workspace, set `BOTARCH_WORKSPACE_DIR` to a new private path and reuse that setting on subsequent launches. The path is relative to the checkout root unless absolute. `bash scripts/demo.sh --workspace --keep` retains the four-worker scripted example instead. Each state directory is bound to the initial mode and project path.

Keep the state directory **and** its Docker volume. The private files contain secrets and the API port. The volume contains the database. [Back them up](operations.md) before upgrades. If a retained port is occupied, stop the conflicting process before reopening. A missing volume or a mismatched directory stops startup. The launcher does not automatically replace an initialized database or delete a retained volume. A foreground workspace must remain running to keep processing requests.

## Start your own team

The same launcher accepts a trusted team file. It starts a loopback API, a PostgreSQL database and one process per local worker. Externally polled assistants use a separate [connector listener](muse-dot.md). The first start creates **no goals or sample requests**. On later starts, authorized work can resume immediately. Use the following example with Docker and no outside services.

```bash
python3 team.py validate examples/personal.toml
bash scripts/demo.sh --workspace --team examples/personal.toml --keep
```

For your own team, use a separate state directory. For example, copy [mixed.toml](../examples/mixed.toml) to `my-team.toml` and edit it before launching. Point `reader` to your trusted research webhook and `writer` to your chat service. Set the writer's model. Supply `BOTARCH_ADAPTER_READER` and `BOTARCH_ADAPTER_WRITER` in your private shell using dedicated credentials. Omit a `key_env` only if that service requires no bearer. You run those services yourself.

```bash
python3 team.py validate my-team.toml
BOTARCH_WORKSPACE_DIR=.botarch/mixed bash scripts/demo.sh --workspace --team my-team.toml --keep
```

Choose **New goal** and use “Write a guide” as the title. The local planner proposes research first. The webhook receives a [specialist job](#choose-an-adapter) and returns a JSON object such as `{"result":{"finding":"Missing setup guide"}}`. Once you approve writing, the chat worker receives the finding in its instruction. The planner returns a report and leaves the goal active. The [restart test](../tests/keep_smoke.py) uses two simulated services, stops at the writing decision, rotates its adapter key and verifies the handoff after reopening.

- **Local by default.** For trusted remote HTTPS endpoints add `--allow-remote` to validation and after the team filename before `--keep` at every launch. This forwards the relevant job content to your chosen services. Check their permissions and costs first. BotArch's own API stays on loopback.
- **Retaining progress.** The default directory for `--team` is `.botarch/custom`. Repeat the command with the same state directory and resolved configuration path. Paths are relative to the checkout root. Bot credentials are in `team/` inside that directory. A new roster requires registration. Review every edit to the file before reopening, as changing an endpoint can send pending work to a different service.
- **Temporary runs.** Omit `--keep` for a fresh disposable database. Shutting it down cannot undo actions by connected services. Use a local fixture or a read-only service for testing.

The next sections cover manual setup if you already manage PostgreSQL.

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

In a second terminal, register the four scripted workers from [examples/team.toml](../examples/team.toml). For the five-worker project review use [these instructions](#review-a-local-project) instead. The service must be running in auth mode.

```bash
python3 team.py catalog
python3 team.py validate examples/team.toml
BOTARCH_ADMIN_TOKEN="$(cat .botarch/admin)" python3 team.py init examples/team.toml
python3 team.py run examples/team.toml
```

`catalog` lists the supervised modes and the connector role. `validate` parses the file, checks local executable paths, remote opt-ins and configuration fields, and reports which workers receive files or may send messages. Both support `--json` and work without credentials, service access or process startup. Validation cannot establish endpoint availability, image contents or model behavior.

Define shared connection settings under `[adapters.NAME]` and reference them as `adapter = "NAME"` on multiple bots. Each bot keeps its own name, capabilities, optional `cost_units` and private identity. Put all other settings in the named table. The [review team](../examples/review.toml) shares an executable across two auditors. No plugin code is imported and no dependency is installed by the configuration loader. Review both the TOML and the referenced programs before using a third-party team file.

`init` creates a private `.botarch/NAME.bot.json` for each worker. Repeating it checks existing identities with `GET /v1/me` and registers missing members. An unexpected origin, ID, name, capability list or explicitly configured cost stops initialization. Use the same `--state PATH` on both commands if storing identities elsewhere. On POSIX, files must be owned by the current user with no group or other permissions.

`run` checks all identities, starts a separate polling process for each local worker and restarts a crashed worker after five seconds. A `connector` role has a private `NAME.connector.json` profile and polls from outside the team. It needs no local child process. Supervision does not need an admin token. Ctrl+C stops the team. Existing leases may expire. Restart the same command to continue.

For unattended restarts, `team.py run CONFIG --wait-for-ready` lets healthy members run while an unavailable identity waits. The supervisor checks `GET /v1/me` before starting or restarting that worker. Enabling an offline bot allows it to return. Revoked credentials stay invalid. Missing identity files, a wrong origin or mismatched registration still require repair. Retained local workspaces opt into this mode. Normal initialization stays strict.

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
| Summarize recent progress across goals | `python3 botarch.py overview` |
| Queue a deduplicated request after the current round | `python3 botarch.py event GOAL_ID batch-001 "Check the next sample"` |
| Schedule three daily reviews | `python3 botarch.py schedule GOAL_ID 2030-01-02T09:00:00Z "Review recent feedback" --every 86400 --times 3` |
| Inspect or cancel reviews | `python3 botarch.py agenda GOAL_ID` or `python3 botarch.py unschedule GOAL_ID` |
| Rate a result and optionally request a revision | `python3 botarch.py review ITEM_ID 3 "Include a reproduction" --report REPORT_ITEM_ID` |
| Inspect routing, authorization changes or shared channels | `python3 botarch.py skills`, `python3 botarch.py audit` or `python3 botarch.py channels` |

Replace uppercase IDs with the numbers from `goals`, `show` and `inbox`. Close is permanent. Run `unset BOTARCH_ADMIN_TOKEN` when finished.

## Review a local project

With the authenticated API running, start the five [local rule workers](../examples/review.toml) in their own terminal. Starting both example teams on the same server requires explicit coordinator selection for general goals.

```bash
python3 team.py validate examples/review.toml
BOTARCH_ADMIN_TOKEN="$(cat .botarch/admin)" python3 team.py init examples/review.toml
python3 team.py run examples/review.toml
```

In an owner terminal, replace `.` with a project directory. The inspector checks the first 256 KiB of `README.md` and a small set of filenames. Only nine booleans enter the goal. The team has no need to read the project's source, secrets or commit history.

```bash
export BOTARCH_ADMIN_TOKEN="$(cat .botarch/admin)"
python3 examples/review.py . --submit
python3 botarch.py chat GOAL_ID
python3 examples/review.py --export GOAL_ID --out first-run.md
```

Replace `GOAL_ID` with the number from submission. Approve the proposed draft, wait for the report and press Enter. The writer attaches a text file. One authorized reviewer reads that version and checks its digest, both findings, checklist, feedback instructions and privacy reminder. Export repeats the checks against the current file. It rejects overwritten versions, failed checks and existing output paths. The browser's **Messages & memory** panel also offers ordinary downloads of the current file, including drafts awaiting review.

After updating a project use `python3 examples/review.py . --follow GOAL_ID`. The original grant covers three automatic steps across the goal's lifetime, including two audits and one file check. Later rounds or rework may need additional approvals. A plain chat message cannot rescan a directory. To create a standalone draft without a server or independent review, use `python3 examples/review.py . --out first-run.md`.

### Recheck when project indicators change

A persistent workspace can request another review when any of the nine indicators changes. This is useful when the first draft asks for a missing quickstart and a later edit adds one. A change in the wording alone may leave all nine indicators unchanged.

Run the following commands with the five local review workers active. Choose a new private identity path. The owner credential is needed for setup only.

```bash
BOTARCH_ADMIN_TOKEN="$(cat .botarch/admin)" python3 examples/review.py . --submit \
  --rounds 3 --watch-file .botarch/project.channel.json --ttl-days 7
unset BOTARCH_ADMIN_TOKEN
python3 examples/review.py . --watch .botarch/project.channel.json --interval 300
```

The example permits the first review and two subsequent changed snapshots. It creates a single-goal [channel](api.md#channel-credentials) with two event submissions and a goal-wide allowance of nine routine checks. Writing still requires explicit approval. `--rounds` accepts 2–33 and determines the maximum event allowance and automatic step budget. Actual work consumes that budget even if a round ends early. The channel expires after one day unless `--ttl-days` selects 1–365.

The watcher runs in the foreground until interrupted, closed or out of submissions. Add `--once` to check once and exit. The default interval is 300 seconds and the minimum is 60. It waits while work, decisions and earlier events are pending. It skips paused goals and sends only changed indicators to the loopback service. The project directory stays local. An authorized request can wake the coordinator at its next poll.

Keep the identity file and its adjacent `.state` checkpoint together in private storage. The checkpoint retains a pending snapshot until the server confirms delivery. Retrying after a lost response uses the same event key. To stop checking, press Ctrl+C. To revoke access, use **Controls → Message channels**. Restarting the same command with its original directory and identity resumes from the last checkpoint.

## Control costs and access

Create a goal with `--criteria "One local draft"`, `--workers 3 4` and `--artifact-readers 4` to bind specialist work to selected IDs and let only bot 4 receive files attached to future completions. Use IDs from `python3 botarch.py bots`. `--target-at` accepts an RFC 3339 timestamp. `--adaptive` opts this goal into [measured routing](api.md#scheduling-and-recovery).

Each registration defaults to zero cost. Use `--cost-units` on registration or specify `cost_units` in TOML. A priced attempt needs room in **both** the goal lifetime budget and the workspace daily limit. These are owner-defined estimates. A provider's actual charges and spending controls remain separate.

| Action | Owner command |
| --- | --- |
| Read the workspace policy | `python3 botarch.py policy` |
| Set the daily limit and replace the mandatory review list | `python3 botarch.py controls --daily-limit-units 20 --review publishing payments` |
| Change one goal's limit | `python3 botarch.py budget GOAL_ID 10` |
| Change future routine grants, allowing four steps over the goal lifetime | `python3 botarch.py automation GOAL_ID --limit 4 --auto research writing` |
| Require review of every new delegation, preserving two already consumed steps | `python3 botarch.py automation GOAL_ID --limit 2 --review-all` |
| Authorize a policy-held step after inspecting it | `python3 botarch.py authorize ITEM_ID` |
| Configure a fixed charge per acquisition | `python3 botarch.py bot-settings BOT_ID --cost-units 2` |
| Suspend one bot and invalidate its lease | `python3 botarch.py bot-settings BOT_ID --status offline` |
| Permanently revoke a worker | `python3 botarch.py bot-settings BOT_ID --revoke` |
| Replace a revoked assignment on a paused goal | [Inspect pending work before replacing the bot](operations.md#replace-a-revoked-bot) |
| Invalidate all active leases and prevent new ones | `python3 botarch.py controls --stop` |
| Allow new claims after checking for external effects | `python3 botarch.py controls --resume` |

The web workspace offers the same controls and a combined inbox. Desktop alerts require explicit permission and an open tab. Dictation appears only with a compatible browser API and requires a locally available language pack. It fills a draft for you to review. See [private message relays](channels.md) to check selected goals from an existing trusted transport.

## Choose an adapter

The local runner pulls work from BotArch. It builds an executor input without the lease token, expiry, worker credential or admin credential. The adapter destination comes from trusted local configuration. An instruction or model response cannot change it.

| Mode | Input | Output |
| --- | --- | --- |
| `stdin` | Plain instruction on stdin for a specialist | UTF-8 text saved as `{"stdout":"…"}` |
| `json` | Structured job on stdin | One JSON object on stdout |
| `planner` | Local rule coordinator, only `coordinate` | Proposal based on goal, capabilities and current round |
| `connector` | An explicitly selected specialist polls the [connector API](muse-dot.md) | A text result or a blocker for one receipt |
| `container` | JSON job to a local Docker image | JSON over stdout with an isolated working directory |
| `mcp` | One configured stdio server and tool receiving `{"job":...}` | Structured content or one text part |
| `a2a` | A2A 0.3 JSON-RPC request to a fixed endpoint | Data object or text from a message or completed task |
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

For a `json`, `webhook`, `container`, `mcp` or `a2a` specialist on a coordinated goal, set `report_blockers = true` in its TOML entry or pass `--report-blockers` to the standalone runner. This reserves a single-field response, `{"botarch_blocker":"The sample is missing its target platform."}`. A webhook wraps it in `{"result":{"botarch_blocker":"The sample is missing its target platform."}}`.

The runner converts the message to an explicit [blocked outcome](coordination.md#when-a-specialist-cannot-finish). Only use this signal on delegated steps. Keep the message within 2,048 UTF-8 bytes. With the option omitted, existing JSON responses remain ordinary results.

### Exchange messages and files

The same structured specialist modes support two independent options. Use `collaborate = true` or `--collaborate` to interpret the following executor response. Without that switch the object stays ordinary result data.

```json
{
  "result": {"summary": "Draft ready"},
  "botarch_handoff": {
    "artifacts": [{"title": "guide.md", "content": "# Start here\n"}],
    "messages": [{"kind": "note", "client_id": "guide-12", "body": "Please verify the draft.", "to": [5]}]
  }
}
```

Either array may be omitted. A webhook adds its usual outer `result` wrapper. The runner submits these [completion attachments](api.md#messages-and-files) in the same transaction as the result. It cannot choose who reads a file. Use `read_artifacts = true` or `--read-artifacts` on an authorized recipient to retrieve exact versions for its current assignment. This can forward file contents to an HTTP adapter. Check the destination and the selected reader before enabling it. Without that option, eligible workers receive metadata only. Messages and memory supplied with a claim also reach executors as reference data. Plain-text adapters receive this context after their instruction.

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

### MCP, A2A and containers

The following TOML shows three optional adapters. Substitute a trusted executable, endpoint and prebuilt local image. The team launcher never installs an adapter. A source of work cannot select the tool, executable, URL or image.

```toml
[[bots]]
name = "inspector"
mode = "mcp"
capabilities = ["inspect"]
executable = "./my-tool-server"
tool = "inspect"

[[bots]]
name = "partner"
mode = "a2a"
capabilities = ["review"]
endpoint = "http://127.0.0.1:9003/a2a"

[[bots]]
name = "isolated-checker"
mode = "container"
capabilities = ["check"]
image = "my-checker:local"
```

- **MCP client** starts a local stdio server for one job, negotiates protocol `2025-06-18`, checks up to eight pages of listed tools and calls the configured name with `{"job":...}`. The server returns a JSON object in `structuredContent` or one text part. The executable runs with the local OS user's permissions.
- **A2A client** sends `message/send` with a data part via JSON-RPC to a configured A2A 0.3 endpoint. It accepts a direct agent message or polls the same task ID using `tasks/get` while submitted or working. A final task must be completed. Supported outputs are a single data object or text parts. Interactive input requests, streaming, file downloads, dynamic discovery and remote cancellation are outside this adapter. A local timeout cannot prove that a remote task stopped.
- **Container** requires access to a local Docker daemon and an already installed image. The runner uses `--pull=never`, no external network, no host mounts, a read-only root, a 16 MiB temporary filesystem, UID and GID 65534, dropped capabilities, no new privileges, 32 processes, 256 MiB memory and one CPU. Its entry point reads JSON on stdin. On timeout the runner attempts to stop the exact container ID. The [CI fixture](../tests/container_smoke.py) exercises this with a [static binary](../tests/testdata/worker). Only run trusted images. Docker daemon access itself is privileged.

### Expose selected goals to an MCP client

Run [botarch_mcp.py](../botarch_mcp.py) as a local stdio server for a trusted desktop client. The process uses an owner credential and enforces the explicit goal list in the bridge. The client can see summaries, recent activity, the latest report, plan and inbox proposals for the named goals. Confirm the client is allowed to receive these contents before connecting.

```bash
BOTARCH_ADMIN_TOKEN="$(cat .botarch/admin)" python3 -B botarch_mcp.py --goal 12 --goal 15
```

The three read tools are `botarch_goals`, `botarch_progress` and `botarch_inbox`. Only the additional `--allow-events` switch enables `botarch_event` with `goal_id`, `event_key` and `message`. It can trigger previously authorized work. This interface offers no approval, lease or arbitrary HTTP tool. The [protocol checks](../tests/protocol_smoke.py) use local fixtures.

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
