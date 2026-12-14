# HTTP API and local verification

[Overview](../README.md) · [Start a workspace](runner.md) · [Coordinator contract](coordination.md) · [Verification](#verification) · [Backup and recovery](operations.md)

## Service configuration

| Variable | Meaning |
| --- | --- |
| `DATABASE_URL` | Required PostgreSQL connection URL. The role must own its schema and be able to apply migrations. |
| `BOTARCH_MODE` | Required. Use `auth` for the workspace. `dev` explicitly trusts every local API client and serves no browser UI. |
| `BOTARCH_ADMIN_TOKEN` | Required in auth mode. Generate at least 32 random characters and keep them separate from worker tokens. |
| `BOTARCH_ADDR` | Defaults to `127.0.0.1:8080`. Only loopback IP bindings are accepted. Port zero asks the OS for a free port. |
| `BOTARCH_CONNECTOR_ADDR` | Optional, auth mode only. A second loopback listener, for example `127.0.0.1:8911`, serves only the [specialist connector](#specialist-connector). Leave unset to disable it. |
| `BOTARCH_TEST_DATABASE_URL` | Test harness only. Use a separate PostgreSQL URL that permits creating and dropping isolated schemas. |

Startup applies [ordered migrations](../migrations) once under a PostgreSQL advisory lock in a transaction. Use the same database, admin token and address on restart. Upgrade all API processes together before relying on new scheduling guarantees. Existing manual goals and attempts are preserved. A bot registered without a credential cannot authenticate in auth mode.

The browser entry point at `/` in auth mode serves static assets. All goal and bot data still require the API. The UI keeps its bearer in page memory, rejects redirects and does not load third-party scripts.

## Requests

Use `http://127.0.0.1:8080/v1` as the default base. In auth mode send `Authorization: Bearer TOKEN`. Use `Content-Type: application/json` for JSON requests. Request bodies are limited to 65,536 bytes. Unexpected fields or multiple JSON values are invalid. IDs are positive integers.

| Status | Meaning |
| --- | --- |
| `200`, `201` | Read, claim, renewal or creation succeeded. The body contains JSON. |
| `204` | A write succeeded without a body, or a polling bot has no work available. |
| `400` | Invalid input, out-of-range field or malformed proposal |
| `401` | Missing or invalid credential |
| `403` | Authenticated identity lacks that role or is attempting to act for a different bot |
| `404` | Resource missing |
| `408` | The request was cancelled during a database operation |
| `409` | Lease or state conflict. Refresh the relevant goal or inbox before acting again. |

### Administrator

| Method and path under `/v1` | Body or response |
| --- | --- |
| `POST /bots` | `name`, nonempty `capabilities` array, `status` of `ready` or `offline` and optional nonnegative `cost_units`. Returns `201` with `id` and, in auth mode, a one-time `bot_token`. Use `connector:true` for the [restricted alternative](#specialist-connector). |
| `GET /bots` | Registrations with `authenticated`, `busy`, `last_poll_at` and `recent`. No credential hashes or tokens. |
| `PATCH /bots/{id}` | Change `cost_units` or `status`. Send `{"revoke":true}` alone to permanently invalidate the credential. Taking a bot offline or revoking it invalidates its current lease. |
| `POST /goals` | `kind` of `work` or `life`, `title`, optional integer `priority`, `constraints` and coordination settings. A coordinated goal may include `initial_request` of up to 4,096 UTF-8 bytes. It becomes the first persisted instruction, defaulting to the title. Returns `201` with `id`. |
| `GET /goals` | Goal summaries ordered by descending priority and then ID. Includes coordinator IDs, automatic usage, `work_completed`, `unfinished`, `pending` and `latest_item_id`. |
| `GET /goals/{id}` | Goal and policy, counters, ordered `items` with results and attempts, and `decisions`. No live token is returned. |
| `PATCH /goals/{id}` | Set `priority`, `status` (`active`, `paused`, `closed`), `adaptive`, `budget_units`, `artifact_readers` or `target_at`. Set `target_at` to an empty string to clear it. Returns `204`. |
| `POST /goals/{id}/replace-bot` | Authenticated owner only. Send `from_bot_id`, `to_bot_id` and `unfinished_items`, the exact IDs of all queued or leased items, including expired leases. Returns `204` and keeps the goal paused. See [replacing a revoked bot](operations.md#replace-a-revoked-bot). |
| `PUT /goals/{id}/automation` | The owner supplies the observed `auto_used` and the `previous` and `next` rules, each with `auto_limit` and `auto_capabilities`. Returns `204`. Stale settings, a reduced limit below lifetime use, closed goals and manual goals return `409`. |
| `POST /goals/{id}/items` | `capability` and `instruction` for a manual goal. Returns `201` with `id`. Coordinated goals reject manually inserted steps. |
| `POST /goals/{id}/messages` | `report_id` of the latest unanswered report and a `message`. Starts one new coordinator turn and returns `204`. |
| `GET /inbox` | Arrays of pending `decisions`, exhausted `stalled` items, `unmatched` capabilities, `waiting` items with no recent worker poll and policy `holds`. |
| `POST /decisions/{id}` | `{"action":"approve"}` or `{"action":"reject","message":"Keep it local"}` for approval. Questions accept `{"action":"answer","message":"New users"}`. Returns `204`. |
| `POST /items/{id}/recovery` | Latest `attempt_id`, `action` of `retry` or `skip`, and a nonempty `message`. Returns `204`. |
| `POST /items/{id}/authorize` | `{"action":"approve"}` permits one attempt on an active item held for policy approval. Returns `204`. Use the decision endpoint for pending coordinator proposals. |
| `POST /items/{id}/reviews` | One owner rating from 1 to 5 in `rating` and a `comment` of up to 2,048 bytes. Add the latest `report_id` to start a revision round on the same active goal. Returns `204`. |
| `GET /skills` | Per-bot and per-capability attempt counts, successes, expiries, blockers, average seconds and ratings, and charged units. |
| `GET /overview` | Goal summaries with the latest report, plan, open report ID, pending event count, next review and rolling 24-hour and seven-day result counts. |
| `GET /policy`, `PATCH /policy` | Read or change `stopped`, `daily_limit_units` and `review_capabilities`. The read also returns `today_units`. A patch replaces any array supplied and returns `204`. |
| `GET /audit` | Up to 200 recent control changes in reverse order. Individual attempts and owner decisions are in the goal history. |

The server stores the SHA-256 digest of a random 256-bit worker credential. The administrator cannot use its own bearer to claim, renew or complete work. The [CLI](runner.md) can register a bot and save the returned credential directly to a private file.

### Example goal

Send this body to `POST /v1/goals` after registering a `coordinate` bot. Replace `1` with the ID of the actual coordinator.

```json
{
  "kind": "work",
  "title": "Help first-time users finish setup",
  "priority": 10,
  "constraints": "Use the onboarding fixture. Keep all changes local.",
  "coordinator_id": 1,
  "auto_capabilities": ["research", "coding"],
  "auto_limit": 2
}
```

Optionally set `backup_coordinator_id` to a different trusted coordinator. It is eligible for expired coordination leases and queued turns at least two minutes old. Both IDs must identify ready bots with the `coordinate` capability and a credential in auth mode. A coordinated title and constraints each fit in 4,096 UTF-8 bytes. An automatic capability is at most 128 bytes and cannot be `coordinate`. The automatic limit is 0–100, defaulting to zero. The [decision rules](coordination.md) apply to both coordinators.

Additional settings are optional. Choose `success_criteria` up to 2,048 bytes, `target_at` as an RFC 3339 timestamp, `adaptive` as a boolean, and `budget_units` as a lifetime limit. A nonempty `worker_ids` list restricts all specialist claims to those distinct ready identities, up to 128. An empty list permits eligible ordinary workers and excludes connector identities. `artifact_readers` must be a subset of explicit `worker_ids`. It grants access to **future** files attached to completions on that goal. It defaults to empty. Changing it leaves earlier file permissions intact.

For a manual goal omit all coordinator and automatic settings. Append work with `POST /v1/goals/{id}/items`. Manual follow-ups are created by the caller. Both modes preserve a goal's `active` status after a successful step.

Pausing stops new claims. A current lease may renew, report progress and finish. A successor can be queued but must wait until resume. Answering, approving, recovering or following up requires an active goal. Closing permanently cancels queued and leased items and unresolved decisions. Prior results remain readable. Already-started external actions may still take effect.

### Reviews and incoming requests

| Method and path | Behavior |
| --- | --- |
| `GET /goals/{id}/agenda` | Returns `schedule` and the latest 50 `events`. An event's `turn_id` is null while queued. |
| `PUT /goals/{id}/schedule` | Replace the schedule with `next_at`, `every_seconds`, `remaining` and `instruction`. Returns `204`. |
| `DELETE /goals/{id}/schedule` | Cancel future occurrences. Returns `204`. A turn that is already queued stays queued. |
| `POST /goals/{id}/events` | Queue a `message` of up to 4,096 bytes with a unique `event_key` of up to 128 bytes. Returns `201` and the event ID. A duplicate key on the same goal returns `409`. |

Use a timezone-qualified RFC 3339 timestamp and an instruction of up to 4,096 bytes. A one-off review uses `every_seconds=0` and `remaining=1`. Repeating reviews accept 60–31,536,000 seconds and 1–100 occurrences. These features require an open coordinated goal. After a report, a poll by an assigned coordinator can queue a turn. Pending events take precedence, oldest first. Missed intervals coalesce and the next date is measured from dispatch. Paused goals, pending decisions and a stopped workspace wait. No scheduler wakes a machine with all workers stopped.

### Worker

| Method and path under `/v1` | Body or response |
| --- | --- |
| `GET /me` | Own `id`, `name`, `capabilities` and `status`. Requires a worker bearer. |
| `POST /bots/{id}/claims` | Empty body. Returns the job or `204` if busy or nothing is eligible. |
| `POST /items/{id}/renewal` | `bot_id` and `lease_token`. Returns a new `expires_at` on the same token. |
| `POST /items/{id}/updates` | `bot_id`, `lease_token` and `message` up to 2,048 bytes. Returns `201` with the update ID. This neither renews nor completes work. |
| `POST /items/{id}/completion` | `bot_id`, `lease_token` and JSON `result`. Returns `204`. Coordinated results are limited to 16,384 bytes. |
| `GET /me/messages` | Up to 100 unread, unexpired messages addressed to this identity on open goals. |
| `POST /me/messages/{id}/ack` | Acknowledge one addressed message. Idempotent until expiry. Returns `204`. |
| `POST /items/{id}/mail` | Current worker lease plus the [message fields](#messages-and-files). Returns `201` and a message ID. |
| `POST /items/{id}/artifacts` | Current lease, `kind:"artifact"`, `title` and `content`. Creates an owner-only text file with a server-recorded source. Returns `201` with `id` and `version`. |
| `POST /items/{id}/knowledge` | Current lease plus `knowledge_id` and `version`. Read that exact current version if visible. Stale or invisible versions return `404`. |

A successful claim returns `id`, `goal_id`, `kind`, `capability`, `instruction`, `reason`, `source_item_id`, `branch_index`, `attempt_id`, `lease_token` and `expires_at`. A coordination turn additionally includes [goal-scoped context](coordination.md). Keep the claim envelope private. Pass only the fields required by the executor. Use the exact item ID, authenticated bot's ID and current token for every lease operation.

If a delegated specialist cannot complete its step, it may send this body to the same completion endpoint using its current credentials.

```json
{
  "bot_id": 4,
  "lease_token": "<current lease token>",
  "outcome": "blocked",
  "result": {"message": "The sample does not specify a target platform."}
}
```

The message must be the sole result field and fit in 2,048 UTF-8 bytes. This outcome is rejected for coordinator turns and manual work. A blocked item ends its attempt, increments the goal's `blocked` count and gives the coordinator a turn. It does not increment `completed` or `work_completed`. Omit `outcome` for a normal completion.

### Specialist connector

The owner registers a bot with `connector:true` on the main API. This requires the optional listener and forbids `coordinate`. The response includes `id`, `connector_url` and a one-time `connector_token`. The credential works **only on the connector listener**. Owner, ordinary worker and channel credentials cannot use it. The owner must explicitly include this bot in the goal's `worker_ids`. All regular scheduling, slot, review and cost rules apply.

Use `Authorization: Bearer TOKEN` and the separate listener's `/v1` base. Use `Content-Type: application/json` for writes. Send no query string or browser Origin header. See the [OpenAPI file](../examples/connector.openapi.json) and [Muse and Dot guide](muse-dot.md).

| Method and path | Contract |
| --- | --- |
| `GET /connector/status` | This identity's ID, name, capabilities, cost units, `busy` and advisory `available`. Read-only. No task content, acquisition, budget charge or change to the last claim poll. |
| `POST /connector/claim` | `{"request_id":"poll-001"}`. Use 1–96 ASCII letters, digits, dots, colons, underscores or hyphens. Returns `{"state":"empty"}` or an assignment with `state:"assigned"`, `operation_id`, `capability`, `instruction`, `reason`, `receipt`, `can_block` and `finish_by`. |
| `POST /connector/complete` | `{"receipt":"UUID","text":"Finding or draft"}`. Stores `text` as a result summary, up to 8,192 UTF-8 bytes and within the normal encoded result limit. Returns `{"state":"completed"}`. |
| `POST /connector/block` | Same fields, with a blocker of up to 2,048 UTF-8 bytes. Requires `can_block:true`. Returns `{"state":"blocked"}` and lets the coordinator handle the obstacle. |

The four successful calls return `200`. An empty poll saves no request ID. Use a fresh ID for each new poll. Retry a lost claim response with the same ID to recover the live assignment without another grant. A spent claim ID, a stale or foreign receipt, or an incompatible outcome returns `409`. An exact retry of a recorded outcome acknowledges it without creating another result or successor. Credentials and receipts must be kept private.

The connector renews the usual 30-second lease while the local service runs, up to **five minutes from acquisition**. Repeating a claim does not extend this window. Restarting can resume only a live attempt. The assistant cannot renew its own lease. Taking it offline, revoking it, closing the goal or stopping the workspace invalidates the assignment. A different eligible bot may take over when the attempt policy allows. Use `operation_id` within a workspace to deduplicate effects at the receiver.

The connector omits mail, memory, files, history and lease tokens. Instructions and reasons can contain goal details and prior findings chosen by the coordinator. Treat them as untrusted text. Connector responses cannot grant approvals or select another recipient.

### Messages and files

The owner can read the latest 100 messages with `GET /goals/{id}/thread` and send a message with `POST /goals/{id}/thread`. Workers use the lease-bound mail route. Provide `kind` of `note`, `help` or `reply`, a `body` up to 2,048 bytes, and a `client_id` up to 128 bytes unique to this sender and goal. Set either `to` to 1–32 participant IDs or `broadcast` to true. A reply also requires a visible `reply_to` message ID. The default delivery lifetime is one day. Set `ttl_seconds` to a positive value up to seven days. Expiry ends delivery. The owner's history remains.

Participants are assigned coordinators, explicitly allowed workers and identities that have attempted work on the goal. A claim can include 16 unread `messages`. A committed outcome acknowledges only the messages delivered to that attempt. A crash or stale completion leaves them unread. Sending a help message does not schedule new work.

| Owner route | Behavior |
| --- | --- |
| `GET /goals/{id}/knowledge` | Up to 100 current, non-revoked entries from this goal or shared into it. Add `?q=term` for a case-insensitive substring search across title and content. |
| `POST /goals/{id}/knowledge` | `title` up to 160 bytes, `source` up to 512 bytes, `kind`, `content` and optional `source_item_id`, `visible_to` and `shared_goals`. Returns `201` with `id` and `version`. |
| `PATCH /knowledge/{id}` | Supply the current `version` plus new `content` or replacement visibility arrays. To permanently revoke, send only `version` and `revoke:true`. Returns the new version. Concurrent stale edits return `409`. |
| `GET /knowledge/{id}/versions` | Owner-only history, including previous content and visibility settings after revocation. |

Text limits are 4,096 bytes for `memory` and 32,768 for `artifact`. Worker access requires **both** a listed bot in `visible_to` (up to 128) and a valid lease on the source goal or one of up to 64 `shared_goals`. Claims can include the eight most recently updated visible memory entries and eight artifact descriptions. File contents require a separate lease-bound read. Revocation blocks later reads, without erasing already received copies or prior results. Private bot conversations are never imported automatically.

For an atomic handoff, a successful work completion can include `handoff` with up to three text files and four messages. The full request still fits in 65,536 bytes. The server records the source bot and item. File readers come from the owner grant on this goal. A stale lease, invalid recipient or duplicate message rolls back **all** completion effects. Separate mail and file calls commit independently.

```json
{
  "bot_id": 4,
  "lease_token": "<current lease token>",
  "result": {"summary": "Draft ready for review"},
  "handoff": {
    "artifacts": [{"title": "first-run.md", "content": "# First run\n"}],
    "messages": [{"kind": "note", "to": [5], "client_id": "draft-12", "body": "Please review the new checklist."}]
  }
}
```

### Channel credentials

The [private relay](channels.md) uses a separate credential in auth mode. The owner calls `POST /channels` with `name`, 1–32 distinct open `goal_ids`, optional `ttl_seconds` (one day by default, at most one year) and optional `event_limit` (0–100, default 0). The `201` response includes a one-time `channel_token` and `id`. Inspect grants with `GET /channels` and revoke with `DELETE /channels/{id}`. The database retains a digest of each live credential.

Only a channel bearer can read `GET /feed`. Each shared goal exposes `id`, `status`, `work_completed`, `unfinished`, `pending`, `notices` and `pending_events`. With an event allowance, `POST /feed/{id}/events` accepts `event_key` and `message`. The server deduplicates within this channel and goal and atomically charges one successful submission. A successful write returns `204`. An already committed key returns `409` with `event already recorded`, even after the last permitted submission. A missing grant or exhausted limit for a new request returns `403`. Expired and revoked channels receive `401`.

## Scheduling and recovery

- Claims and renewals take the same bot row lock. A subsequent statement checks live leases across all goals and capabilities. Two processes sharing an identity cannot get two live slots. Pre-upgrade overlapping leases remain valid and block additional claims until cleared.
- An idle bot claims a compatible unlocked item of the highest-priority active goal. Ties prefer earlier targets, then lower item IDs. PostgreSQL skips locked candidates and rechecks eligibility on the locked item. Another eligible worker can claim different work.
- `adaptive:true` adds one point per whole hour of waiting, ten for a target within a day or twenty for a past target. It can give a higher-scoring eligible worker that polled in the last 30 seconds up to 15 seconds of preference. The [score](../migrations/009.sql) uses ratings, successful attempts, duration and configured costs. Default goals skip this preference.
- Each issued lease charges the bot's fixed `cost_units`, including coordinator turns, retries and expired attempts. Positive prices require room in both `budget_units` and `daily_limit_units`. Limits default to zero, accept up to 10¹² units and do not block free work. The workspace day starts at midnight UTC. These accounting units do not measure or cap a provider invoice.
- Holds include `approval`, `daily_budget`, `goal_budget` and `stopped`. Emergency stop blocks new grants and invalidates live leases. Resuming does not restore old tokens. Stopping the workspace cannot undo external actions or guarantee that an executor has exited.
- Every acquisition rotates the opaque lease token. The production lease lasts 30 seconds. Renewals and writes check the database clock after acquiring the item lock. An expired or superseded claim receives `409` even if no one else has claimed the item yet.
- The API records a claim poll, including an idle poll, at most once every 15 seconds per identity. `recent` covers two minutes. If eligible work has waited two minutes since creation or expiry and every matching worker lacks both a recent poll and a live lease, it appears in `waiting`. These observations never reserve a slot.
- Each item retains its ordered attempts, progress updates and recovery decisions. `completed` includes coordinator turns. `work_completed` counts only specialist or manual results. The goal response currently returns full history without pagination.
- Reacquisition can repeat execution. Use external idempotency controls and check the last attempt before retrying a once-approved task. See [attempt limits](coordination.md#recovery-and-visibility).

## Verification

From the repository root on a POSIX host with Bash, Go 1.22+ and Python 3.11+, run the following commands separately.

```bash
bash scripts/demo.sh
bash scripts/demo.sh --workspace
bash scripts/demo.sh --workspace .
```

The first command runs three authenticated scenarios. By default it creates a disposable PostgreSQL 16 container on a random loopback port. With `BOTARCH_TEST_DATABASE_URL` set, it uses isolated schemas in that test database and requires no Docker. Each scenario uses new credentials and an independent schema. The restart scenarios compare API responses against a temporary assertion fixture. The service reads only PostgreSQL.

- [TestAuthenticatedDemo](../demo.py) starts the lower-priority goal first, checks deterministic priority, parallel capacity, expiry, stale-token rejection, distinct bot identities and manual follow-ups. It expects two active goals, four results and five attempts after restart.
- [TestCoordinatedDemo](../tests/team_demo.py) drives real JSON worker processes through the authenticated API, restarts while a writing proposal is pending, then approves it and verifies the result chain and report.
- [TestAssistantConnectors](../tests/connector_smoke.py) runs a local planner, simulated Muse REST polling and simulated Dot MCP calls. It verifies isolation, a writing approval, the handoff, a blocker, duplicate requests and revocation.

Both interactive commands start a new Docker database and use the normal lease duration. The second command runs a synthetic setup scenario. The third inspects a project directory, uses five local rule workers, and verifies the resulting Markdown file with a separate identity. Export any desired result before pressing Enter or Ctrl+C. No provider credentials are needed.

Run `bash scripts/demo.sh --workspace --personal` for an empty [personal team](personal.md). Add `--keep` to an interactive command to [retain a dedicated local volume](runner.md#keep-a-local-workspace) across launches. Run `bash scripts/demo.sh --restore-check` for a separate [backup and recovery exercise](operations.md). It always creates its own PostgreSQL containers. A test URL in your shell is ignored for this exercise.

### Full test suite

Set `BOTARCH_TEST_DATABASE_URL` to the URL of a dedicated test database first. The role needs permission to create schemas. Each test drops its unique schema during cleanup. Without this URL Go skips PostgreSQL integration tests.

```bash
go test -v -count=1 ./...
go vet ./...
python3 -B -m unittest discover -s tests -v
```

To include the browser test, install Node.js, Chrome and a test-only Playwright driver. Set `BOTARCH_CHROME` to your browser executable if your installation uses a different name.

```bash
browser_dir="$(mktemp -d)"
npm install --prefix "$browser_dir" --no-fund --no-audit --ignore-scripts playwright-core@1.57.0
export BOTARCH_PLAYWRIGHT_CORE="$browser_dir/node_modules/playwright-core"
export BOTARCH_CHROME="$(command -v google-chrome)"
go test -run '^TestWorkspaceBrowser$' -count=1 -v .
```

The [CI workflow](../.github/workflows/ci.yml) also runs the browser scenario, PostgreSQL tests with `-race`, static checks, Python tests, all demo modes, retained review, personal and custom workspaces and the restoration exercise. The connector test reopens the running assignment with its original receipt and repeats completion. CI builds a static Linux worker from scratch and checks a real Docker container, including timeout cleanup. The local project inspectors and verifier use deterministic rules. Provider, messaging and Hermes responses are simulated.

### Development-only fixture

For an unauthenticated API on an isolated, empty development database, set `DATABASE_URL` to that separate database and run `BOTARCH_MODE=dev go run .`. In a second terminal run `python3 -B demo.py`. For an empty authenticated fixture server use `python3 -B demo.py --auth` with its admin credential. Both clients accept an optional loopback origin. Direct runs wait for the server's normal lease, leave data behind and do not restart the server.
