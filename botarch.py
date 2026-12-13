"""Administer BotArch goals and reply to a coordinator over loopback HTTP."""
import argparse
import ipaddress
import json
import os
import stat
import subprocess
import sys
import time
from http.client import HTTPConnection, HTTPException
from pathlib import Path, PureWindowsPath
from urllib.parse import urlsplit


DEFAULT_URL = "http://127.0.0.1:8080"


def identity_path(path):
    # Cygwin bypasses POSIX permissions for native drive-letter paths, including
    # the paths passed to the demo by a Windows Go test binary.
    if sys.platform == "cygwin" and PureWindowsPath(path).drive:
        path = Path(subprocess.check_output(
            ["/usr/bin/cygpath", "-u", "--", str(path)], text=True).rstrip("\n"))
    return path


def check_private_file(fd):
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or (
            os.name == "posix" and (info.st_uid != os.geteuid() or info.st_mode & 0o077)):
        raise ValueError("identity must be a private file owned by this user (chmod 600)")


def local_origin(value):
    try:
        url = urlsplit(value)
        if (url.scheme == "http" and url.hostname and url.username is None
                and not (url.path or url.query or url.fragment) and url.port != 0
                and ipaddress.ip_address(url.hostname).is_loopback
                and "%" not in url.hostname):
            return url
    except ValueError:
        pass
    raise ValueError("expected a loopback HTTP origin")


class APIError(Exception):
    pass


class Client:
    """Small synchronous client. Never proxy or redirect a workspace bearer."""
    def __init__(self, base, token=None):
        self.origin = local_origin(base)
        if token and (not token.isascii() or not token.isprintable()):
            raise ValueError("invalid bearer credential")
        self.token = token

    def call(self, path, body=None, status=200, method="POST"):
        headers = {"Content-Type": "application/json"}
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        data = json.dumps(body, ensure_ascii=False, allow_nan=False).encode() if body is not None else None
        conn = HTTPConnection(self.origin.hostname, self.origin.port, timeout=5)
        try:
            conn.request(method, "/v1/" + path, data, headers)
            with conn.getresponse() as response:
                payload = response.read()
                allowed = (status,) if isinstance(status, int) else status
                if response.status not in allowed:
                    detail = ""
                    if payload and response.getheader("Content-Type") == "application/json":
                        detail = json.loads(payload).get("error", "")
                    raise APIError(f"{method} {path} returned {response.status} {detail}".strip())
                return json.loads(payload) if payload else None
        finally:
            conn.close()

    def get(self, path):
        return self.call(path, method="GET")


def safe(value):
    # Never interpret control sequences from model output in the terminal.
    return "".join(c if c.isprintable() or c == "\n" else " " for c in str(value))


def describe_item(item):
    result = item["result"]
    if item["state"] == "blocked":
        return f"{item['capability']} [blocked] {result['message']}"
    if item["kind"] == "coordination" and result:
        if result["action"] == "parallel":
            return "Parallel steps — " + ", ".join(t["capability"] for t in result["tasks"])
        if result["action"] == "delegate":
            return f"Proposed {result['capability']} ({result['risk']}) — {result['reason']}"
        return f"{result['action'].title()} — {result['message']}"
    text = json.dumps(result, ensure_ascii=False) if item["state"] == "completed" else item["instruction"]
    return f"{item['capability']} [{item['state']}] {text}"


def show(data, command):
    if command == "goals":
        for g in data:
            print(safe(f"#{g['id']} [{g['status']}] priority={g['priority']} {g['title']}  "
                       f"done={g['work_completed']} open={g['unfinished']} blocked={g.get('blocked', 0)} decisions={g['pending']}"))
    elif command == "bots":
        for bot in data:
            status = "busy" if bot["busy"] else bot["status"]
            poll = bot.get("last_poll_at") or "none"
            print(safe(f"#{bot['id']} {bot['name']} [{status}] {', '.join(bot['capabilities'])} · last poll {poll}"))
    elif command == "show":
        print(safe(f"#{data['id']} {data['title']} [{data['status']}]"))
        if data["constraints"]:
            print(safe(data["constraints"]))
        for item in data["items"]:
            print(safe(f"  #{item['id']} {describe_item(item)}"))
            for attempt in item["attempts"]:
                outcome = "completed" if attempt["completed_at"] else f"lease until {attempt['expires_at']}"
                print(f"    attempt #{attempt['id']} · bot #{attempt['bot_id']} · {outcome}")
                for update in attempt["updates"]:
                    print(safe(f"    bot #{attempt['bot_id']} — {update['message']}"))
        for d in data["decisions"]:
            print(safe(f"  Decision #{d['id']} [{d['status']}] {d['reason']} {d['message']}"))
    elif command == "inbox":
        for d in data["decisions"]:
            print(safe(f"Goal #{d['goal_id']} {d['title']} · decision #{d['id']} [{d['kind']}] {d['reason']}"))
            print(json.dumps(d["proposal"], ensure_ascii=False, indent=2))
        for i in data["stalled"]:
            print(safe(f"Goal #{i['goal_id']} · item #{i['item_id']} stalled on attempt "
                       f"#{i['attempt_id']} — check for effects before retrying. {i['instruction']}"))
        for i in data["unmatched"]:
            print(safe(f"Goal #{i['goal_id']} · item #{i['item_id']} needs a ready bot for {i['capability']}"))
        for i in data.get("holds", []):
            print(safe(f"Goal #{i['goal_id']} · item #{i['item_id']} on hold · {i['reason']} · {i['instruction']}"))
        for i in data.get("waiting", []):
            print(safe(f"Goal #{i['goal_id']} · item #{i['item_id']} waiting since {i['waiting_since']}. "
                       f"No recent poll for {i['capability']}. Check workers and backoff."))
        if not any(data.values()):
            print("No pending decisions or blocked work.")
    else:
        print(json.dumps(data, ensure_ascii=False))


