# Local development and HTTP API

[BotArch](../README.md)

## Repeatable authenticated demo

From the repository root, run `bash scripts/demo.sh` with Go 1.22+, Python 3.11+ and Docker. The script starts PostgreSQL 16 on a random loopback port and removes the container on exit. To reuse a local test database, set `BOTARCH_TEST_DATABASE_URL` to its PostgreSQL URL. The script then needs no Docker. The database role must be able to create schemas.

The script runs `go test -count=1 -v -run '^TestAuthenticatedDemo$' .`. This test creates a schema, starts an authenticated HTTP server with the normal routes and a two-second lease, then runs [demo.py](../demo.py) with two distinct synthetic bot credentials. A claims first while both goals have eligible work. B works on the other goal and takes over when A disappears. The coordinator reads the result as admin and posts the next step using a fixed rule. Two concurrent claims from idle A compete for two eligible items.

After the first API process exits, a new process reopens the same schema and reruns migrations. The client reads both goals over HTTP and compares their full responses to a temporary snapshot, including results, attempt order and timestamps. The snapshot is only an assertion fixture. The service recovers from PostgreSQL. The test removes the schema and snapshot on exit. No real providers or accounts participate.

## Run a local development server

For an authenticated service and subprocess execution, see [Local workers](runner.md). The following example uses unauthenticated development mode and local fixture credentials.

```sh
docker run -d --name botarch-dev -p 127.0.0.1:5432:5432 -e POSTGRES_PASSWORD=localdev -e POSTGRES_DB=botarch postgres:16
until docker exec botarch-dev pg_isready -U postgres -d botarch; do sleep 1; done
export DATABASE_URL='postgres://postgres:localdev@127.0.0.1:5432/botarch?sslmode=disable'
BOTARCH_MODE=dev go run .
```

Alternatively supply a PostgreSQL URL for a local database your role owns. Startup applies versioned migrations in a transaction under an advisory lock. The API listens at 127.0.0.1:8080 by default. Only loopback IP bindings are accepted. Development mode is an explicit opt-in to unauthenticated local access. Every local client is trusted to act as any bot.

## Exercise the API
In another terminal run `python3 -B demo.py`. For a fresh authenticated server, use `python3 -B demo.py --auth` with its `BOTARCH_ADMIN_TOKEN` exported. Both accept an optional loopback origin, defaulting to `http://127.0.0.1:8080`. Direct runs use the server's normal 30-second lease, leave the fixture data in place and do not restart the server. Use an empty test database each time.

```sh
curl -sS http://127.0.0.1:8080/v1/goals -H 'Content-Type: application/json' \
  -d '{"kind":"work","title":"Review synthetic reports","priority":10}'
```

| Method and path under /v1 | Request / response |
|---|---|
| POST /goals | kind (work or life), title, integer priority → id |
| POST /goals/{id}/items | capability, instruction → id |
| POST /bots | name, capabilities (string array), status (ready or offline) → id and, in auth mode, a one-time bot_token |
| POST /bots/{id}/claims | Empty body → work with goal_id, lease_token and expires_at, or 204 if busy or none eligible |
| POST /items/{id}/renewal | bot_id, lease_token → expires_at or 409 for an invalid claim |
| POST /items/{id}/completion | bot_id, lease_token, JSON result → 204 or 409 for an invalid claim |
| GET /goals/{id} | Goal metadata, total/completed counts, items, results and claim history |

In auth mode, the admin bearer manages goals, items and registrations and reads progress. Each worker bearer permits only its own claims, renewals and completions. Missing or invalid credentials return 401. A valid credential used outside its role or bot identity returns 403.

Each bot has one live slot. Claims and renewals serialize on that bot's PostgreSQL row. After taking the lock, a new statement checks for any unexpired lease across all goals and capabilities. Completion or expiry frees the slot. A different bot can still claim another item. Migration 003 indexes leased items and preserves existing history. If a legacy bot already holds multiple leases, they remain valid and new claims wait until all have completed or expired. Upgrade all API instances before relying on this limit.

An idle bot atomically selects a compatible unlocked item from the highest-priority active goal (ascending item ID breaks ties). Each acquisition issues a new opaque token scoped to the bot and item. PostgreSQL checks the token and deadline on renewal and completion. Delivery is at least once after expiry. External side effects need their own idempotency mechanism.

## Verification and limits
```sh
export BOTARCH_TEST_DATABASE_URL="$DATABASE_URL"
go test -count=1 -v ./...
go vet ./...
python3 -B -m unittest discover -s tests -v
```
Integration tests create and drop unique schemas. Without the test URL, Go skips database tests. The full suite needs POSIX Python and runs both worker smoke scripts with offline fixtures. The provider fixture generates a synthetic key and a local substitute CLI.

The demo uses one trusted coordinator with two operator-defined rules. It has no general planner, durable coordination loop or deduplication across coordinators. Real deployments would need a decision process for unknown results, permission changes and costs. Goal progress currently returns full history without pagination.
