# Local development and HTTP API

[BotArch](../README.md)

For authenticated operation and subprocess execution, see [Local workers](runner.md). The instructions below use the trusted development mode.

## Run locally
Requires Go 1.22+, PostgreSQL 16, and Python 3.11+ for the demo. From this directory,
start a disposable database with Docker (the example credentials are local development fixtures).

```sh
docker run -d --name botarch-dev -p 127.0.0.1:5432:5432 -e POSTGRES_PASSWORD=localdev -e POSTGRES_DB=botarch postgres:16
until docker exec botarch-dev pg_isready -U postgres -d botarch; do sleep 1; done
export DATABASE_URL='postgres://postgres:localdev@127.0.0.1:5432/botarch?sslmode=disable'
BOTARCH_MODE=dev go run .
```

Alternatively supply a PostgreSQL URL for a local database your role owns. Startup applies versioned migrations in a transaction under an advisory lock. The API listens at 127.0.0.1:8080 by default. Only loopback IP bindings are accepted. Development mode is an explicit opt-in to unauthenticated local access. Every local client is trusted to act as any bot.

## Exercise the API
In another terminal, run `python3 demo.py` against a fresh database. The demo registers three synthetic bots, posts competing goals and work, and waits for a 30-second lease to expire. It also races two callers for one item. It leaves its synthetic history in the database. Use a fresh database for each demonstration.

```sh
curl -sS http://127.0.0.1:8080/v1/goals -H 'Content-Type: application/json' \
  -d '{"kind":"work","title":"Review synthetic reports","priority":10}'
```

| Method and path under /v1 | Request / response |
|---|---|
| POST /goals | kind (work or life), title, integer priority → id |
| POST /goals/{id}/items | capability, instruction → id |
| POST /bots | name, capabilities (string array), status (ready or offline) → id |
| POST /bots/{id}/claims | Empty body → work with goal_id, lease_token and expires_at, or 204 if none eligible |
| POST /items/{id}/completion | bot_id, lease_token, JSON result → 204 or 409 for an invalid claim |
| GET /goals/{id} | Goal metadata, total/completed counts, items, results and claim history |

Claims atomically select an unlocked compatible item from the highest-priority active goal (ascending item ID breaks ties). Each acquisition issues a new opaque token scoped to the bot and item. PostgreSQL checks the deadline and token on completion. Delivery is at least once after expiry. The scheduler fences database completion only. External side effects would need their own idempotency mechanism.

## Verification and limits
```sh
BOTARCH_TEST_DATABASE_URL="$DATABASE_URL" go test -v ./...
go vet ./...
```
Integration tests create and drop a unique schema. Without the test URL, only input validation runs.
This milestone uses manual goal and item creation and synthetic HTTP clients. Development mode has no identity verification, per-user access control, lease renewal, automatic planning, live adapters, UI or production deployment configuration. Goal progress currently returns full history without pagination.
