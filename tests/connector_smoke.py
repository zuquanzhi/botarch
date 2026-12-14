"""Two simulated personal assistants. The real local planner runs as its own process."""
import json
import os
import subprocess
import sys
import tempfile
import time
from http.client import HTTPConnection
from pathlib import Path
from urllib.parse import urlsplit

from http_fixture import admin, api, bot, claim, finish, goal, patch, race


origin, relay = sys.argv[1:]
python = [sys.executable, "-B"]
env = dict(PATH=os.defpath, LANG="C.UTF-8", BOTARCH_URL=origin, BOTARCH_CONNECTOR_URL=relay)


def request(key, action, body=None, status=200):
    conn = HTTPConnection(urlsplit(relay).netloc, timeout=5)
    try:
        headers = {"Authorization": "Bearer " + key, "Content-Type": "application/json"}
        conn.request("GET" if body is None else "POST", "/v1/connector/" + action,
                     None if body is None else json.dumps(body).encode(), headers)
        with conn.getresponse() as res:
            assert res.status == status, (action, res.status, status)
            raw = res.read()
            assert all(secret.encode() not in raw for secret in (admin, key, "lease_token", "bot_token",
                       "connector_token", "PRIVATE", "expires_at", "memory", "artifacts", "messages"))
            return json.loads(raw) if raw else None
    finally:
        conn.close()


def wait_for(path, condition):
    deadline = time.monotonic() + 25
    while time.monotonic() < deadline:
        value = api(path)
        if condition(value):
            return value
        time.sleep(.1)
    raise AssertionError("the expected planner turn did not arrive")


def mcp(profile, frames):
    data = [dict(id=1, method="initialize"), dict(method="notifications/initialized"),
            dict(id=2, method="tools/list")]
    for action, args in frames:
        data.append(dict(id=len(data), method="tools/call", params=dict(name="botarch_" + action, arguments=args)))
    raw = "".join(json.dumps(dict(jsonrpc="2.0", **frame)) + "\n" for frame in data)
    proc = subprocess.run([*python, "botarch_mcp.py", "--connector", profile], env=env, input=raw,
                          capture_output=True, text=True, check=True, timeout=10)
    assert all(token not in proc.stdout + proc.stderr for token in (admin, muse, dot, "lease_token", "PRIVATE"))
    replies = [json.loads(line) for line in proc.stdout.splitlines()]
    tools = replies[1]["result"]["tools"]
    assert [t["name"] for t in tools] == ["botarch_status", "botarch_claim", "botarch_complete", "botarch_block"]
    assert [t["annotations"]["readOnlyHint"] for t in tools] == [True, False, False, False]
    return replies[2:]


