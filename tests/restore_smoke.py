"""Seed a stopped synthetic workspace and verify a restored copy through HTTP only."""
import json
import sys
from pathlib import Path

from http_fixture import admin, api, bot, claim, finish, goal, patch, worker_call


def snapshot(gid, manual):
    paths = [f"goals/{gid}", f"goals/{manual}", f"goals/{gid}/knowledge",
             f"goals/{gid}/thread", f"goals/{gid}/agenda", "inbox", "channels", "audit"]
    return {path: api(path) for path in paths}


def seed():
    lead = bot("lead", "coordinate")
    author = bot("author", "draft")
    reader = bot("reviewer", "review")
    spare = bot("replacement", "draft")
    retired = bot("retired", "draft")
    patch(f"bots/{retired['id']}", revoke=True)
    gid = goal("Preserve an approval", coordinator_id=lead["id"], priority=10,
               worker_ids=[author["id"], reader["id"]], artifact_readers=[reader["id"]],
               auto_capabilities=["draft"], auto_limit=1)
    proposal = dict(action="delegate", capability="draft", reason="Local check", risk="routine",
                    instruction="Prepare the local draft")
    finish(lead, claim(lead), proposal)
    handoff = dict(artifacts=[dict(title="setup.md", content="Draft one")],
                   messages=[dict(kind="note", to=[reader["id"]], body="Verify the draft", client_id="draft")])
    finish(author, claim(author), {"ready": True}, handoff=handoff)
    note, = api(f"goals/{gid}/knowledge")
    api(f"knowledge/{note['id']}", dict(version=1, content="Draft two"), method="PATCH")
    finish(lead, claim(lead), dict(proposal, capability="review", instruction="Review the saved file"))
    api(f"goals/{gid}/events", dict(event_key="sample", message="One later request"), 201)
    api(f"goals/{gid}/schedule", dict(next_at="2099-01-01T00:00:00Z", every_seconds=0,
                                     remaining=1, instruction="Future review"), 204, method="PUT")
    channel = api("channels", dict(name="retired feed", goal_ids=[gid]), 201)
    api(f"channels/{channel['id']}", status=204, method="DELETE")
    manual = goal("Inspect a previously running item")
    api(f"goals/{manual}/items", dict(instruction="local draft", capability="draft"), 201)
    interrupted = claim(author)
    patch("policy", stopped=True)
    finish(author, interrupted, {"stale": True}, 409)
    assert api("policy")["stopped"] is True
    return dict(gid=gid, manual=manual, previous_admin=admin, lead=lead, author=author, spare=spare,
                retired=retired, reader=reader, interrupted=interrupted, channel=channel,
                expected=snapshot(gid, manual))


def verify(state):
    gid, manual = state["gid"], state["manual"]
    api("goals", status=401, key=state["previous_admin"])
    api("feed", status=401, key=state["channel"]["channel_token"])
    api("me", status=401, key=state["retired"]["bot_token"])
    assert api("policy")["stopped"] is True
    assert snapshot(gid, manual) == state["expected"]
    reader = state["reader"]
    claim(state["spare"], 204)
    claim(reader, 204)
    finish(state["author"], state["interrupted"], {"stale": True}, 409)
    decision, = api("inbox")["decisions"]
    assert decision["status"] == "pending"
    patch("policy", stopped=False)
    api(f"decisions/{decision['id']}", {"action": "approve"}, 204)
    api(f"decisions/{decision['id']}", {"action": "approve"}, 409)
    check = claim(reader)
    assert check["messages"][0]["body"] == "Verify the draft"
    note, = check["artifacts"]
    versions = api(f"knowledge/{note['id']}/versions")
    assert [v["version"] for v in versions] == [2, 1]
    data = worker_call(reader, check, "knowledge", 200, knowledge_id=note["id"], version=2)
    assert data["content"] == "Draft two"
    finish(reader, check, {"reviewed": note["version"]})
    finish(state["lead"], claim(state["lead"]), dict(action="report", message="Review complete"))
    taken = claim(state["spare"])
    assert taken["id"] == state["interrupted"]["id"]
    assert taken["lease_token"] != state["interrupted"]["lease_token"]
    finish(state["spare"], taken, {"recovered": True})
    finish(state["author"], state["interrupted"], {"stale": True}, 409)
    assert api(f"goals/{gid}")["work_completed"] == 2
    item, = api(f"goals/{manual}")["items"]
    assert item["result"] == {"recovered": True} and len(item["attempts"]) == 2
    print("PASS restored goal history, pending approval, file versions, receipts, schedules, revoked credentials and takeover")


if __name__ == "__main__":
    path = Path(sys.argv[3])
    if sys.argv[2] == "seed":
        with path.open("x", encoding="utf-8") as target:
            json.dump(seed(), target)
    elif sys.argv[2] == "verify":
        verify(json.loads(path.read_text(encoding="utf-8")))
    else:
        raise SystemExit("expected seed or verify")
