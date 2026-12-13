# Back up and recover a workspace

[Run BotArch](runner.md) · [HTTP API](api.md) · [Executable recovery test](../tests/restore_smoke.py)

The database holds the goals, attempts, reports, scheduled requests, file versions, grants and credential digests. The local identity files hold the actual credentials. Back up both, keep the backups private and keep an independent record of revocations. A copy of the database cannot recover a lost worker token.

## Rehearse with disposable data

From a checkout with Go 1.22+, Bash, POSIX Python 3.11+ and Docker, run the following command.

```bash
bash scripts/demo.sh --restore-check
```

This compiles the service and starts PostgreSQL 16 with a random local port and password. It ignores any configured database URL. The test saves a file, revises it, records messages and a pending approval, configures a schedule and interrupts an active worker. It stops grants before the dump. It then removes the disposable source container and restores the archive into a second empty instance.

The second API process uses a new admin token. It compares the original goal records, inbox, history, messages, file versions, events, channel grants and audit records through HTTP. The previously revoked worker and channel remain revoked. The old administrator and lease are denied. Once the operator resumes, a pending decision can be approved once and the interrupted work can be reclaimed.

The exercise deletes its own temporary archive on exit. It does not create a backup of your persistent workspace.

## Keep a recoverable copy

Use the PostgreSQL tools for your installation. The examples assume that connection settings and authentication are already available to the local PostgreSQL client, that the database is named `botarch` and that you own its contents. Keep credentials out of command arguments. Substitute the actual database names. Check the target host before starting.

1. For a planned maintenance window, stop new owner requests and external inbound relays. Stop workers after reviewing any work already running. Use `python3 botarch.py controls --stop` to fence leases before making the copy. Take care with work that might have reached an external service.
2. Stop the API after the policy change. Store a [custom-format database archive](https://www.postgresql.org/docs/16/app-pgdump.html) in a private location outside the source checkout. Also record the BotArch revision, PostgreSQL version and roles needed to restore it. A single-database dump excludes cluster-wide roles and tablespaces.
3. Store the private identities, trusted team configuration, stable API origin and admin secret separately. Protect the archive as carefully as the data it contains. File history can include revoked versions.
4. Keep a protected copy outside the machine and rehearse recovery. A working login and checked results after restoration are stronger evidence than a successful dump exit code.

```bash
umask 077
backup_dir="$(mktemp -d "$HOME/botarch-backup.XXXXXXXX")"
pg_dump -Fc --file="$backup_dir/botarch.dump" --dbname=botarch
pg_restore --list "$backup_dir/botarch.dump" > "$backup_dir/contents.txt"
```

## Restore without starting twice

Restore a trusted archive into a **new empty database** on an isolated host or local instance. Keep the old API, workers, relays and schedulers stopped. Only restore archives from sources you trust. [PostgreSQL's restore guide](https://www.postgresql.org/docs/16/app-pgrestore.html) describes required privileges, ownership and transaction behavior.

```bash
createdb --template=template0 botarch_rehearsal &&
  pg_restore --single-transaction --exit-on-error \
    --dbname=botarch_rehearsal "$backup_dir/botarch.dump"
```

- Start only the authenticated API with the restored database and the intended revision. Review the migration history before upgrading the restored copy. Keep the listener on a loopback IP.
- Confirm `python3 botarch.py policy` shows a stopped workspace. For an unexpected crash or an older backup, stop the workspace **before** reconnecting any workers or external clients. Use a new owner credential when necessary.
- Reconcile credential revocations and permission changes made **after** the backup. Inspect `bots`, `channels`, `audit`, sharing settings, queued events and schedules. An older archive can restore an older grant. Revoke it before resuming.
- Compare goal histories, inbox decisions, file contents and execution estimates with your records. Check external side effects separately. A completed external operation may be absent from a restored database.
- Only after choosing one authoritative database should you re-enable its workers. Identity files are bound to the exact local API origin. Use `python3 botarch.py controls --resume` once it is safe to issue new leases.

Restore exercises do not provide automatic failover, point-in-time recovery or an off-machine backup service. Retention, encryption and restore frequency remain operator choices.
