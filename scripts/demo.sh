#!/usr/bin/env bash
# Provision only. Both scenarios exercise the authenticated HTTP service.
set -euo pipefail
set +x
cd "$(dirname "$0")/.."
command -v go >/dev/null
command -v python3 >/dev/null

if [[ -z "${BOTARCH_TEST_DATABASE_URL:-}" ]]; then
    password=$(python3 -c 'import secrets; print(secrets.token_hex(24))')
    pg_id=$(POSTGRES_PASSWORD="$password" docker run -d --rm -e POSTGRES_PASSWORD \
        -p 127.0.0.1::5432 postgres:16)
    trap 'docker rm -fv "$pg_id" >/dev/null 2>&1 || true' EXIT
    trap 'exit 130' INT
    trap 'exit 143' TERM
    for ((i=0;i<60;i++)); do
        if docker exec "$pg_id" pg_isready -q -h 127.0.0.1 -U postgres; then break; fi
        sleep 1
    done
    docker exec "$pg_id" pg_isready -q -h 127.0.0.1 -U postgres
    addr=$(docker port "$pg_id" 5432/tcp)
    export BOTARCH_TEST_DATABASE_URL="postgres://postgres:$password@$addr/postgres?sslmode=disable"
fi

go test -count=1 -v -run '^Test(Authenticated|Coordinated)Demo$' .
