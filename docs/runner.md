# Authenticated local workers

Run the service and workers on the same trusted POSIX host. Use Go 1.22+, PostgreSQL 16 and Python 3.11+. The development demo still uses `BOTARCH_MODE=dev`. Use a separate database for authenticated operation. Starting dev mode against that database grants local clients unrestricted access.

## Start and register

Set `DATABASE_URL` to a local database your role owns. From the repository root, in a private shell with tracing disabled:

```sh
export BOTARCH_ADMIN_TOKEN="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"
BOTARCH_MODE=auth go run .
```

Keep the generated secret in your local secret store if it must survive restarts. The service accepts only loopback IP bindings. The bootstrap bearer can create goals, work and bots and read progress. Workers have a fixed scope: claim compatible work for their registered identity and renew or complete their own live leases. A bot cannot read the workspace or register peers. Admin credentials cannot run jobs. Pre-upgrade bots and history are preserved; register a new worker to issue a credential.

In a second private shell with the same admin secret exported, run the following to register and retain a worker credential in memory. The command prints only the bot ID. The service returns the random 256-bit bearer once and stores its SHA-256 digest. Use an approved local secret store for longer-lived credentials.

```sh
registration="$(python3 - <<'PY'
import json, os, urllib.request
req = urllib.request.Request("http://127.0.0.1:8080/v1/bots",
    data=json.dumps(dict(name="local-summary", capabilities=["summary"], status="ready")).encode(),
    headers={"Authorization":"Bearer "+os.environ["BOTARCH_ADMIN_TOKEN"],"Content-Type":"application/json"})
with urllib.request.urlopen(req) as response:
    print(response.read().decode())
PY
)"
BOTARCH_BOT_TOKEN="$(printf '%s' "$registration" | python3 -c 'import json,sys; print(json.load(sys.stdin)["bot_token"])')"
BOT_ID="$(printf '%s' "$registration" | python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])')"
unset registration BOTARCH_ADMIN_TOKEN
export BOTARCH_BOT_TOKEN
printf 'Registered bot %s\n' "$BOT_ID"
```

Post goals and items from an admin client as in the [API reference](api.md), adding the admin Authorization bearer. Use `summary` as the item's capability for this worker.

## Run an executor

```sh
python3 runner.py --bot "$BOT_ID" --executable /bin/cat --once
```

The stdin adapter delivers the instruction as UTF-8 data and records the executable's stdout in the result object. Remove `--once` to poll continuously. Configure `--timeout` (seconds, default 60) and `--backoff` (idle/error delay, default 2). A failed or timed-out job expires for retry. Limit output to 8192 bytes. Stderr is discarded. Each invocation starts in a temporary directory with a fresh HOME and a minimal environment. Service credentials are excluded. Process groups allow cancellation of ordinary descendants. This is not an OS sandbox: use a trusted executable or a separately isolated OS identity for untrusted code. External side effects may repeat after expiry.

For the Hermes CLI adapter select `--mode hermes --executable /absolute/path/to/hermes`. It invokes `hermes chat --oneshot --quiet --query-file -`, passing the instruction on stdin. The adapter assumes a CLI supporting those switches; the temporary HOME starts without a user profile. Provider access, tool permissions and OS isolation must be supplied independently by an operator before any live use. The acceptance test uses a deterministic substitute without model access or tools. [Hermes CLI reference](https://hermesagent.com/docs/reference/cli-commands)

## Lease protocol

Each registered identity can hold one live lease across all goals. Multiple processes sharing a worker credential share that slot. A claim returns 204 while the bot is busy or no matching work is available. Another ready bot with a matching capability can claim other work. The default lease is 30 seconds.

POST to `/v1/items/{id}/renewal` with the worker bearer and the same `bot_id` and `lease_token` returned or used at claim time. A successful reply contains the database's new `expires_at`. The token stays fixed until reclaim. Wrong or expired leases return 409; conflicting authenticated identities return 403. The runner renews after roughly a third of the remaining lease, abandons output on renewal failure, and submits only against its current lease. Completion updates the item and the original attempt while leaving the goal active.

Run `BOTARCH_TEST_DATABASE_URL="$DATABASE_URL" go test -v ./...` for synthetic HTTP tests including migration from version 1, cross-bot denial, expiry, renewal and the runner. The test database role needs permission to create schemas.

For a single fixed provider-backed acceptance check, follow the [Ubuntu Hermes smoke guide](hermes-smoke.md).
