"""Persistent goal wakeups respect approvals, shutdown, coalescing and duplicate polls."""
from http_fixture import api, bot, goal, patch, claim, finish, race

lead = bot("leader", "coordinate")
reader = bot("reader", "study")
gid = goal("Review user feedback", coordinator_id=lead["id"], success_criteria="One useful install report")
path = f"goals/{gid}"
schedule = dict(next_at="2022-01-01T00:00:00Z", every_seconds=3600,remaining=3,
                instruction="Check new feedback")
api(path+"/schedule",schedule,403,key=lead["bot_token"],method="PUT")
api(path+"/schedule",dict(schedule,every_seconds=0),400,method="PUT")
api(path+"/schedule",schedule,204,method="PUT")
turn = claim(lead)
finish(lead,turn,dict(action="ask",message="Which repo?"))
claim(lead,204)
event = dict(event_key="feedback/1",message="New feedback arrived")
api(path+"/events",event,201)
api(path+"/events",event,409)
claim(lead,204)
review,=api("inbox")["decisions"]
api(f"decisions/{review['id']}",dict(action="answer",message="BotArch"),204)
report = dict(action="report",message="First summary",plan=["Triage setup","Verify a fresh install"])
finish(lead,claim(lead),report)
patch(path,status="paused")
claim(lead,204)
patch(path,status="active")
patch("policy",stopped=True)
claim(lead,204)
patch("policy",stopped=False)
results=race(*[lambda: claim(lead,None) for _ in range(5)])
assert sorted(x[0] for x in results)==[200,204,204,204,204]
event_job=next(job for status,job in results if status==200)
assert event_job["instruction"] == event["message"] and event_job["context"]["last_report"] == report["message"]
assert api(path+"/agenda")["events"][0]["turn_id"] == event_job["id"]
finish(lead,event_job,report)
next_job = claim(lead)
assert next_job["instruction"] == schedule["instruction"]
agenda = api(path+"/agenda")
assert agenda["schedule"]["remaining"]==2 and agenda["schedule"]["next_at"]!=schedule["next_at"]
finish(lead,next_job,report)
claim(lead,204)
summary,=api("overview")
assert summary["open_report_id"]==next_job["id"] and summary["next_review"] and summary["pending_events"]==0
assert summary["plan"]==report["plan"]
api(path+"/schedule",status=204,method="DELETE")
assert api(path+"/agenda")["schedule"] is None
api(path+"/schedule",dict(schedule,every_seconds=0,remaining=1),204,method="PUT")
follow = dict(report_id=next_job["id"],message="Manual check")
r1,r2 = race(lambda:api(path+"/messages",follow,None), lambda:claim(lead,None))
assert r1[0] in (204,409) and r2[0] in (200,204)
snapshot = api(path)
assert sum(item["source_item_id"]==next_job["id"] for item in snapshot["items"]) == 1
patch(path,status="closed")
assert not api(path+"/agenda")["schedule"]
api(path+"/events",dict(event_key="later",message="late"),409)
print("PASS queued user events, report race, bounded reviews, pause, shutdown and goal digest")
