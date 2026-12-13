"""Delegations and owner policy changes must agree about lifetime usage."""
import json
import os
import subprocess
import sys

from http_fixture import api, admin, bot, claim, finish, goal, patch, race

lead = bot("lead", "coordinate")
reader = bot("reader", "research")
gid = goal("Long term goal", coordinator_id=lead["id"])
path = f"goals/{gid}"
settings = path + "/automation"
empty = dict(auto_limit=0, auto_capabilities=[])
allowed = dict(auto_limit=3, auto_capabilities=["research"])
body = dict(previous=empty, next=allowed, auto_used=0)
proposal = dict(action="delegate", risk="routine", capability="research", instruction="Inspect", reason="Local")

def put(change, status=204, key=admin):
    return api(settings, change, status=status, key=key, method="PUT")


finish(lead, claim(lead), proposal)
decision, = api("inbox")["decisions"]
put(body, 403, key=lead["bot_token"])
for invalid in (dict(auto_limit=101, auto_capabilities=[]), dict(auto_limit=1, auto_capabilities=["coordinate"]),
                dict(auto_limit=0, auto_capabilities=["research"]), dict(auto_limit=1)):
    put(dict(body, next=invalid), 400)
assert sorted(race(lambda: put(body, None)[0], lambda: put(body, None)[0])) == [204, 409]
claim(reader, 204)
assert api("inbox")["decisions"] == [decision]
api(f"decisions/{decision['id']}", dict(action="approve"), 204)
finish(reader, claim(reader), {"done": True})
assert api(path)["auto_used"] == 0
finish(lead, claim(lead), proposal)
assert api(path)["auto_used"] == 1
put(dict(previous=allowed, next=empty, auto_used=0), 409)
put(dict(previous=allowed, next=empty, auto_used=1), 409)
patch(path, status="paused")
cmd = [sys.executable, "-B", "botarch.py", "--url", sys.argv[1], "--json",
       "automation", str(gid), "--limit", "1", "--review-all"]
result = subprocess.run(cmd, env=dict(PATH=os.defpath, BOTARCH_ADMIN_TOKEN=admin, LANG="C.UTF-8"),
                        capture_output=True, text=True, timeout=8, check=True)
assert json.loads(result.stdout) == dict(id=gid, auto_used=1, auto_limit=1, auto_capabilities=[])
patch(path, status="active")
# The original authorized work remains valid and the next proposal is held.
finish(reader, claim(reader), {"second": True})
finish(lead, claim(lead), proposal)
assert api("inbox")["decisions"][0]["kind"] == "approval"
assert api(path)["auto_used"] == 1
assert len([entry for entry in api("audit") if entry["event"] == "goal.automation"]) == 2
patch(path, status="closed")
put(dict(previous=dict(auto_limit=1, auto_capabilities=[]), next=allowed, auto_used=1), 409)
manual = goal("Manual")
api(f"goals/{manual}/automation", body, 409, method="PUT")
print("PASS explicit future permissions, concurrent edits, no reset or retroactive approval and review-all mode")
