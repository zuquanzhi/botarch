"""Change authority without rewriting a goal, its pending decisions or its historical recipients."""
import json
import os
import subprocess
import sys

from http_fixture import admin, api, bot, goal, claim, finish, patch, race

lead, backup = bot("owner bot", "coordinate"), bot("standby", "coordinate")
old, new = bot("previous", "inspect"), bot("new", "inspect")
extra = bot("extra", "inspect", "write")
priced = bot("priced", "inspect", cost=2)
oid, nid = old["id"], new["id"]
gid = goal("Repair this goal", coordinator_id=lead["id"], backup_coordinator_id=backup["id"],
           worker_ids=[oid], artifact_readers=[oid], auto_capabilities=["inspect"], auto_limit=2)
path = f"goals/{gid}"
replace = path + "/replace-bot"
other = goal("Leave this goal alone", worker_ids=[oid])
turn = claim(lead)
proposal = dict(action="delegate", capability="inspect", risk="routine", reason="Test", instruction="Inspect")
finish(lead, turn, proposal)
job = claim(old)
api(path + "/thread", dict(kind="note", body="Not for the replacement", to=[oid], client_id="only-old"), 201)
api(path + "/knowledge", dict(kind="memory", title="Private", source="owner",
                             content="Restricted note", visible_to=[oid]), 201)
body = dict(from_bot_id=oid, to_bot_id=nid, unfinished_items=[job["id"]])
api(replace, body, 403, key=new["bot_token"])
api(replace, dict(body, to_bot_id=oid), 400)
api(replace, dict(from_bot_id=oid, to_bot_id=nid), 400)
patch(path, status="paused")
api(replace, body, 409)
patch(f"bots/{oid}", revoke=True)
patch(path, status="active")
api(replace, body, 409)
patch(path, status="paused")
for invalid in (dict(body, to_bot_id=extra["id"]), dict(body, to_bot_id=priced["id"]),
                dict(body, unfinished_items=[]), dict(body, unfinished_items=[job["id"]] * 2)):
    api(replace, invalid, 409)
assert sorted(race(*[lambda: api(replace, body, None)[0] for _ in range(2)])) == [204, 409]
after = api(path)
assert after["status"] == "paused" and after["worker_ids"] == [nid] and after["artifact_readers"] == []
assert after["auto_used"] == 1 and after["items"][-1]["attempts"][0]["bot_id"] == oid
assert api(f"goals/{other}")["worker_ids"] == [oid]
claim(new, 204)
patch(path, status="active")
reclaimed = claim(new)
assert reclaimed["id"] == job["id"] and reclaimed["lease_token"] != job["lease_token"]
assert "messages" not in reclaimed and "memory" not in reclaimed
finish(old, job, {"late": True}, 401)
finish(new, reclaimed, {"checked": True})
finish(lead, claim(lead), dict(proposal, risk="permission"))
pending, = api("inbox")["decisions"]
patch(f"bots/{lead['id']}", revoke=True)
patch(path, status="paused")
cmd = subprocess.run([sys.executable, "-B", "botarch.py", "--json", "--url", sys.argv[1],
                      "replace-bot", str(gid), str(lead["id"]), str(backup["id"])],
                     capture_output=True, text=True, check=True, timeout=10,
                     env=dict(PATH=os.defpath, BOTARCH_ADMIN_TOKEN=admin))
assert json.loads(cmd.stdout)["status"] == "paused"
state = api(path)
assert state["coordinator_id"] == backup["id"] and state["backup_coordinator_id"] is None
assert state["decisions"][0]["status"] == "pending" and state["work_completed"] == 1
patch(path, status="active")
api(f"decisions/{pending['id']}", dict(action="reject", message="No extra work"), 204)
next_turn = claim(backup)
assert next_turn["context"]["history"][-1]["decision"] == "rejected"
finish(backup, next_turn, dict(action="report", message="No extra work"))
assert len([row for row in api("audit") if row["event"] == "goal.replacement"]) == 2

# An unrelated live teammate must be allowed to finish before a role change.
other_bot = bot("live", "read")
retired = bot("retired", "inspect")
manual = goal("Finish before changing roles", worker_ids=[other_bot["id"], retired["id"]])
item = api(f"goals/{manual}/items", dict(capability="read", instruction="Read"), 201)
live = claim(other_bot)
patch(f"bots/{retired['id']}", revoke=True)
patch(f"goals/{manual}", status="paused")
api(f"goals/{manual}/replace-bot", dict(from_bot_id=retired["id"], to_bot_id=nid,
                                       unfinished_items=[item["id"]]), 409)
finish(other_bot, live, {"read": True})
print("PASS scoped identity replacement, paused grant, stale roster rejection, standby promotion and no inherited mail or files")
