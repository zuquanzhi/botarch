"""Messages from a local relay may only touch explicitly shared goals."""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from http_fixture import admin, api, bot, goal, claim, finish, race

lead = bot("lead", "coordinate")
shared = goal("Secret project title", coordinator_id=lead["id"])
private = goal("Unshared private title", coordinator_id=lead["id"])
finish(lead, claim(lead), {"action": "ask", "message": "Sensitive prompt"})
body = dict(name="local relay", goal_ids=[shared], ttl_seconds=600)
api("channels", body, 403, key=lead["bot_token"])
api("channels", dict(body, goal_ids=[shared, shared]), 409)
api("channels", dict(body, event_limit=101), 400)
api("feed", status=403)
reader = api("channels", body, 201)
key = reader["channel_token"]
for path in ("goals", "overview", "inbox", "audit", "me", "channels", f"goals/{shared}"):
    api(path, key=key, status=401)
api(f"decisions/1", {"action": "approve"}, 401, key=key)
api("feed", key=lead["bot_token"], status=401)
entry, = api("feed", key=key)
assert entry == dict(id=shared, status="active", work_completed=0, unfinished=0,
                     pending=1, notices=1, pending_events=0), entry
event = dict(event_key="local/1", message="Synthetic input")
post = f"feed/{shared}/events"
api(post, event, 403, key=key)
writer = api("channels", dict(body, event_limit=2), 201)
key = writer["channel_token"]
api(f"feed/{private}/events", event, 403, key=key)
api(post, event, 204, key=key)
api(post, event, 409, key=key)
def submit(n):
    return lambda: api(post, dict(event, event_key=str(n)), None, key=key)[0]
assert sorted(race(submit(1), submit(2), submit(3))) == [204, 403, 403]
api(post, event, 409, key=key)
assert api("feed", key=key)[0]["pending_events"] == 2
assert not api(f"goals/{private}/agenda")["events"]
channels = api("channels")
assert channels[0]["events_used"] == 2
assert all(t not in str(channels) + str(api("audit")) for t in (
    "credential_hash", key, reader["channel_token"], "Synthetic input"))
api(f"channels/{writer['id']}", status=204, method="DELETE")
api("feed", status=401, key=key)
api(post, event, 401, key=key)
print("PASS channel-only credential, numeric summaries, scope, dedupe, atomic allowance and revocation")


def telegram(text, message_id=1, sender=42, kind="private", **extra):
    return dict(update_id=message_id, message={"message_id": message_id, "chat": dict(id=42, type=kind),
                "from": dict(id=sender, is_bot=False), "text": text, **extra})


def feishu(text, message_id="om_one", sender="ou_user", app="cli_sample", tenant="synthetic", kind="p2p"):
    return {"schema": "2.0", "header": dict(event_type="im.message.receive_v1", app_id=app, tenant_key=tenant),
            "event": dict(sender=dict(sender_type="user", sender_id=dict(open_id=sender)),
                          message=dict(message_id=message_id, chat_id="oc_direct", chat_type=kind,
                                       message_type="text", content=json.dumps({"text": text})))}


def run(*args, owner=False, lines=""):
    env = {"PATH": os.defpath, "BOTARCH_URL": sys.argv[1], "LANG": "C.UTF-8"}
    if owner:
        env["BOTARCH_ADMIN_TOKEN"] = admin
    out = subprocess.run([sys.executable, "-B", *args], env=env, input=lines, timeout=6,
                         check=True, capture_output=True, text=True)
    assert all(value not in out.stdout + out.stderr for value in
               (admin, "Secret project", "Unshared private", "Sensitive prompt", "Private request", "channel_token"))
    return out.stdout


with tempfile.TemporaryDirectory() as directory:
    for provider, allowed, make, denied in [
        ("telegram", ["--sender", "42", "--chat", "42"], telegram,
         [telegram("/status", sender=55), telegram("/status", kind="group"),
          telegram("/status", forward_origin={}), telegram("/status", via_bot={})]),
        ("feishu", ["--sender", "ou_user", "--chat", "oc_direct", "--app", "cli_sample", "--tenant", "synthetic"],
         feishu, [feishu("/status", sender="other"), feishu("/status", kind="group"),
                  feishu("/status", app="other"), feishu("/status", tenant="other")]),
    ]:
        file = Path(directory) / (provider + ".json")
        run("channels.py", "create", provider, "--name", provider, *allowed, "--goal", str(shared),
            "--max-events", "2", "--out", str(file), owner=True)
        cfg = json.loads(file.read_text())
        raw = [*denied, make("/approve 1"), make("/status"), make("/inbox"),
               make(f"/status {private}"), make(f"/note {shared} Private request"),
               make(f"/note {shared} Private request")]
        lines = "bad JSON\n" + "x" * 70000 + "\n" + "".join(json.dumps(x) + "\n" for x in raw)
        output = run("channels.py", "relay", "--identity", file, lines=lines)
        assert cfg["channel_token"] not in output
        answers = [json.loads(line) for line in output.splitlines()]
        assert answers[:7] == [None] * 7 and len(answers) == len(raw) + 2
        valid = answers[7:]
        if provider == "telegram":
            assert all(m["chat_id"] == 42 and m["protect_content"] for m in valid)
            text = [m["text"] for m in valid]
        else:
            assert all(m["msg_type"] == "text" and m["receive_id"] == "oc_direct" for m in valid)
            text = [json.loads(m["content"])["text"] for m in valid]
        assert f"#{shared} active" in text[0] and f"#{private}" not in text[0]
        assert "1 need attention" in text[1] and "unavailable" in text[2]
        assert "queued" in text[3] and "already recorded" in text[4]
        assert "need attention" in run("channels.py", "notify", "--identity", file)
        assert json.loads(run("botarch.py", "--json", "channels", owner=True))[0]["events_used"] == 1
        run("botarch.py", "disconnect", str(cfg["id"]), owner=True)
        api("feed", status=401, key=cfg["channel_token"])
assert len(api(f"goals/{shared}/agenda")["events"]) == 4
assert api("inbox")["decisions"][0]["status"] == "pending"
print("PASS private Telegram and Feishu relay fixtures, wrong sender and tenant filtered, no message sent")