with tempfile.TemporaryDirectory() as tmp:
    state = Path(tmp)
    args = ["examples/muse-dot.toml", "--state", tmp]
    for _ in range(2):
        init = subprocess.run([*python, "team.py", "init", *args], env=dict(env, BOTARCH_ADMIN_TOKEN=admin),
                              capture_output=True, check=True, timeout=12)
    members = {b["name"]: b for b in api("bots")}
    assert len(members) == 3 and members["muse"]["connector"] and not members["planner"]["connector"]
    reader, writer = (members[name]["id"] for name in ("muse", "dot"))
    dot_file = state / "dot.connector.json"
    muse, dot = (json.loads(path.read_text())["connector_token"] for path in
                 (state / "muse.connector.json", dot_file))
    assert muse != dot and not (state / "muse.bot.json").exists()
    assert all(key.encode() not in init.stdout + init.stderr for key in (muse, dot, admin))
    check = subprocess.run([*python, "botarch_mcp.py", "--connector", dot_file, "--call", "status"],
                           capture_output=True, check=True, timeout=10, env=env)
    assert json.loads(check.stdout)["name"] == "dot" and dot.encode() not in check.stdout + check.stderr
    api("me", status=401, key=dot)
    request(json.loads((state / "planner.bot.json").read_text())["bot_token"], "status", status=401)
    private = goal("PRIVATE unrelated goal", priority=99)
    api(f"goals/{private}/items", dict(capability="research", instruction="PRIVATE"), 201)
    assert not request(muse, "status")["available"]
    assert not request(dot, "status")["available"]
    path = "goals/" + str(goal("Write a user guide", coordinator_id=members["planner"]["id"],
                              initial_request="Collect synthetic feedback and draft the guide.",
                              worker_ids=[reader, writer], auto_limit=1, auto_capabilities=["research"]))
    api(path + "/thread", dict(kind="note", client_id="private", body="PRIVATE", to=[reader]), 201)
    api(path + "/knowledge", dict(title="PRIVATE", source="fixture", kind="memory",
                                  content="PRIVATE", visible_to=[reader]), 201)
    team = subprocess.Popen([*python, "team.py", "run", *args], env=env, start_new_session=True,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        waiting = wait_for(path, lambda g: len(g["items"]) == 2)
        assert waiting["items"][1]["attempts"] == [] and request(muse, "status")["available"]
        assert not request(dot, "status")["available"]
        jobs = race(*(lambda: request(muse, "claim", {"request_id":"one"}) for _ in range(3)))
        assert jobs[0] == jobs[1] == jobs[2]
        job = jobs[0]
        assert job["state"] == "assigned" and job["capability"] == "research" and job["can_block"]
        assert request(muse, "status")["busy"] and not request(muse, "status")["available"]
        assert len(api(path)["items"][1]["attempts"]) == 1
        answer = dict(receipt=job["receipt"], text="Readers need a working setup example.")
        request(dot, "complete", answer, 409)
        request(muse, "complete", dict(answer, action="approve"), 400)
        race(*(lambda: request(muse, "complete", answer) for _ in range(2)))
        g = wait_for(path, lambda g: bool(g["decisions"]))
        assert g["work_completed"] == 1 and len(g["items"]) == 3
        decision, = g["decisions"]
        assert decision["status"] == "pending"
        assert request(dot, "claim", dict(request_id="before")) == {"state":"empty"}
        api("decisions/" + str(decision["id"]), {"action":"approve"}, 204)
        check, assignment, forbidden = mcp(dot_file, [("status", {}), ("claim", {"request_id":"two"}), ("goals", {})])
        assert check["result"]["structuredContent"]["available"] and "error" in forbidden
        draft = assignment["result"]["structuredContent"]
        assert "Readers need a working setup example." in draft["instruction"]
        assert draft["capability"] == "writing"
        rejected, accepted = mcp(dot_file, [("complete", answer),
            ("complete", dict(receipt=draft["receipt"], text="Draft for a local setup test."))])
        assert rejected["result"]["isError"] and "409" in rejected["result"]["content"][0]["text"]
        assert accepted["result"]["structuredContent"]["state"] == "completed"
        report = wait_for(path, lambda g: (g["items"][-1]["result"] or {}).get("action") == "report")
        assert report["status"] == "active" and report["work_completed"] == 2
        assert [item["bot_id"] for item in report["items"] if item["kind"] == "work"] == [reader, writer]
        assert "Draft for a local setup test." in report["items"][-1]["result"]["message"]
        assert not api(f"goals/{private}")["items"][0]["attempts"]
        assert api(path + "/thread")[0]["recipients"][0]["acknowledged_at"] is None
        assert job["receipt"] not in str(report) and draft["receipt"] not in str(report)
    finally:
        team.terminate()
        out, err = team.communicate(timeout=10)
    assert team.returncode == 0 and all(k.encode() not in out + err for k in (admin, muse, dot))
    lead = bot("test-coordinator", "coordinate")
    gid = goal("Another round", coordinator_id=lead["id"], worker_ids=[reader],
               auto_limit=1, auto_capabilities=["research"])
    finish(lead, claim(lead), dict(action="delegate", risk="routine", capability="research",
                                  reason="Collect evidence", instruction="Check a sample."))
    blocked = request(muse, "claim", {"request_id":"three"})
    result = request(muse, "block", dict(receipt=blocked["receipt"], text="Missing sample"))
    assert result["state"] == "blocked" and api(f"goals/{gid}")["blocked"] == 1
    assert claim(lead)["context"]["history"][-1]["result"]["message"] == "Missing sample"
    # Stopping a connector fences its outstanding job, even if it returns
    # with the same identity and takes the same work again.
    another = goal("Explicit assignment", worker_ids=[reader])
    api(f"goals/{another}/items", dict(capability="research", instruction="Check setup"), 201)
    first = request(muse, "claim", dict(request_id="before-stop"))
    patch("policy", stopped=True)
    request(muse, "complete", dict(receipt=first["receipt"], text="stale"), 409)
    assert not request(muse, "status")["available"]
    patch("policy", stopped=False)
    second = request(muse, "claim", dict(request_id="after-stop"))
    assert first["operation_id"] == second["operation_id"] and first["receipt"] != second["receipt"]
    request(muse, "complete", dict(receipt=first["receipt"], text="stale"), 409)
    patch(f"bots/{reader}", revoke=True)
    request(muse, "status", status=401)
    request(muse, "complete", dict(receipt=second["receipt"], text="revoked"), 401)
print("PASS simulated Muse REST to Dot MCP, explicit scope, private context, approval, replay, blocker and revocation")
