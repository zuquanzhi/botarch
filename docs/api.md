# HTTP API and local verification

[Overview](../README.md) · [Start a workspace](runner.md) · [Coordinator contract](coordination.md) · [Verification](#verification)

## Service configuration

| Variable | Meaning |
| --- | --- |
| `DATABASE_URL` | Required PostgreSQL connection URL. The role must own its schema and be able to apply migrations. |
| `BOTARCH_MODE` | Required. Use `auth` for the workspace. `dev` explicitly trusts every local API client and serves no browser UI. |
| `BOTARCH_ADMIN_TOKEN` | Required in auth mode. Generate at least 32 random characters and keep them separate from worker tokens. |
| `BOTARCH_ADDR` | Defaults to `127.0.0.1:8080`. Only loopback IP bindings are accepted. Port zero asks the OS for a free port. |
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
| `409` | Lease or state conflict. Refresh the relevant goal or inbox before acting again. |

### Administrator

| Method and path under `/v1` | Body or response |
| --- | --- |
| `POST /bots` | `name`, nonempty `capabilities` array, `status` of `ready` or `offline`. Returns `201` with `id` and, in auth mode, a one-time `bot_token`. |
| `GET /bots` | Registrations with `authenticated`, `busy`, `last_poll_at` and `recent`. No credential hashes or tokens. |
| `POST /goals` | `kind` of `work` or `life`, `title`, optional integer `priority`, `constraints` and coordination settings. Returns `201` with `id`. |
| `GET /goals` | Goal summaries ordered by descending priority and then ID. Includes coordinator IDs, automatic usage, `work_completed`, `unfinished`, `pending` and `latest_item_id`. |
| `GET /goals/{id}` | Goal and policy, counters, ordered `items` with results and attempts, and `decisions`. No live token is returned. |
| `PATCH /goals/{id}` | `priority` and/or `status` of `active`, `paused` or `closed`. Returns `204`. |
| `POST /goals/{id}/items` | `capability` and `instruction` for a manual goal. Returns `201` with `id`. Coordinated goals reject manually inserted steps. |
| `POST /goals/{id}/messages` | `report_id` of the latest unanswered report and a `message`. Starts one new coordinator turn and returns `204`. |
| `GET /inbox` | Arrays of pending `decisions`, exhausted `stalled` items, `unmatched` capabilities and `waiting` items with no recent worker poll. |
| `POST /decisions/{id}` | `{"action":"approve"}` or `{"action":"reject","message":"Keep it local"}` for approval. Questions accept `{"action":"answer","message":"New users"}`. Returns `204`. |
| `POST /items/{id}/recovery` | Latest `attempt_id`, `action` of `retry` or `skip`, and a nonempty `message`. Returns `204`. |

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

For a manual goal omit all coordinator and automatic settings. Append work with `POST /v1/goals/{id}/items`. Manual follow-ups are created by the caller. Both modes preserve a goal's `active` status after a successful step.

Pausing stops new claims. A current lease may renew, report progress and finish. A successor can be queued but must wait until resume. Answering, approving, recovering or following up requires an active goal. Closing permanently cancels queued and leased items and unresolved decisions. Prior results remain readable. Already-started external actions may still take effect.

### Worker

| Method and path under `/v1` | Body or response |
| --- | --- |
| `GET /me` | Own `id`, `name`, `capabilities` and `status`. Requires a worker bearer. |
| `POST /bots/{id}/claims` | Empty body. Returns the job or `204` if busy or nothing is eligible. |
| `POST /items/{id}/renewal` | `bot_id` and `lease_token`. Returns a new `expires_at` on the same token. |
| `POST /items/{id}/updates` | `bot_id`, `lease_token` and `message` up to 2,048 bytes. Returns `201` with the update ID. This neither renews nor completes work. |
| `POST /items/{id}/completion` | `bot_id`, `lease_token` and JSON `result`. Returns `204`. Coordinated results are limited to 16,384 bytes. |

A successful claim returns `id`, `goal_id`, `kind`, `capability`, `instruction`, `reason`, `source_item_id`, `attempt_id`, `lease_token` and `expires_at`. A coordination turn additionally includes [goal-scoped context](coordination.md). Keep the claim envelope private. Pass only the fields required by the executor. Use the exact item ID, authenticated bot's ID and current token for every lease operation.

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

## Scheduling and recovery

- Claims and renewals take the same bot row lock. A subsequent statement checks live leases across all goals and capabilities. Two processes sharing an identity cannot get two live slots. Pre-upgrade overlapping leases remain valid and block additional claims until cleared.
- An idle bot claims a compatible unlocked item of the highest-priority active goal, breaking ties by ascending item ID. PostgreSQL skips locked candidates. Another eligible worker can claim different work.
- Every acquisition rotates the opaque lease token. The production lease lasts 30 seconds. Renewals and writes check the database clock after acquiring the item lock. An expired or superseded claim receives `409` even if no one else has claimed the item yet.
- The API records a claim poll, including an idle poll, at most once every 15 seconds per identity. `recent` covers two minutes. If eligible work has waited two minutes since creation or expiry and every matching worker lacks both a recent poll and a live lease, it appears in `waiting`. These observations never reserve a slot.
- Each item retains its ordered attempts, progress updates and recovery decisions. `completed` includes coordinator turns. `work_completed` counts only specialist or manual results. The goal response currently returns full history without pagination.
- Reacquisition can repeat execution. Use external idempotency controls and check the last attempt before retrying a once-approved task. See [attempt limits](coordination.md#recovery-and-visibility).

## Verification

From the repository root on a POSIX host with Bash, Go 1.22+ and Python 3.11+, run the following commands separately.

```bash
bash scripts/demo.sh
bash scripts/demo.sh --workspace
```

The first command runs two authenticated scenarios. By default it creates a disposable PostgreSQL 16 container on a random loopback port. With `BOTARCH_TEST_DATABASE_URL` set, it uses isolated schemas in that test database and requires no Docker. Each scenario uses new credentials and an independent schema. The test restarts the HTTP service in a second process and compares API responses against a temporary assertion fixture. The service reads only PostgreSQL.

- [TestAuthenticatedDemo](../demo.py) starts the lower-priority goal first, checks deterministic priority, parallel capacity, expiry, stale-token rejection, distinct bot identities and manual follow-ups. It expects two active goals, four results and five attempts after restart.
- [TestCoordinatedDemo](../tests/team_demo.py) drives real JSON worker processes through the authenticated API, restarts while a writing proposal is pending, then approves it and verifies the result chain and report.

The second command always starts a new Docker database and uses the normal lease duration. It runs the compiled server and supervised example team until Enter or Ctrl+C. No provider credentials are needed.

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

The [CI workflow](../.github/workflows/ci.yml) runs the browser scenario, PostgreSQL tests with `-race`, static checks, Python tests and both demo entry points. All executors, HTTP providers and Hermes-shaped CLI responses in these tests are synthetic.

### Development-only fixture

For an unauthenticated API on an isolated, empty development database, set `DATABASE_URL` to that separate database and run `BOTARCH_MODE=dev go run .`. In a second terminal run `python3 -B demo.py`. For an empty authenticated fixture server use `python3 -B demo.py --auth` with its admin credential. Both clients accept an optional loopback origin. Direct runs wait for the server's normal lease, leave data behind and do not restart the server.
