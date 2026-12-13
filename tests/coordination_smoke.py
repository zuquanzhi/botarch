"""Exercise the coordinator contract over an isolated auth-mode HTTP server."""
import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from threading import Barrier
from urllib.parse import urlsplit

url = urlsplit(sys.argv[1])
admin = os.environ["BOTARCH_ADMIN_TOKEN"]


def call(path, key=admin, body=None, status=200, method="POST"):
    conn = HTTPConnection(url.netloc, timeout=8)
    try:
        headers = {"Authorization": "Bearer " + key, "Content-Type": "application/json"}
        conn.request(method, "/v1/" + path, None if body is None else json.dumps(body).encode(), headers)
        with conn.getresponse() as response:
            data = response.read()
            if status is None:
                return response.status
            assert response.status == status, (method, path, response.status, status)
            return json.loads(data) if data else None
    finally:
        conn.close()


def get(path):
    return call(path, method="GET")


def race(path, key, body):
    ready = Barrier(5)

    def send(_):
        ready.wait(timeout=5)
        return call(path, key, body, status=None)

    with ThreadPoolExecutor(5) as pool:
        assert sorted(pool.map(send, range(5))) == [204, 409, 409, 409, 409]


def bot(name, *caps):
    return call("bots", body=dict(name=name, capabilities=caps, status="ready"), status=201)


def claim(worker, status=200):
    return call(f"bots/{worker['id']}/claims", worker["bot_token"], status=status)


def lease(worker, job, **extra):
    return dict(bot_id=worker["id"], lease_token=job["lease_token"], **extra)


def finish(worker, job, result, status=204):
    call(f"items/{job['id']}/completion", worker["bot_token"], lease(worker, job, result=result), status)


lead = bot("lead", "coordinate")
other = bot("other", "coordinate")
writer = bot("writer", "writing")
key = lead["bot_token"]
call("me", admin, method="GET", status=403)
assert call("me", key, method="GET") == dict(id=lead["id"], name="lead", capabilities=["coordinate"], status="ready")
for route in ("bots", "goals", "inbox"):
    call(route, key, method="GET", status=403)
assert get("inbox") == {"decisions": [], "stalled": [], "unmatched": [], "waiting": [], "holds": []}
assert all("credential_hash" not in row and "bot_token" not in row for row in get("bots"))

spec = dict(kind="work", title="Help new readers", constraints="Use synthetic data only",
            coordinator_id=lead["id"], auto_capabilities=["writing"], auto_limit=1)
for invalid, status in [(dict(coordinator_id=writer["id"]), 409), (dict(auto_limit=-1), 400),
                        (dict(auto_capabilities=["coordinate"]), 400), (dict(coordinator_id=None), 400)]:
    call("goals", body=dict(spec, **invalid), status=status)
goal = call("goals", body=spec, status=201)["id"]
gp = f"goals/{goal}"
call(gp + "/items", body=dict(capability="writing", instruction="Bypass approval"), status=409)
call("goals", body=dict(title="Other private goal", kind="life"), status=201)
claim(other, 204)
claim(writer, 204)
first = claim(lead)
assert first["kind"] == "coordination" and first["context"]["constraints"] == spec["constraints"]
assert first["context"]["history"] == [] and first["context"]["auto_remaining"] == 1
assert first["context"]["capabilities"] == ["writing"] and "Other private goal" not in json.dumps(first)
assert get("bots")[0]["busy"]
proposal = dict(action="delegate", reason="Readers need a quickstart", capability="writing",
                instruction="Draft a quickstart", risk="routine")
for invalid in [{}, dict(proposal, risk=""), dict(proposal, capability="coordinate"),
                dict(proposal, bot_id=writer["id"]), dict(action="report", message=" ") ]:
    finish(lead, first, invalid, 400)
assert get(gp)["completed"] == 0
race(f"items/{first['id']}/completion", key, lease(lead, first, result=proposal))
assert get(gp)["total"] == 2 and get(gp)["auto_used"] == 1
work = claim(writer)
assert work["source_item_id"] == first["id"] and work["reason"] == proposal["reason"]
assert "context" not in work and work["instruction"] == proposal["instruction"]
update_path = f"items/{work['id']}/updates"
note = lease(writer, work, message="Draft ready for review")
call(update_path, key, note, 403)
call(update_path, writer["bot_token"], note, 201)
# The specialist's output has no authority, even when it looks like a proposal.
finish(writer, work, proposal)
call(update_path, writer["bot_token"], note, 409)
turn = claim(lead)
assert turn["context"]["history"][-1]["result"] == proposal and turn["context"]["auto_remaining"] == 0
assert turn["source_item_id"] == work["id"]
assert get(gp)["items"][1]["attempts"][0]["updates"][0]["message"] == note["message"]
finish(lead, turn, proposal)
claim(writer, 204)
decision, = get("inbox")["decisions"]
assert "limit" in decision["reason"] and decision["proposal"] == proposal
path = f"decisions/{decision['id']}"
call(path, key, dict(action="approve"), 403)
call(path, body=dict(action="answer", message="Fake approval"), status=409)
call(path, body=dict(action="approve", instruction="Changed"), status=400)
call(gp, body=dict(status="paused", priority=50), method="PATCH", status=204)
call(path, body=dict(action="approve"), status=409)
call(gp, body=dict(status="active"), method="PATCH", status=204)
race(path, admin, dict(action="approve"))
approved = claim(writer)
assert approved["instruction"] == proposal["instruction"]
call(gp, body=dict(status="paused"), method="PATCH", status=204)
finish(writer, approved, {"text": "Reviewed"})
claim(lead, 204)
call(gp, body=dict(status="active"), method="PATCH", status=204)
turn = claim(lead)
finish(lead, turn, dict(proposal, risk="budget"))
decision, = get("inbox")["decisions"]
assert "budget" in decision["reason"]
call(f"decisions/{decision['id']}", body=dict(action="reject", message="Use local files only"), status=204)
claim(writer, 204)
turn = claim(lead)
assert turn["context"]["history"][-1]["reply"] == "Use local files only"
finish(lead, turn, dict(action="ask", message="Which audience?"))
question, = get("inbox")["decisions"]
path = f"decisions/{question['id']}"
call(path, body=dict(action="approve"), status=409)
call(path, body=dict(action="answer", message="New readers"), status=204)
turn = claim(lead)
assert turn["instruction"] == "New readers"
finish(lead, turn, dict(action="report", message="Quickstart drafted"))
claim(lead, 204)
progress = get(gp)
assert progress["work_completed"] == 2 and progress["status"] == "active"
assert [d["status"] for d in progress["decisions"]] == ["approved", "rejected", "answered"]
assert get("goals")[0]["latest_item_id"] == turn["id"]
race(gp + "/messages", admin, dict(message="Add a glossary", report_id=turn["id"]))
turn = claim(lead)
assert turn["instruction"] == "Add a glossary"
for _ in range(2):
    finish(lead, turn, dict(action="report", message="Glossary reviewed"))
    call(gp + "/messages", body=dict(message="Check one more term", report_id=turn["id"]), status=204)
    turn = claim(lead)
