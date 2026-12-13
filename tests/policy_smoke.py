"""Enforce cost, authorization and shutdown independently of the coordinator."""
from http_fixture import api, bot, goal, patch, claim, finish, race, worker_call

lead = bot("lead", "coordinate")
a = bot("first", "research", cost=5)
b = bot("second", "research", cost=5)
api("policy", key=a["bot_token"], status=403)
api("audit", key=a["bot_token"], status=403)
patch("policy", 400, daily_limit_units=-1)
project = goal("Investigate interest", budget_units=10)
for task in ("one", "two"):
    api(f"goals/{project}/items", dict(instruction=task, capability="research"), 201)
claim(a, 204)
assert {i["reason"] for i in api("inbox")["holds"]} == {"daily_budget"}
patch("policy", daily_limit_units=5)
outcomes = race(lambda: claim(a, None), lambda: claim(b, None))
assert sorted(status for status, job in outcomes) == [200, 204]
win = next(i for i,(status, job) in enumerate(outcomes) if status == 200)
worker, other = (a,b) if win == 0 else (b,a)
job = outcomes[win][1]
assert api("policy")["today_units"] == 5
assert api(f"goals/{project}")["spent_units"] == 5
patch("policy", stopped=True)
worker_call(worker, job, "renewal", 409)
finish(worker, job, {"stale": True}, 409)
claim(other, 204)
patch("policy", stopped=False, daily_limit_units=50)
job = claim(other)
patch(f"bots/{other['id']}", revoke=True)
finish(other, job, {"stale": True}, 401)
patch(f"bots/{other['id']}", 409, status="ready")
claim(worker, 204)
assert all(item["reason"] == "goal_budget" for item in api("inbox")["holds"])
patch(f"goals/{project}", budget_units=15)
finish(worker, claim(worker), {"ok": True})
assert api(f"goals/{project}")["spent_units"] == 15
patch(f"goals/{project}", status="closed")

idle = bot("other writer", "writing")
writer = bot("chosen writer", "writing")
patch("policy", review_capabilities=["writing"])
gid = goal("Use only chosen workers", coordinator_id=lead["id"], worker_ids=[writer["id"]],
           auto_limit=3, auto_capabilities=["writing"])
plan = dict(action="delegate", capability="writing", risk="routine",
            reason="prepare local draft", instruction="draft only")
finish(lead, claim(lead), plan)
review, = api("inbox")["decisions"]
assert review["reason"] == "Approval required by workspace policy"
assert api(f"goals/{gid}")["auto_used"] == 0
claim(writer, 204)
api(f"decisions/{review['id']}", {"action":"approve"}, 204)
claim(idle, 204)
job = claim(writer)
finish(writer, job, {"draft":"local"})
finish(lead, claim(lead), {"action":"report","message":"drafted"})
manual = goal("Manual policy")
item = api(f"goals/{manual}/items", dict(instruction="draft", capability="writing"), 201)
claim(writer, 204)
path = f"items/{item['id']}/authorize"
api(path, {"action":"approve"}, 403, key=writer["bot_token"])
api(path, {"action":"approve"}, 204)
api(path, {"action":"approve"}, 409)
finish(writer,claim(writer),{"ok": True})
assert api(f"goals/{manual}")["items"][0]["max_attempts"] == 1
events = api("audit")
assert len(events)>=7 and "bot_token" not in str(events) and "lease_token" not in str(events)
print("PASS paid claim race, daily and goal limits, stop, revoke, mandatory review and identity scope")
