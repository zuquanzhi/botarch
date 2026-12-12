#!/usr/bin/env bash
set -euo pipefail
set +x
umask 077
cd "$(dirname "$0")/.."
root=$PWD
hermes=${HERMES_BIN:-/home/ubuntu/.local/bin/hermes}
[[ "$hermes" = /* && -x "$hermes" ]]
command -v docker >/dev/null
tmp=$(mktemp -d)
service_pid=
pg_id=
build_id=
cleanup() {
    if [[ -n "$service_pid" ]]; then kill "$service_pid" 2>/dev/null || true; wait "$service_pid" 2>/dev/null || true; fi
    for id in "$pg_id" "$build_id"; do
        if [[ -n "$id" ]]; then docker rm -fv "$id" >/dev/null 2>&1 || true; fi
    done
    rm -rf -- "$tmp"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
mkdir "$tmp/src" "$tmp/out"
cp ./*.go go.mod go.sum "$tmp/src/"
cp -r migrations assets web "$tmp/src/"
build_id=$(docker create --memory=640m --cpus=1 --user "$(id -u):$(id -g)" \
    -e HOME=/tmp -e GOPATH=/tmp/gopath -e CGO_ENABLED=0 -e GOMEMLIMIT=380MiB -e GOMAXPROCS=1 \
    -v "$tmp/src:/src:ro" -v "$tmp/out:/out" -w /src golang:1.24-bookworm \
    go build -p=1 -o /out/botarch .)
docker start -a "$build_id"
[[ -x "$tmp/out/botarch" ]]
password=$(python3 -c 'import secrets;print(secrets.token_hex(24))')
pg_id=$(POSTGRES_PASSWORD="$password" docker create --name "botarch-smoke-${tmp##*.}" \
    --memory=240m --cpus=1 -p "127.0.0.1:${BOTARCH_SMOKE_PG_PORT:-}:5432" \
    -e POSTGRES_PASSWORD postgres:16 postgres -c shared_buffers=16MB -c max_connections=12)
docker start "$pg_id" >/dev/null
pg_port=$(docker port "$pg_id" 5432/tcp)
# TCP readiness skips the entrypoint's transient Unix-socket-only server.
for ((i=0;i<60;i++)); do
    if docker exec "$pg_id" pg_isready -q -h 127.0.0.1 -U postgres; then break; fi
    sleep 1
done
docker exec "$pg_id" pg_isready -q -h 127.0.0.1 -U postgres
api_port=${BOTARCH_SMOKE_API_PORT:-$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1])')}
[[ "$api_port" =~ ^[0-9]+$ ]] && (( api_port > 0 && api_port < 65536 )) || exit 2
admin=$(python3 -c 'import secrets;print(secrets.token_urlsafe(32))')
BOTARCH_MODE=auth BOTARCH_ADDR="127.0.0.1:$api_port" \
    BOTARCH_ADMIN_TOKEN="$admin" DATABASE_URL="postgres://postgres:$password@$pg_port/postgres?sslmode=disable" \
    python3 -c 'import os,sys; names=("BOTARCH_MODE","BOTARCH_ADDR","BOTARCH_ADMIN_TOKEN","DATABASE_URL"); os.execve(sys.argv[1],[sys.argv[1]],{k:os.environ[k] for k in names})' "$tmp/out/botarch" >/dev/null 2>&1 &
service_pid=$!
for ((i=0;i<100;i++)); do
    kill -0 "$service_pid"
    if python3 -c 'import socket,sys; socket.create_connection(("127.0.0.1",int(sys.argv[1])),0.3).close()' "$api_port" 2>/dev/null; then break; fi
    sleep 0.1
done
kill -0 "$service_pid"
BOTARCH_ADMIN_TOKEN="$admin" python3 -B "$root/scripts/smoke_client.py" "$api_port" "$hermes"
