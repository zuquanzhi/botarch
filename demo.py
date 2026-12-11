"""Exercise the v1 API against a fresh development database."""
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.error import HTTPError
from urllib.request import Request, urlopen

base = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8080"
def call(path, body=None, status=200, method="POST"):
    data = json.dumps(body).encode() if body is not None else None
    req = Request(base + "/v1/" + path, data, {"Content-Type": "application/json"}, method=method)
    try:
        response = urlopen(req, timeout=5)
    except HTTPError as error:
        response = error
    with response:
        payload = response.read()
        assert response.status == status, (path, response.status, payload)
        return json.loads(payload) if payload else None

def bot(name, capability):
    return call("bots", dict(name=name, capabilities=[capability], status="ready"), 201)["id"]

def goal(kind, priority):
    gid = call("goals", dict(title="Synthetic " + kind, kind=kind, priority=priority), 201)["id"]
    wid = call(f"goals/{gid}/items", dict(capability="summarize", instruction="Summarize fixture"), 201)["id"]
    return gid, wid

def claim(bid, status=200):
    return call(f"bots/{bid}/claims", status=status)

def finish(claimed, bid, status):
    return call(f"items/{claimed['id']}/completion",
                dict(bot_id=bid, lease_token=claimed["lease_token"], result={"summary": "fixture"}), status)

low, low_item = goal("life", 1)
high, high_item = goal("work", 10)
a, b, mismatch = bot("A", "summarize"), bot("B", "summarize"), bot("C", "draw")
claim(mismatch, 204)
first = claim(a)
assert first["id"] == high_item
second = claim(b)
assert second["id"] == low_item
finish(second, b, 204)
claim(b, 204)
# Wait until the server's lease expires, with a bounded deadline.
deadline = time.monotonic() + 45
while True:
    progress = call(f"goals/{high}", method="GET")
    from datetime import datetime, timezone
    expiry = datetime.fromisoformat(first["expires_at"])
    if datetime.now(timezone.utc) >= expiry:
        break
    assert time.monotonic() < deadline
    time.sleep(0.05)
finish(first, a, 409)
replacement = claim(b)
assert replacement["id"] == high_item and replacement["lease_token"] != first["lease_token"]
finish(first, a, 409)
finish(replacement, b, 204)
finish(replacement, b, 409)
progress = call(f"goals/{high}", method="GET")
item, = progress["items"]
assert (progress["status"], progress["total"], progress["completed"]) == ("active", 1, 1)
assert item["result"] == {"summary": "fixture"}
assert [entry["bot_id"] for entry in item["attempts"]] == [a, b]
assert item["attempts"][0]["completed_at"] is None
assert item["attempts"][1]["completed_at"] is not None
assert "token" not in item
_, race_item = goal("work", 5)
def compete(bid):
    try:
        req = Request(f"{base}/v1/bots/{bid}/claims", method="POST")
        with urlopen(req, timeout=5) as response:
            return response.status, json.loads(response.read())["id"] if response.status == 200 else None
    except HTTPError as error:
        raise AssertionError(error.code) from error
with ThreadPoolExecutor(2) as pool:
    outcomes = list(pool.map(compete, (a, b)))
assert sorted(outcomes) == [(200, race_item), (204, None)]
print("PASS: priority, capability, expiry, fencing, result, history, active goal, exclusive claim")