def chat(client, goal_id):
    """Wait for this goal only. Leaving the terminal never closes a goal."""
    seen = set()
    updates = set()
    while True:
        goal = client.get(f"goals/{goal_id}")
        for item in goal["items"]:
            key = (item["id"], item["state"])
            if key not in seen:
                print(safe(f"#{item['id']} {describe_item(item)}"), flush=True)
                seen.add(key)
            for attempt in item.get("attempts", []):
                for update in attempt["updates"]:
                    if update["id"] not in updates:
                        print(safe(f"  bot #{attempt['bot_id']} · {update['message']}"), flush=True)
                        updates.add(update["id"])
        if goal["status"] != "active":
            print(f"Goal is {goal['status']}.")
            return
        pending = next((d for d in goal["decisions"] if d["status"] == "pending"), None)
        last = goal["items"][-1] if goal["items"] else None
        if pending:
            print(safe(pending["reason"]))
            if pending["kind"] == "approval":
                proposal = next(i["result"] for i in goal["items"] if i["id"] == pending["item_id"])
                print(json.dumps(proposal, ensure_ascii=False, indent=2))
                print("Approval permits one attempt by any matching bot at claim time.")
                reply = input("Type approve, reject <reason>, or Enter to leave pending > ").strip()
                if not reply:
                    return
                if reply == "approve":
                    decision = {"action": "approve"}
                elif reply.startswith("reject ") and reply[7:].strip():
                    decision = {"action": "reject", "message": reply[7:].strip()}
                else:
                    print("No decision submitted.")
                    continue
            else:
                reply = input("Answer, or Enter to leave pending > ").strip()
                if not reply:
                    return
                decision = {"action": "answer", "message": reply}
            client.call(f"decisions/{pending['id']}", decision, 204)
        elif last and last["kind"] == "coordination" and last["state"] == "completed" and last["result"]["action"] == "report":
            reply = input("Follow up, or Enter to return > ").strip()
            if not reply:
                return
            client.call(f"goals/{goal_id}/messages", dict(report_id=last["id"], message=reply), 204)
        elif not goal["coordinator_id"]:
            print("Manual goal. Use the item command to add work.")
            return
        else:
            inbox = client.get("inbox")
            blocked = {k: [x for x in v if x["goal_id"] == goal_id] for k, v in inbox.items()}
            if blocked["stalled"] or blocked["unmatched"] or blocked.get("waiting") or blocked.get("holds"):
                show(blocked, "inbox")
                return
            time.sleep(1)


def register(client, args):
    path = identity_path(args.out)
    if path.suffix != ".json":
        raise ValueError("use a private .json identity path")
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    # Reserve the file before issuing the one-time credential.
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as output:
            check_private_file(output.fileno())
            bot = client.call("bots", dict(name=args.name, capabilities=args.capabilities, status="ready"), 201)
            if not bot.get("bot_token"):
                raise APIError("registration requires an auth-mode service")
            json.dump(dict(url=args.url, id=bot["id"], bot_token=bot["bot_token"]), output)
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return {"id": bot["id"], "identity": str(args.out)}


def coordinator_id(client, lead):
    if lead == "auto":
        choices = [b["id"] for b in client.get("bots")
                   if b["status"] == "ready" and b["authenticated"] and "coordinate" in b["capabilities"]]
        if len(choices) != 1:
            raise ValueError("expected one ready coordinator. Check 'bots' and set --lead ID")
        return choices[0]
    if not lead.isdecimal() or int(lead) < 1:
        raise ValueError("--lead requires a positive bot ID or auto")
    return int(lead)