assert len(turn["context"]["history"]) == 8 and turn["context"]["history"][0]["id"] == work["id"]
call(gp, body=dict(status="closed"), method="PATCH", status=204)
call(gp, body=dict(status="active"), method="PATCH", status=409)
call(f"items/{turn['id']}/renewal", key, lease(lead, turn), 409)
finish(lead, turn, dict(action="report", message="late"), 409)
assert get(gp)["items"][-1]["state"] == "cancelled"
assert get(gp)["work_completed"] == 2
manual = call("goals", body=dict(kind="life", title="Read books"), status=201)["id"]
call(f"goals/{manual}/items", body=dict(capability="reading", instruction="Read a book"), status=201)
missing, = get("inbox")["unmatched"]
assert missing["capability"] == "reading" and missing["goal_id"] == manual
bot("reader", "reading")
assert not get("inbox")["unmatched"]
print("PASS scoped context, atomic handoffs, inbox, approval race, questions, follow-up, goal controls")

# Only an explicit outcome from the current specialist may stop a step.
# Free-form result data keeps its original success semantics.
blocker = {"message": "The sample is missing the target operating system."}
call(f"goals/{manual}/items", body=dict(capability="writing", instruction="Manual draft"), status=201)
ordinary = claim(writer)
call(f"items/{ordinary['id']}/completion", writer["bot_token"],
     lease(writer, ordinary, outcome="blocked", result=blocker), 409)
finish(writer, ordinary, blocker)
assert get(f"goals/{manual}")["work_completed"] == 1

handoff = call("goals", body=dict(spec, title="Explain setup on one platform"), status=201)["id"]
turn = claim(lead)
call(f"items/{turn['id']}/completion", key, lease(lead, turn, outcome="blocked", result=blocker), 409)
finish(lead, turn, proposal)
task = claim(writer)
path = f"items/{task['id']}/completion"
body = lease(writer, task, outcome="blocked", result=blocker)
call(path, key, body, 403)
for invalid in [dict(body, outcome="skip"), dict(body, result={"message": " "}),
                dict(body, result=dict(blocker, action="approve"))]:
    call(path, writer["bot_token"], invalid, 400)
race(path, writer["bot_token"], body)
finish(writer, task, {"text": "Too late"}, 409)
snapshot = get(f"goals/{handoff}")
assert (snapshot["work_completed"], snapshot["blocked"], snapshot["completed"], snapshot["total"]) == (0, 1, 1, 3)
assert snapshot["items"][1]["state"] == "blocked" and snapshot["items"][1]["result"] == blocker
assert snapshot["items"][1]["attempts"][0]["completed_at"]
assert snapshot["auto_used"] == 1 and not get("inbox")["decisions"]
claim(writer, 204)
turn = claim(lead)
assert turn["source_item_id"] == task["id"]
recent = turn["context"]["history"][-1]
assert recent["state"] == "blocked" and recent["result"] == blocker
finish(lead, turn, dict(action="ask", message="Which platform should the draft cover?"))
question, = get("inbox")["decisions"]
call(f"decisions/{question['id']}", body=dict(action="answer", message="Linux"), status=204)
finish(lead, claim(lead), dict(proposal, instruction="Write a Linux guide."))
review, = get("inbox")["decisions"]
assert review["reason"] == "Automatic step limit reached"
claim(writer, 204)
call(f"decisions/{review['id']}", body=dict(action="approve"), status=204)
next_work = claim(writer)
assert next_work["id"] != task["id"]
finish(writer, next_work, {"text": "Linux draft ready."})
finish(lead, claim(lead), dict(action="report", message="Reviewed the Linux draft."))
saved = get(f"goals/{handoff}")
assert saved["work_completed"] == 1 and saved["blocked"] == 1 and saved["status"] == "active"
print("PASS explicit blocker, no false success, single handoff, owner clarification and fresh approval")
