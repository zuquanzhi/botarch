"""Administer BotArch goals and reply to a coordinator over loopback HTTP."""
import argparse
import ipaddress
import json
import os
import re
import stat
import subprocess
import sys
import time
from contextlib import contextmanager
from http.client import HTTPConnection, HTTPException
from pathlib import Path, PureWindowsPath
from urllib.parse import urlsplit


DEFAULT_URL = "http://127.0.0.1:8080"
LIST_COMMANDS = ("goals", "bots", "inbox", "overview", "policy", "skills", "audit", "channels")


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
    def __init__(self, message, status=None, detail=""):
        super().__init__(message)
        self.status, self.detail = status, detail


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
                    raise APIError(f"{method} {path} returned {response.status} {detail}".strip(),
                                   response.status, detail)
                return json.loads(payload) if payload else None
        finally:
            conn.close()

    def get(self, path):
        return self.call(path, method="GET")


class ConnectorClient:
    """Only the dedicated listener and a single specialist's profile."""
    def __init__(self, path):
        with identity_path(path).open(encoding="utf-8") as f:
            check_private_file(f.fileno())
            data = json.load(f)
        if (not isinstance(data, dict) or set(data) != {"url", "origin", "id", "connector_token"}
                or type(data["id"]) is not int or data["id"] < 1
                or not all(isinstance(data[k], str) for k in ("url", "origin", "connector_token"))
                or not re.fullmatch(r"[\w-]{43}", data["connector_token"], re.ASCII)):
            raise ValueError("invalid connector profile")
        self.id = data["id"]
        self.origin = data["origin"]
        self.url = data["url"]
        if local_origin(self.origin) == local_origin(self.url):
            raise ValueError("connectors require a separate listener")
        self.client = Client(self.url, data["connector_token"])

    def call(self, action, args):
        if action == "status" and not args:
            return self.client.get("connector/status")
        if action not in ("claim", "complete", "block"):
            raise ValueError("unknown connector operation")
        return self.client.call("connector/" + action, args)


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
    if command == "overview":
        for g in data:
            print(safe(f"#{g['id']} [{g['status']}] {g['title']} · done {g['work_completed']} · "
                       f"open {g['unfinished']} · decisions {g['pending']} · units {g['spent_units']}/{g['budget_units']}"))
            if g["report"]:
                print(safe(f"  Latest report · {g['report']}"))
            if g["next_review"]:
                print(safe(f"  Next review · {g['next_review']}"))
    elif command == "goals":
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
                print("Approval permits one attempt per proposed step by an eligible bot at claim time.")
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


@contextmanager
def private_output(path):
    path = identity_path(path)
    if path.suffix != ".json":
        raise ValueError("use a private .json identity path")
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    # Reserve the file before issuing the one-time credential.
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as output:
            check_private_file(output.fileno())
            yield output
    except BaseException:
        path.unlink(missing_ok=True)
        raise


