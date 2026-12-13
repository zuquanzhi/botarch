"""Race sibling completions, review a report, then reuse measured capability performance."""
from http_fixture import api, bot, goal, patch, claim, finish, race

lead = bot("lead", "coordinate")
reader = bot("reader", "research")
writer = bot("writer", "writing")
gid = goal("Grow a project", coordinator_id=lead["id"], success_criteria="One testable first-run flow",
           auto_capabilities=["research", "writing"], auto_limit=3)
turn = claim(lead)
assert turn["context"]["success_criteria"] == "One testable first-run flow"
research = dict(action="delegate", capability="research", instruction="Inspect the guide",
                reason="find friction", risk="routine")
writing = dict(research, capability="writing", instruction="Collect examples")
group = dict(action="parallel", reason="Gather independent evidence", tasks=[research,writing],
             plan=["Inspect the guide and examples", "Synthesize feedback"])
for bad in (dict(group,tasks=[research]), dict(group,tasks=[writing]*7), dict(group,tasks=[group,writing]),
            dict(group,tasks=[dict(research,capability="coordinate"),writing])):
    finish(lead,turn,bad,400)
finish(lead,turn,group)
a, b = race(lambda: claim(reader), lambda: claim(writer))
assert [a["branch_index"],b["branch_index"]] == [1,2]
assert a["source_item_id"] == b["source_item_id"] == turn["id"]
claim(lead,204)
race(lambda: finish(reader,a,{"finding":"Missing first step"}), lambda: finish(writer,b,{"text":"Sample"}))
snap = api(f"goals/{gid}")
assert snap["total"] == 4 and snap["work_completed"] == 2 and snap["auto_used"] == 2
next_turn = claim(lead)
assert next_turn["context"]["plan"] == group["plan"]
assert [i["result"] for i in next_turn["context"]["history"][-2:]] == [{"finding":"Missing first step"},{"text":"Sample"}]
report = dict(action="report",message="Review complete")
finish(lead,next_turn,report)
path = f"items/{a['id']}/reviews"
review = dict(rating=5, comment="Expand the evidence",report_id=next_turn["id"])
api(path,review,403,key=writer["bot_token"])
api(path,dict(review,report_id=turn["id"]),409)
api(path,review,204)
api(path,review,409)
next_turn = claim(lead)
assert "Expand the evidence" in next_turn["instruction"]
finish(lead,next_turn,group)
claim(reader,204)
claim(writer,204)
gate, = api("inbox")["decisions"]
assert gate["proposal"] == group and gate["reason"] == "Automatic step limit reached"
api(f"decisions/{gate['id']}",dict(action="approve"),204)
a, b = claim(reader),claim(writer)
finish(reader,a,{"message":"No input"},outcome="blocked")
claim(lead,204)
finish(writer,b,{"draft":"example"})
end = claim(lead)
assert end["context"]["history"][-2]["state"] == "blocked"
finish(lead,end,report)
assert api(f"goals/{gid}")["status"] == "active"
assert any(s["bot_id"] == reader["id"] and s["avg_rating"] == 5 for s in api("skills"))
new = bot("apprentice", "research")
urgent = goal("Urgent",target_at="2020-01-01T00:00:00Z",adaptive=True)
ordinary = goal("Ordinary",priority=5,adaptive=True)
for target in (ordinary,urgent):
    api(f"goals/{target}/items",dict(capability="research",instruction="compare options"),201)
claim(new,204)
first = claim(reader)
assert first["goal_id"] == urgent
assert claim(new)["goal_id"] == ordinary
print("PASS atomic fan-out, single join, batch gate, review, revision, learned routing and deadline priority")
