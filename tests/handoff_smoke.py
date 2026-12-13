"""A rejected batch or stale lease must not leave an artifact, message or successor."""
from http_fixture import api, bot, claim, finish, goal, patch, worker_call

lead = bot("lead", "coordinate")
writer = bot("writer", "write")
backup = bot("backup", "write")
reader = bot("reader", "read")
outside = bot("outsider", "read")
wid, bid, rid, oid = [b["id"] for b in (writer, backup, reader, outside)]
spec = dict(kind="work", title="Verified handoff", coordinator_id=lead["id"], worker_ids=[wid, bid, rid],
            auto_capabilities=["write", "read"], auto_limit=2)
for readers in [[oid], [rid, rid]]:
    api("goals", dict(spec, artifact_readers=readers), 400)
gid = api("goals", dict(spec, artifact_readers=[rid]), 201)["id"]
path = f"goals/{gid}"
proposal = dict(action="delegate", risk="routine", capability="write", reason="Local test", instruction="Draft")
draft = dict(title="Guide.md", content="A local guide")
message = dict(to=[rid], kind="note", client_id="writer-1", body="Check this guide.")
handoff = dict(artifacts=[draft], messages=[message])
first = claim(lead)
finish(lead, first, proposal, 400, handoff=handoff)
finish(lead, first, proposal)
original = claim(writer)
patch(f"bots/{wid}", status="offline")
current = claim(backup)
patch(f"bots/{wid}", status="ready")
finish(writer, original, {"ok": True}, 409, handoff=handoff)
for malformed, code in [
    ({}, 400),
    (dict(artifacts=[dict(draft, visible_to=[oid])]), 400),
    (dict(artifacts=[draft] * 4), 400),
    (dict(artifacts=[draft], messages=[message, dict(message, client_id="bad", to=[oid])]), 409),
    (dict(artifacts=[draft], messages=[message, message]), 409),
]:
    finish(backup, current, {"ok": True}, code, handoff=malformed)
    assert not api(path + "/knowledge") and not api(path + "/thread")
    snapshot = api(path)
    assert snapshot["total"] == 2 and snapshot["items"][-1]["state"] == "leased"
finish(backup, current, {"ok": True}, handoff=handoff)
finish(backup, current, {"ok": True}, 409, handoff=handoff)
note, = api(path + "/knowledge")
assert note["source_item_id"] == current["id"] and note["source_bot_id"] == bid and note["visible_to"] == [rid]
patch(path, 409, artifact_readers=[oid])
patch(path, 409, artifact_readers=[rid, rid])
patch(path, artifact_readers=[])
assert api(path)["artifact_readers"] == [] and api(path + "/knowledge")[0]["visible_to"] == [rid]
assert len(api(path + "/thread")) == 1 and api(path)["total"] == 3
review = claim(lead)
assert "artifacts" not in review and "messages" not in review
finish(lead, review, dict(proposal, capability="read", instruction="Check guide"))
claim(outside, 204)
assigned = claim(reader)
attachment, = assigned["artifacts"]
assert "content" not in attachment and assigned["messages"][0]["body"] == message["body"]
doc = worker_call(reader, assigned, "knowledge", 200, knowledge_id=attachment["id"], version=1)
assert doc["content"] == draft["content"]
finish(reader, assigned, {"accepted": True})
assert api(path + "/thread")[0]["recipients"][0]["acknowledged_at"]
assert api(path)["work_completed"] == 2
finish(lead, claim(lead), dict(action="report", message="Reviewed"))

private = goal("Private by default", worker_ids=[wid, rid])
api(f"goals/{private}/items", dict(capability="write", instruction="Local"), 201)
finish(writer, claim(writer), {"ok": True}, handoff=dict(artifacts=[draft]))
assert api(f"goals/{private}/knowledge")[0]["visible_to"] == []
print("PASS atomic artifacts, rollback on invalid recipient, stale writer denied and exact-version handoff")