def run(client, args):
    cmd = args.command
    if cmd == "register":
        return register(client, args)
    if cmd in ("goals", "bots", "inbox"):
        return client.get(cmd)
    if cmd == "goal":
        if args.chat and args.json:
            raise ValueError("--chat is interactive and cannot be combined with --json")
        spec = dict(kind=args.kind, title=args.title, priority=args.priority, constraints=args.constraints)
        if args.lead is not None or args.chat:
            lead = coordinator_id(client, args.lead if args.lead is not None else "auto")
            spec.update(coordinator_id=lead, auto_capabilities=args.auto, auto_limit=args.limit)
            if args.backup is not None:
                if args.backup <= 0 or args.backup == lead:
                    raise ValueError("--backup requires a different positive coordinator ID")
                spec["backup_coordinator_id"] = args.backup
        elif args.auto or args.limit or args.backup is not None:
            raise ValueError("--auto, --limit and --backup require --lead or --chat")
        created = client.call("goals", spec, 201)
        if args.chat:
            print(f"Goal #{created['id']} · return later with: python3 botarch.py chat {created['id']}", flush=True)
            return chat(client, created["id"])
        return created
    if cmd == "show":
        return client.get(f"goals/{args.id}")
    if cmd == "chat":
        return chat(client, args.id)
    if cmd == "item":
        return client.call(f"goals/{args.id}/items", dict(capability=args.capability, instruction=args.text), 201)
    if cmd in ("pause", "resume", "close", "priority"):
        if cmd == "priority":
            change = {"priority": args.value}
        else:
            change = {"status": {"pause": "paused", "resume": "active", "close": "closed"}[cmd]}
        client.call(f"goals/{args.id}", change, 204, "PATCH")
    elif cmd == "message":
        client.call(f"goals/{args.id}/messages", dict(report_id=args.report, message=args.text), 204)
    elif cmd in ("retry", "skip"):
        client.call(f"items/{args.id}/recovery", dict(attempt_id=args.attempt, action=cmd, message=args.text), 204)
    elif cmd in ("answer", "approve", "reject"):
        client.call(f"decisions/{args.id}", dict(action=cmd, message=getattr(args, "text", "")), 204)
    return {"id": args.id, "action": cmd}


def parser():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--url", default=os.environ.get("BOTARCH_URL", DEFAULT_URL))
    p.add_argument("--json", action="store_true", help="Print machine-readable output")
    sub = p.add_subparsers(dest="command", required=True)
    bot = sub.add_parser("register", help="Register a bot and write its private identity once")
    bot.add_argument("name")
    bot.add_argument("capabilities", nargs="+")
    bot.add_argument("--out", type=Path, required=True)
    goal = sub.add_parser("goal", help="Create a manual or coordinator-led goal")
    goal.add_argument("title")
    goal.add_argument("--kind", choices=["work", "life"], default="work")
    goal.add_argument("--priority", type=int, default=0)
    goal.add_argument("--constraints", default="")
    goal.add_argument("--lead", help="ID of the coordinator bot, or auto if exactly one is ready")
    goal.add_argument("--backup", type=int, help="Trust this second coordinator with the same goal context on expiry or a two-minute wait")
    goal.add_argument("--chat", action="store_true", help="Follow the new goal interactively (implies --lead auto)")
    goal.add_argument("--auto", nargs="+", default=[], help="Preauthorized routine capabilities")
    goal.add_argument("--limit", type=int, default=0, help="Maximum automatically delegated steps")
    for name in ("goals", "bots", "inbox"):
        sub.add_parser(name, help="List " + name)
    for name in ("show", "chat", "pause", "resume", "close", "priority", "item", "message",
                 "approve", "answer", "reject", "retry", "skip"):
        command = sub.add_parser(name, help=(
            "Permanently close a goal and cancel outstanding work" if name == "close" else
            "Follow a goal, answer questions and review proposals" if name == "chat" else name.capitalize()))
        target = ("decision" if name in ("approve", "answer", "reject") else
                  "item" if name in ("retry", "skip") else "goal")
        command.add_argument("id", type=int, metavar=target.upper() + "_ID")
        if name == "priority":
            command.add_argument("value", type=int)
        elif name == "item":
            command.add_argument("capability")
        elif name == "message":
            command.add_argument("report", type=int, metavar="REPORT_ITEM_ID")
        elif name in ("retry", "skip"):
            command.add_argument("attempt", type=int, metavar="ATTEMPT_ID")
        if name in ("answer", "reject", "retry", "skip", "item", "message"):
            command.add_argument("text")
    return p


def main():
    args = parser().parse_args()
    token = os.environ.pop("BOTARCH_ADMIN_TOKEN", "")
    if not token:
        sys.exit("BOTARCH_ADMIN_TOKEN required")
    try:
        data = run(Client(args.url, token), args)
        if data is not None:
            if args.json:
                print(json.dumps(data, ensure_ascii=False))
            else:
                show(data, args.command)
    except (KeyboardInterrupt, EOFError):
        return 130
    except (APIError, OSError, ValueError, HTTPException) as exc:
        print(safe(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