def register(client, args):
    connector = getattr(args, "connector", False) or getattr(args, "mode", None) == "connector"
    if connector and not args.out.name.endswith(".connector.json"):
        raise ValueError("use a private .connector.json path")
    with private_output(args.out) as output:
        body = dict(name=args.name, capabilities=args.capabilities, status="ready")
        if connector:
            body["connector"] = True
        if getattr(args, "cost_units", None) is not None:
            body["cost_units"] = args.cost_units
        bot = client.call("bots", body, 201)
        if connector:
            local_origin(bot["connector_url"])
            json.dump(dict(url=bot["connector_url"], origin=args.url, id=bot["id"],
                           connector_token=bot["connector_token"]), output)
        elif not bot.get("bot_token"):
            raise APIError("registration requires an auth-mode service")
        else:
            json.dump(dict(url=args.url, id=bot["id"], bot_token=bot["bot_token"]), output)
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
    if cmd in LIST_COMMANDS:
        return client.get(cmd)
    if cmd == "disconnect":
        client.call(f"channels/{args.id}", None, 204, "DELETE")
        return {"id": args.id, "action": cmd}
    if cmd == "replace-bot":
        body = dict(from_bot_id=args.old, to_bot_id=args.new, unfinished_items=args.items)
        client.call(f"goals/{args.id}/replace-bot", body, 204)
        return {"id": args.id, "action": cmd, "status": "paused"}
    if cmd == "automation":
        goal = client.get(f"goals/{args.id}")
        previous = {key: goal[key] for key in ("auto_limit", "auto_capabilities")}
        next_rules = dict(auto_limit=args.limit, auto_capabilities=args.auto or [])
        body = dict(previous=previous, next=next_rules, auto_used=goal["auto_used"])
        client.call(f"goals/{args.id}/automation", body, 204, "PUT")
        return {"id": args.id, "auto_used": goal["auto_used"], **next_rules}
    if cmd in ("controls", "bot-settings"):
        keys = (("stopped", "daily_limit_units", "review_capabilities") if cmd == "controls" else
                ("status", "cost_units", "revoke"))
        change = {key: getattr(args, key) for key in keys if getattr(args, key) is not None}
        if not change or ("revoke" in change and len(change) != 1):
            raise ValueError("specify a change. Use --revoke on its own")
        path = "policy" if cmd == "controls" else f"bots/{args.id}"
        client.call(path, change, 204, "PATCH")
        return client.get("policy") if cmd == "controls" else {"id": args.id, "action": cmd}
    if cmd == "goal":
        if args.chat and args.json:
            raise ValueError("--chat is interactive and cannot be combined with --json")
        spec = dict(kind=args.kind, title=args.title, priority=args.priority, constraints=args.constraints)
        for key in ("success_criteria", "initial_request", "budget_units", "worker_ids", "artifact_readers", "target_at", "adaptive"):
            if getattr(args, key) is not None:
                spec[key] = getattr(args, key)
        if args.lead is not None or args.chat:
            lead = coordinator_id(client, args.lead if args.lead is not None else "auto")
            spec.update(coordinator_id=lead, auto_capabilities=args.auto, auto_limit=args.limit)
            if args.backup is not None:
                if args.backup <= 0 or args.backup == lead:
                    raise ValueError("--backup requires a different positive coordinator ID")
                spec["backup_coordinator_id"] = args.backup
        elif args.auto or args.limit or args.backup is not None or args.initial_request:
            raise ValueError("--auto, --limit, --request and --backup require --lead or --chat")
        created = client.call("goals", spec, 201)
        if args.chat:
            print(f"Goal #{created['id']} · return later with: python3 botarch.py chat {created['id']}", flush=True)
            return chat(client, created["id"])
        return created
    if cmd == "show":
        return client.get(f"goals/{args.id}")
    if cmd == "agenda":
        return client.get(f"goals/{args.id}/agenda")
    if cmd == "event":
        return client.call(f"goals/{args.id}/events", dict(event_key=args.key, message=args.text), 201)
    if cmd == "chat":
        return chat(client, args.id)
    if cmd == "item":
        return client.call(f"goals/{args.id}/items", dict(capability=args.capability, instruction=args.text), 201)
    if cmd in ("pause", "resume", "close", "priority", "budget"):
        if cmd in ("priority", "budget"):
            change = {"priority" if cmd == "priority" else "budget_units": args.value}
        else:
            change = {"status": {"pause": "paused", "resume": "active", "close": "closed"}[cmd]}
        client.call(f"goals/{args.id}", change, 204, "PATCH")
    elif cmd == "schedule":
        body = dict(next_at=args.next_at, every_seconds=args.every, remaining=args.times, instruction=args.text)
        client.call(f"goals/{args.id}/schedule", body, 204, "PUT")
    elif cmd == "unschedule":
        client.call(f"goals/{args.id}/schedule", None, 204, "DELETE")
    elif cmd == "review":
        body = dict(rating=args.rating, comment=args.text)
        if args.report is not None:
            body["report_id"] = args.report
        client.call(f"items/{args.id}/reviews", body, 204)
    elif cmd == "authorize":
        client.call(f"items/{args.id}/authorize", {"action": "approve"}, 204)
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
    bot.add_argument("--cost-units", type=int, help="Fixed estimate charged per acquired lease")
    bot.add_argument("--connector", action="store_true", help="Register an explicitly assigned pull-only specialist")
    goal = sub.add_parser("goal", help="Create a manual or coordinator-led goal")
    goal.add_argument("title")
    goal.add_argument("--kind", choices=["work", "life"], default="work")
    goal.add_argument("--priority", type=int, default=0)
    goal.add_argument("--constraints", default="")
    goal.add_argument("--request", dest="initial_request", help="First assignment or sample input for the coordinator")
    goal.add_argument("--criteria", dest="success_criteria", help="Evidence needed for the goal")
    goal.add_argument("--workers", dest="worker_ids", type=int, nargs="+", help="Trusted specialist IDs")
    goal.add_argument("--artifact-readers", type=int, nargs="+",
                      help="Subset of --workers allowed to read text attached to successful work")
    goal.add_argument("--budget-units", type=int, help="Lifetime cap on configured attempt costs")
    goal.add_argument("--target-at", help="Target time with timezone in RFC 3339 format")
    goal.add_argument("--adaptive", action="store_true", default=None, help="Opt into measured routing and aging")
    goal.add_argument("--lead", help="ID of the coordinator bot, or auto if exactly one is ready")
    goal.add_argument("--backup", type=int, help="Trust this second coordinator with the same goal context on expiry or a two-minute wait")
    goal.add_argument("--chat", action="store_true", help="Follow the new goal interactively (implies --lead auto)")
    goal.add_argument("--auto", nargs="+", default=[], help="Preauthorized routine capabilities")
    goal.add_argument("--limit", type=int, default=0, help="Maximum automatically delegated steps")
    for name in LIST_COMMANDS:
        sub.add_parser(name, help="List " + name)
    disconnect = sub.add_parser("disconnect", help="Permanently revoke a channel credential")
    disconnect.add_argument("id", type=int, metavar="CHANNEL_ID")
    replace = sub.add_parser("replace-bot", help="Replace a revoked identity on one paused goal")
    replace.add_argument("id", type=int, metavar="GOAL_ID")
    replace.add_argument("old", type=int, metavar="REVOKED_BOT_ID")
    replace.add_argument("new", type=int, metavar="NEW_BOT_ID")
    replace.add_argument("--items", type=int, nargs="*", default=[], metavar="ID",
                         help="Confirm every currently queued or leased item ID")
    automation = sub.add_parser("automation", help="Set permissions for future proposals on a goal")
    automation.add_argument("id", type=int, metavar="GOAL_ID")
    automation.add_argument("--limit", type=int, required=True, help="Lifetime total, including steps already used")
    rules = automation.add_mutually_exclusive_group(required=True)
    rules.add_argument("--auto", nargs="+", help="Replace the automatic capability list")
    rules.add_argument("--review-all", action="store_true", help="Require approval for all future proposals")
    controls = sub.add_parser("controls", help="Change workspace policy. Stop invalidates all live leases.")
    state = controls.add_mutually_exclusive_group()
    state.add_argument("--stop", dest="stopped", action="store_true", default=None)
    state.add_argument("--resume", dest="stopped", action="store_false", default=None)
    controls.add_argument("--daily-limit-units", type=int)
    review = controls.add_mutually_exclusive_group()
    review.add_argument("--review", dest="review_capabilities", nargs="+",
                        help="Replace the set of capabilities requiring approval")
    review.add_argument("--clear-review", dest="review_capabilities", action="store_const", const=[],
                        help="Clear the workspace list of capabilities requiring approval")
    settings = sub.add_parser("bot-settings", help="Change one registration")
    settings.add_argument("id", type=int, metavar="BOT_ID")
    settings.add_argument("--status", choices=("ready", "offline"))
    settings.add_argument("--cost-units", type=int)
    settings.add_argument("--revoke", action="store_true", default=None, help="Permanently revoke this credential")
    for name in ("show", "chat", "pause", "resume", "close", "priority", "item", "message",
                 "approve", "answer", "reject", "retry", "skip", "budget", "agenda", "schedule",
                 "unschedule", "event", "review", "authorize"):
        command = sub.add_parser(name, help=(
            "Permanently close a goal and cancel outstanding work" if name == "close" else
            "Approve one attempt for a policy-held item" if name == "authorize" else
            "Replace the review schedule for a coordinated goal" if name == "schedule" else
            "Submit a deduplicated request for the next available round" if name == "event" else
            "Rate a specialist result and optionally request revision" if name == "review" else
            "Follow a goal, answer questions and review proposals" if name == "chat" else name.capitalize()))
        target = ("decision" if name in ("approve", "answer", "reject") else
                  "item" if name in ("retry", "skip", "review", "authorize") else "goal")
        command.add_argument("id", type=int, metavar=target.upper() + "_ID")
        if name in ("priority", "budget"):
            command.add_argument("value", type=int)
        elif name == "schedule":
            command.add_argument("next_at", metavar="RFC3339")
            command.add_argument("--every", type=int, default=0, help="Interval in seconds, minimum 60")
            command.add_argument("--times", type=int, default=1, help="Run count from 1 to 100")
        elif name == "event":
            command.add_argument("key", metavar="EVENT_KEY")
        elif name == "review":
            command.add_argument("rating", type=int, choices=range(1, 6))
            command.add_argument("--report", type=int, metavar="REPORT_ITEM_ID",
                                 help="Request a new round using the latest report")
        elif name == "item":
            command.add_argument("capability")
        elif name == "message":
            command.add_argument("report", type=int, metavar="REPORT_ITEM_ID")
        elif name in ("retry", "skip"):
            command.add_argument("attempt", type=int, metavar="ATTEMPT_ID")
        if name in ("answer", "reject", "retry", "skip", "item", "message", "schedule", "event", "review"):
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
