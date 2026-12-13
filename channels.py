"""Private Telegram and Feishu text adapters for a trusted local relay.

The relay authenticates platform events before writing newline-delimited
JSON to stdin. Replies are request bodies on stdout, never network sends.
Only the create command uses an administrator credential.
"""
import argparse
import json
import os
import re
import sys
from http.client import HTTPException
from pathlib import Path

import botarch


def create(args, token):
    if not token:
        raise ValueError("BOTARCH_ADMIN_TOKEN is required for creation")
    if args.provider == "telegram":
        if (not re.fullmatch("[1-9][0-9]{0,18}", args.sender) or args.sender != args.chat
                or args.app or args.tenant):
            raise ValueError("use the same positive private user and chat ID for Telegram")
    elif not all((args.sender, args.chat, args.app, args.tenant)):
        raise ValueError("Feishu requires a sender open ID, private chat, app and tenant")
    client = botarch.Client(args.url, token)
    request = dict(name=args.name, goal_ids=args.goal, ttl_seconds=args.ttl, event_limit=args.max_events)
    with botarch.private_output(args.out) as target:
        credential = client.call("channels", request, 201)
        json.dump(dict(url=args.url, provider=args.provider, sender=args.sender, chat=args.chat,
                       app=args.app, tenant=args.tenant, **credential), target)
    print(f"Channel #{credential['id']} created. Keep the identity file private.")


def read_identity(path):
    with botarch.identity_path(path).open(encoding="utf-8") as f:
        botarch.check_private_file(f.fileno())
        cfg = json.load(f)
    if (not isinstance(cfg, dict) or cfg.get("provider") not in ("telegram", "feishu")
            or not all(isinstance(cfg.get(k), str) and cfg[k] for k in ("channel_token", "url", "sender", "chat"))
            or cfg["provider"] == "feishu" and not (cfg.get("app") and cfg.get("tenant"))):
        raise ValueError("invalid channel identity")
    return cfg


def extract(cfg, update):
    if cfg["provider"] == "telegram":
        msg = update["message"]
        sender = msg["from"]
        if (sender["is_bot"] is not False or type(sender["id"]) is not int
                or type(msg["chat"]["id"]) is not int or msg["chat"]["type"] != "private"
                or str(sender["id"]) != cfg["sender"] or str(msg["chat"]["id"]) != cfg["chat"]
                or any(k in msg for k in ("forward_origin", "via_bot", "sender_chat", "forward_date"))
                or type(msg["message_id"]) is not int or msg["message_id"] <= 0):
            return None
        return str(msg["message_id"]), msg["text"]
    header, event = update["header"], update["event"]
    sender, msg = event["sender"], event["message"]
    if (update["schema"] != "2.0" or header["event_type"] != "im.message.receive_v1"
            or header["app_id"] != cfg["app"] or header["tenant_key"] != cfg["tenant"]
            or sender["sender_type"] != "user" or sender["sender_id"]["open_id"] != cfg["sender"]
            or msg["chat_id"] != cfg["chat"] or msg["chat_type"] != "p2p"
            or msg["message_type"] != "text"):
        return None
    return msg["message_id"], json.loads(msg["content"])["text"]


def status(client, only=None, notices=False):
    lines = []
    for row in client.get("feed"):
        if only is not None and row["id"] != only or notices and not row["notices"]:
            continue
        lines.append(f"#{row['id']} {row['status']} · {row['work_completed']} done · "
                     f"{row['unfinished']} open · {row['notices']} need attention · "
                     f"{row['pending_events']} queued requests")
    return "\n".join(lines)


def respond(client, cfg, update):
    try:
        extracted = extract(cfg, update)
        if not extracted:
            return None
        mid, text = extracted
        if (not isinstance(mid, str) or not mid.strip() or len(mid.encode()) > 128
                or not isinstance(text, str) or len(text.encode()) > 8192):
            return None
        cmd = text.strip().split(maxsplit=2)
        if not cmd:
            return None
        if cmd == ["/inbox"]:
            return status(client, notices=True) or "No outstanding notices."
        if cmd == ["/status"]:
            return status(client) or "No shared goals."
        if len(cmd) >= 2 and re.fullmatch("[1-9][0-9]{0,18}", cmd[1]):
            gid = int(cmd[1])
            if cmd[0] == "/status" and len(cmd) == 2:
                return status(client, only=gid) or "Goal unavailable."
            if cmd[0] == "/note" and len(cmd) == 3 and 0 < len(cmd[2].encode()) <= 4096:
                client.call(f"feed/{gid}/events", dict(event_key=mid, message=cmd[2]), 204)
                return f"Request queued for goal #{gid}. Review progress in BotArch."
        if cmd[0] == "/help":
            return "/status [ID] · /inbox · /note ID text (when enabled). Review decisions in BotArch."
    except (KeyError, IndexError, TypeError, ValueError):
        return None
    except (botarch.APIError, HTTPException, OSError):
        return "Request unavailable or already recorded. Check the local workspace."
    return None


def reply(cfg, message):
    if not message:
        return None
    text = message[:3800]
    if cfg["provider"] == "telegram":
        return dict(chat_id=int(cfg["chat"]), text=text, protect_content=True)
    return dict(receive_id=cfg["chat"], msg_type="text", content=json.dumps({"text": text}, ensure_ascii=False))


def relay(client, cfg, source, output):
    # One bounded frame yields exactly one response. Ignore unmatched inputs
    # without reflecting their contents or disclosing the configured peer.
    limit = 65536
    while line := source.readline(limit + 1):
        message = None
        if len(line) > limit:
            while line and not line.endswith(b"\n"):
                line = source.readline(limit + 1)
        else:
            try:
                message = respond(client, cfg, json.loads(line))
            except (ValueError, RecursionError):
                pass
        print(json.dumps(reply(cfg, message), ensure_ascii=False), file=output, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    setup = sub.add_parser("create", help="Issue a private channel identity for a trusted relay")
    setup.add_argument("provider", choices=("telegram", "feishu"))
    setup.add_argument("--name", required=True)
    setup.add_argument("--sender", required=True)
    setup.add_argument("--chat", required=True)
    setup.add_argument("--app", help="Feishu app ID")
    setup.add_argument("--tenant", help="Feishu tenant key")
    setup.add_argument("--goal", type=int, required=True, action="append")
    setup.add_argument("--max-events", type=int, default=0, help="Lifetime allowance, zero is read-only")
    setup.add_argument("--ttl", type=int, default=86400, help="Credential lifetime in seconds")
    setup.add_argument("--out", type=Path, required=True)
    setup.add_argument("--url", default=os.getenv("BOTARCH_URL", botarch.DEFAULT_URL))
    for action in ("relay", "notify"):
        sub.add_parser(action).add_argument("--identity", type=Path, required=True)
    args = parser.parse_args()
    admin = os.environ.pop("BOTARCH_ADMIN_TOKEN", "")
    try:
        if args.command == "create":
            create(args, admin)
            return 0
        cfg = read_identity(args.identity)
        client = botarch.Client(cfg["url"], cfg.pop("channel_token"))
        if args.command == "relay":
            relay(client, cfg, sys.stdin.buffer, sys.stdout)
        else:
            print(json.dumps(reply(cfg, status(client, notices=True)), ensure_ascii=False))
    except (OSError, ValueError, botarch.APIError, HTTPException) as exc:
        print(botarch.safe(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
