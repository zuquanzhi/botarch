"""Bounded change detection for examples/review.py. Only the nine indicators enter an event."""
import json
import os
import tempfile
import time
from http.client import HTTPException
from pathlib import Path

import botarch
from review_bot import CHECKS, digest


def directory_id(project):
    if not project.is_dir():
        raise ValueError("Expected a project directory")
    return digest(os.path.normcase(str(project.resolve())))


def provision(args, client, spec):
    if not args.watch_file.name.endswith(".channel.json"):
        raise ValueError("Choose a private filename ending in .channel.json")
    project_key = directory_id(args.project)
    if args.watch_file.with_name(args.watch_file.name + ".state").exists():
        raise ValueError("A checkpoint already exists. Choose a new watcher filename")
    with botarch.private_output(args.watch_file) as target:
        gid = client.call("goals", spec, 201)["id"]
        try:
            credential = client.call("channels", dict(name=f"Project changes #{gid}", goal_ids=[gid],
                ttl_seconds=(args.ttl_days or 1) * 86400, event_limit=args.rounds - 1), 201)
            json.dump(dict(url=args.url, provider="project-review-v2", directory=project_key, goal_id=gid,
                           allowance=args.rounds - 1, baseline=digest(spec["constraints"]), **credential), target)
        except Exception as exc:
            raise ValueError(f"Goal #{gid} exists. Check its channel in Controls before retrying setup.") from exc
    return gid


def claim_file(source):
    try:
        if os.name == "posix":
            import fcntl
            fcntl.flock(source, fcntl.LOCK_EX | fcntl.LOCK_NB)
        else:
            import msvcrt
            msvcrt.locking(source.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError as exc:
        raise ValueError("Watcher identity is in use or cannot be locked") from exc


def checkpoint(path, state):
    # Never rewrite the credential. The sidecar contains only counters,
    # hashes, and at most one pending snapshot of the nine booleans.
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", encoding="ascii", delete=False) as tmp:
        try:
            json.dump(state, tmp)
            tmp.flush()
            os.fsync(tmp.fileno())
        except BaseException:
            tmp.close()
            Path(tmp.name).unlink(missing_ok=True)
            raise
    try:
        os.replace(tmp.name, path)
    except BaseException:
        Path(tmp.name).unlink(missing_ok=True)
        raise


def check(client, cfg, state, path, scan):
    gid = cfg["goal_id"]
    if state["sent"] >= cfg["allowance"]:
        return "Change allowance used.", True
    if "pending" not in state:
        rows = client.get("feed")
        if len(rows) != 1 or rows[0]["id"] != gid:
            raise ValueError("The watcher requires its original, single-goal channel")
        row = rows[0]
        if row["status"] == "closed":
            return "Goal closed.", True
        if row["status"] != "active" or row["pending"] or row["pending_events"] or row["unfinished"]:
            return "Waiting for the current round.", False
        facts = scan()
        body = json.dumps(dict(profile="project-review-v2", facts=facts), sort_keys=True)
        if digest(body) == state["last"]:
            return "Indicators unchanged.", False
        state["pending"] = facts
        checkpoint(path, state)

    facts = state["pending"]
    fields = {key for group in CHECKS.values() for key in group}
    if not isinstance(facts, dict) or set(facts) != fields or any(type(v) is not bool for v in facts.values()):
        raise ValueError("Invalid project snapshot in the watcher checkpoint")
    body = json.dumps(dict(profile="project-review-v2", facts=facts), sort_keys=True)
    key = f"review/{state['sent'] + 1}/{digest(body)}"
    try:
        client.call(f"feed/{gid}/events", dict(event_key=key, message=body), 204)
    except botarch.APIError as exc:
        if exc.status != 409 or exc.detail != "event already recorded":
            raise
    updated = dict(channel=cfg["id"], last=digest(body), sent=state["sent"] + 1)
    checkpoint(path, updated)
    state.clear()
    state.update(updated)
    left = cfg["allowance"] - updated["sent"]
    return f"Goal #{gid} snapshot queued. {left} change requests remaining.", left == 0


def watch(args, inspect):
    os.environ.pop("BOTARCH_ADMIN_TOKEN", None)
    path = botarch.identity_path(args.watch)
    sidecar = path.with_name(path.name + ".state")
    with path.open(encoding="utf-8") as source:
        botarch.check_private_file(source.fileno())
        claim_file(source)
        cfg = json.load(source)
        if cfg.get("provider") != "project-review-v2" or cfg.get("directory") != directory_id(args.project):
            raise ValueError("Use the identity created for this project directory")
        client = botarch.Client(cfg["url"], cfg["channel_token"])
        state = dict(channel=cfg["id"], last=cfg["baseline"], sent=0)
        if sidecar.exists():
            with sidecar.open(encoding="ascii") as saved:
                botarch.check_private_file(saved.fileno())
                state = json.load(saved)
            if state.get("channel") != cfg["id"] or not 0 <= state["sent"] <= cfg["allowance"]:
                raise ValueError("Unexpected watcher checkpoint")
        previous = None
        while True:
            try:
                message, done = check(client, cfg, state, sidecar, lambda: inspect(args.project))
            except botarch.APIError as exc:
                if exc.status and exc.status < 500:
                    raise ValueError("Check channel expiry, remaining allowance and goal access") from exc
                if args.once:
                    raise
                message, done = "Workspace unavailable. Will retry.", False
            except (ConnectionError, TimeoutError, HTTPException):
                if args.once:
                    raise
                message, done = "Workspace unavailable. Will retry.", False
            if message != previous:
                print(message, flush=True)
                previous = message
            if args.once or done:
                return
            time.sleep(args.interval or 300)
