#!/usr/bin/env bash
# The default run verifies three authenticated scenarios. --workspace leaves an
# authenticated workspace open until Enter. --keep retains its state.
set -euo pipefail
set +x
cd "$(dirname "$0")/.."
command -v go >/dev/null
command -v python3 >/dev/null
workspace_usage() {
    echo "Usage: bash scripts/demo.sh [--restore-check | --workspace [PROJECT_DIRECTORY | --personal | --team FILE [--allow-remote]] [--keep]]" >&2
    exit 2
}
keep=false
if [[ $# -ge 2 && $1 == --workspace && ${!#} == --keep ]]; then
    keep=true
    set -- "${@:1:$#-1}"
fi
remote=false
custom=''
config=(examples/team.toml)
if [[ ${1:-} == --workspace ]]; then
    case ${2:-} in
        --team)
            [[ $# == 3 || ( $# == 4 && $4 == --allow-remote ) ]] || workspace_usage
            [[ -n $3 && $3 != -* ]] || workspace_usage
            custom=$3
            config=("$custom")
            if (( $# == 4 )); then remote=true; config+=(--allow-remote); fi
            ;;
        --personal)
            (( $# == 2 )) || workspace_usage
            config=(examples/personal.toml)
            ;;
        '') (( $# == 1 )) || workspace_usage ;;
        *)
            [[ $# == 2 && -d $2 ]] || workspace_usage
            config=(examples/review.toml)
            ;;
    esac
elif (( $# > 0 )) && [[ $# != 1 || $1 != --restore-check ]]; then
    workspace_usage
fi

pg_id='' server_id='' team_id='' tmp='' volume='' state='' port=0
unset BOTARCH_CONNECTOR_URL
if [[ -z $custom ]]; then unset BOTARCH_CONNECTOR_ADDR; fi
umask 077
stop_api() {
    if [[ -n "$server_id" ]]; then
        kill "$server_id" 2>/dev/null || true
        wait "$server_id" 2>/dev/null || true
        server_id=''
    fi
}

cleanup() {
    if [[ -n "$team_id" ]]; then
        kill "$team_id" 2>/dev/null || true
        wait "$team_id" 2>/dev/null || true
    fi
    stop_api
    if [[ "$pg_id" =~ ^[a-f0-9]{64}$ ]]; then
        if $keep; then
            docker stop --time 30 "$pg_id" >/dev/null || echo "Check the retained database container before restarting." >&2
        else
            docker rm -fv "$pg_id" >/dev/null 2>&1 || true
        fi
    fi
    if [[ -n "$tmp" ]]; then rm -rf -- "$tmp"; fi
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

start_postgres() {
    local password addr i
    local -a options=(run -d --rm -e POSTGRES_PASSWORD -p 127.0.0.1::5432)
    if $keep; then
        password=$(<"$state/password")
        options+=(--name "$volume" --mount "type=volume,source=$volume,target=/var/lib/postgresql/data")
    else
        password=$(python3 -c 'import secrets; print(secrets.token_hex(24))')
    fi
    pg_id=$(POSTGRES_PASSWORD="$password" docker "${options[@]}" postgres:16)
    for ((i=0;i<60;i++)); do
        if docker exec "$pg_id" pg_isready -q -h 127.0.0.1 -U postgres; then break; fi
        sleep 1
    done
    docker exec "$pg_id" pg_isready -q -h 127.0.0.1 -U postgres
    addr=$(docker port "$pg_id" 5432/tcp)
    export BOTARCH_TEST_DATABASE_URL="postgres://postgres:$password@$addr/postgres?sslmode=disable"
}

if $keep; then
    command -v docker >/dev/null || { echo "Docker is required for --keep." >&2; exit 1; }
    if [[ -n $custom ]]; then state=${BOTARCH_WORKSPACE_DIR:-.botarch/custom}
    elif [[ ${2:-} == --personal ]]; then state=${BOTARCH_WORKSPACE_DIR:-.botarch/personal}
    else state=${BOTARCH_WORKSPACE_DIR:-.botarch/local}; fi
fi
if $keep || [[ -n $custom ]]; then
    volume=$(python3 -B scripts/local_state.py "$state" "${2:-}" "$custom" "$remote")
    if $keep && [[ -f "$state/port" ]]; then port=$(<"$state/port"); fi
fi
if [[ $# -gt 0 || -z "${BOTARCH_TEST_DATABASE_URL:-}" ]]; then
    # A workspace never uses an inherited database URL.
    start_postgres
fi

if [[ $# -eq 0 ]]; then
    go test -count=1 -v -run '^Test(AuthenticatedDemo|CoordinatedDemo|AssistantConnectors)$' .
    exit
fi

tmp=$(mktemp -d)
if ! $keep; then state=$tmp; fi
go build -o "$tmp/botarch" .
start_api() {
    local i
    if $keep; then admin=$(<"$state/admin")
    else admin=$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))'); fi
    : >"$tmp/server.log"
    BOTARCH_ADDR="127.0.0.1:$port" BOTARCH_MODE=auth BOTARCH_ADMIN_TOKEN="$admin" \
        DATABASE_URL="$BOTARCH_TEST_DATABASE_URL" "$tmp/botarch" 2>"$tmp/server.log" &
    server_id=$!
    unset DATABASE_URL BOTARCH_TEST_DATABASE_URL BOTARCH_ADMIN_TOKEN
    for ((i=0;i<150;i++)); do
        url=$(sed -n 's|^.*BotArch listening on \(http://127\.0\.0\.1:[0-9]*\)$|\1|p' "$tmp/server.log")
        if [[ -n "$url" ]]; then break; fi
        if ! kill -0 "$server_id" 2>/dev/null; then break; fi
        sleep 0.1
    done
    if [[ -z "$url" ]]; then echo "API failed to start. Check the database and local port $port." >&2; exit 1; fi
    if [[ -n ${BOTARCH_CONNECTOR_ADDR:-} ]]; then
        BOTARCH_CONNECTOR_URL=$(sed -n 's|^.*BotArch connectors listening on \(http://[^ ]*\)$|\1|p' "$tmp/server.log")
        [[ -n $BOTARCH_CONNECTOR_URL ]] || { echo "Connector listener did not start." >&2; exit 1; }
        export BOTARCH_CONNECTOR_URL
    fi
    if $keep && [[ $port == 0 ]]; then (set -C; printf '%s\n' "${url##*:}" >"$state/port"); fi
    export BOTARCH_URL="$url"
}

start_api
if [[ $1 == --restore-check ]]; then
    BOTARCH_ADMIN_TOKEN="$admin" python3 -B tests/restore_smoke.py "$url" seed "$tmp/expected.json"
    stop_api
    docker exec "$pg_id" pg_dump -U postgres -Fc postgres >"$tmp/backup.dump"
    # Retire the entire source before creating a separate empty instance.
    docker rm -fv "$pg_id" >/dev/null
    pg_id=''
    start_postgres
    docker exec -i "$pg_id" pg_restore -U postgres -d postgres --single-transaction \
        --exit-on-error <"$tmp/backup.dump"
    start_api
    BOTARCH_ADMIN_TOKEN="$admin" python3 -B tests/restore_smoke.py "$url" verify "$tmp/expected.json"
    exit
fi
team=(python3 -B team.py)
config+=(--state "$state/team")
existing=$(BOTARCH_ADMIN_TOKEN="$admin" python3 -B - <<'PY'
import os
from botarch import Client
print(len(Client(os.environ["BOTARCH_URL"], os.environ["BOTARCH_ADMIN_TOKEN"]).get("goals")))
PY
)
if $keep && [[ -z $custom && ${2:-} != --personal && -f "$state/ready" && $existing == 0 ]]; then
    echo "The saved workspace has no goals. Check the database volume and backups." >&2
    exit 1
fi
if [[ ! -f "$state/ready" ]]; then
    BOTARCH_ADMIN_TOKEN="$admin" "${team[@]}" init "${config[@]}"
fi
if $keep; then config+=(--wait-for-ready); fi
: >"$tmp/team.log"
"${team[@]}" run "${config[@]}" >"$tmp/team.log" &
team_id=$!
# A recent poll may belong to the previous process. Do not advertise a
# reopened workspace until this supervisor has checked the identity files.
for ((i=0;i<300;i++)); do
    if grep -Fqx 'Team prepared.' "$tmp/team.log"; then break; fi
    if ! kill -0 "$team_id" 2>/dev/null; then break; fi
    sleep 0.1
done
if ! grep -Fqx 'Team prepared.' "$tmp/team.log" || ! kill -0 "$team_id" 2>/dev/null; then
    echo "Team startup failed. Check the configuration, credentials and worker identities." >&2
    exit 1
fi
if [[ -n $custom ]]; then
    printf 'Custom team prepared. %s existing goals. No sample tasks were submitted.\n' "$existing"
    if [[ -n ${BOTARCH_CONNECTOR_URL:-} ]]; then
        printf 'Connector API %s/v1/connector/ · private profiles in %q\n' "$BOTARCH_CONNECTOR_URL" "$state/team"
        printf 'Select external assistants under Allowed specialists when creating a goal.\n'
    fi
elif [[ ${2:-} == --personal ]]; then
    BOTARCH_ADMIN_TOKEN="$admin" python3 -B - <<'PY'
import os
import time
from botarch import Client
api = Client(os.environ["BOTARCH_URL"], os.environ["BOTARCH_ADMIN_TOKEN"])
for _ in range(100):
    team = api.get("bots")
    if not team:
        raise SystemExit("Expected the registered personal team. Check local state and backups.")
    if all(b["recent"] or b["status"] == "offline" for b in team if b["name"].startswith("desk-")):
        break
    time.sleep(.2)
else:
    print("Some team members have not polled. Check Team and Controls.")
print("Choose New goal to work with feedback, tasks, expense totals or Python snippets.")
PY
elif [[ $existing -eq 0 ]]; then
    # Both seeded presets open at the writing decision, after two results.
    if (( $# == 2 )); then
        BOTARCH_ADMIN_TOKEN="$admin" python3 -B examples/review.py --submit --state "$state/team" -- "$2"
    fi
    BOTARCH_ADMIN_TOKEN="$admin" python3 -B - <<'PY'
import os
import time

from botarch import Client, coordinator_id

api = Client(os.environ["BOTARCH_URL"], os.environ["BOTARCH_ADMIN_TOKEN"])
existing = api.get("goals")
goal = existing[0] if existing else api.call("goals", dict(kind="work", title="Make setup easier for a new user",
    priority=10, constraints="Use synthetic data only. Keep all changes local.",
    coordinator_id=coordinator_id(api, "auto"), auto_capabilities=["research", "coding"],
    auto_limit=2), 201)
for _ in range(120):
    data = api.get(f"goals/{goal['id']}")
    if data["work_completed"] == 2 and any(d["status"] == "pending" and d["kind"] == "approval"
                                         for d in data["decisions"]):
        print("Two specialist results are ready. The draft is waiting for approval.")
        break
    time.sleep(0.25)
else:
    raise SystemExit("The example workers did not reach the approval step.")
PY
else
    printf 'Reopened %s existing goals. No new goal was added.\n' "$existing"
fi
if $keep && [[ ! -e "$state/ready" ]]; then (set -C; printf '%s\n' "$volume" >"$state/ready"); fi
printf '\nOpen %s/ in a local browser.\n' "$url"
if $keep; then
    printf 'Read the private admin token with: cat %q\n' "$state/admin"
    printf 'Press Enter or Ctrl+C to stop. Run the same command to resume this workspace.\n'
elif [[ -t 1 ]]; then
    printf 'Temporary admin token: %s\n' "$admin"
else
    printf '%s\n' "$admin" >"$tmp/admin"
    printf 'Read the temporary admin token with: cat %q\n' "$tmp/admin"
fi
if ! $keep; then printf 'Press Enter or Ctrl+C to stop and remove this disposable workspace.\n'; fi
read -r _ || true
