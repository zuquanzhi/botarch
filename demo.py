"""Exercise the scheduler against a fresh local workspace. See docs/api.md."""
import argparse
import ipaddress
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from threading import Barrier
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, Request, build_opener

from runner import NoRedirect


class Client:
    def __init__(self, base, token=None):
        self.base = base + "/v1/"
        self.token = token

    def call(self, path, body=None, status=200, method="POST"):
        headers = {"Content-Type": "application/json"}
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        data = json.dumps(body).encode() if body is not None else None
        req = Request(self.base + path, data, headers, method=method)
        try:
            response = build_opener(ProxyHandler({}), NoRedirect()).open(req, timeout=5)
        except HTTPError as error:
            response = error
        with response:
            payload = response.read()
            allowed = (status,) if isinstance(status, int) else status
            if response.status not in allowed:
                raise AssertionError((path, response.status, status))
            return json.loads(payload) if payload else None


class Coordinator(Client):
    """Trusted demo client with two operator-written handoff rules."""

    def progress(self, goal):
        return self.call(f"goals/{goal}", method="GET")

    def item(self, goal, capability, instruction):
        body = dict(capability=capability, instruction=instruction)
        return self.call(f"goals/{goal}/items", body, 201)["id"]

    def advance(self, goal_id):
        goal = self.progress(goal_id)
        if goal["status"] != "active" or goal["total"] != 1 or goal["completed"] != 1:
            return None
        first, = goal["items"]
        if first["capability"] != "research":
            return None
        result = first["result"]
        # Only these synthetic findings authorize a follow-up. A worker cannot
        # supply a command, pick another worker or give itself new permissions.
        source = f"Research item {first['id']}: "
        if goal["kind"] == "work" and result == {"obstacle": "missing quickstart"}:
            return self.item(goal_id, "writing", source + result["obstacle"] + ". Draft a setup note.")
        if goal["kind"] == "life" and result == {"topic": "local databases"}:
            return self.item(goal_id, "research", source + result["topic"] + ". Find a reading slot.")
        return None


class Bot(Client):
    def __init__(self, base, admin, name, capabilities):
        bot = admin.call("bots", dict(name=name, capabilities=capabilities, status="ready"), 201)
        super().__init__(base, bot["bot_token"] if admin.token else None)
        self.id = bot["id"]

    def claim(self, status=200):
        return self.call(f"bots/{self.id}/claims", status=status)

    def finish(self, job, result, status=204):
        self.call(f"items/{job['id']}/completion",
                  dict(bot_id=self.id, lease_token=job["lease_token"], result=result), status)


def exercise(base, admin):
    a = Bot(base, admin, "A", ["research", "writing"])
    b = Bot(base, admin, "B", ["research"])
    if admin.token:
        assert a.token != b.token
        a.call(f"bots/{b.id}/claims", status=403)
        admin.call(f"bots/{a.id}/claims", status=403)

    # The older item has lower priority. A is the only caller at this point.
    low = admin.call("goals", dict(kind="life", title="Plan weekly reading", priority=1), 201)["id"]
    books = admin.item(low, "research", "Compare synthetic reading lists")
    high = admin.call("goals", dict(kind="work", title="Improve project adoption", priority=10), 201)["id"]
    feedback = admin.item(high, "research", "Find the main obstacle in synthetic feedback")
    first = a.claim()
    assert (first["goal_id"], first["id"]) == (high, feedback)
    a.claim(204)
    other = b.claim()
    assert (other["goal_id"], other["id"]) == (low, books)
    reading = {"topic": "local databases"}
    b.finish(other, reading)
    b.claim(204)
    print(f"A took priority 10 before 1. Busy A got 204. B completed goal {low} step 1.")

    # A stops renewing. Wait for the actual deadline, never a fixed production sleep.
    delay = datetime.fromisoformat(first["expires_at"]).timestamp() - time.time()
    assert 0 < delay <= 45
    time.sleep(delay + 0.05)
    a.finish(first, {"stale": True}, 409)
    replacement = b.claim()
    assert replacement["id"] == feedback and replacement["lease_token"] != first["lease_token"]
    a.finish(first, {"stale": True}, 409)
    finding = {"obstacle": "missing quickstart"}
    b.finish(replacement, finding)
    b.finish(replacement, finding, 409)
    progress = admin.progress(high)
    research, = progress["items"]
    assert (progress["status"], progress["completed"], research["result"]) == ("active", 1, finding)
    attempts = research["attempts"]
    assert [entry["bot_id"] for entry in attempts] == [a.id, b.id]
    assert attempts[0]["completed_at"] is None and attempts[1]["completed_at"]
    print(f"B took over goal {high} step 1. Old lease got 409. Attempts A -> B.")

    docs = admin.advance(high)
    b.claim(204)  # B is idle but cannot write.
    followup = admin.advance(low)

    # Race two requests from idle A while BOTH items are eligible for A.
    barrier = Barrier(2)

    def compete(_):
        barrier.wait(timeout=5)
        return a.claim((200, 204))

    with ThreadPoolExecutor(2) as pool:
        jobs = [job for job in pool.map(compete, range(2)) if job is not None]
    writing, = jobs
    assert (writing["id"], writing["capability"]) == (docs, "writing")
    assert f"Research item {feedback}: missing quickstart" in writing["instruction"]
    note = {"draft": "Add a quickstart for local users"}
    a.finish(writing, note)
    last = a.claim()
    assert (last["goal_id"], last["id"]) == (low, followup)
    assert f"Research item {books}: local databases" in last["instruction"]
    slot = {"slot": "Saturday"}
    a.finish(last, slot)
    print(f"Concurrent A got 200 + 204. A wrote for goal {high}, then served goal {low}.")

    work, life = admin.progress(high), admin.progress(low)
    for goal, expected in [(work, [(feedback, b.id, finding), (docs, a.id, note)]),
                           (life, [(books, b.id, reading), (followup, a.id, slot)])]:
        assert (goal["status"], goal["total"], goal["completed"]) == ("active", 2, 2)
        for item, (item_id, owner, result) in zip(goal["items"], expected, strict=True):
            assert item["state"] == "completed" and "token" not in item
            assert (item["id"], item["bot_id"], item["result"]) == (item_id, owner, result)
            assert item["attempts"][-1]["completed_at"]
            if item_id == feedback:
                assert item["attempts"] == attempts
            else:
                assert len(item["attempts"]) == 1
    print("PASS both goals active, four results, five attempts")
    return [work, life]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url", nargs="?", default="http://127.0.0.1:8080")
    parser.add_argument("--auth", action="store_true")
    snapshots = parser.add_mutually_exclusive_group()
    snapshots.add_argument("--record", type=Path)
    snapshots.add_argument("--verify", type=Path)
    args = parser.parse_args()
    url = urlsplit(args.url)
    if (url.scheme != "http" or url.username is not None or url.path or url.query or url.fragment
            or not ipaddress.ip_address(url.hostname).is_loopback):
        parser.error("expected a loopback HTTP origin")
    if not __debug__:
        parser.error("run without Python optimization so all checks execute")
    if args.auth and not os.environ.get("BOTARCH_ADMIN_TOKEN"):
        parser.error("--auth requires BOTARCH_ADMIN_TOKEN")
    admin = Coordinator(args.url, os.environ["BOTARCH_ADMIN_TOKEN"] if args.auth else None)
    if args.verify:
        expected = json.loads(args.verify.read_text(encoding="utf-8"))
        assert len(expected) == 2
        for goal in expected:
            actual = admin.progress(goal["id"])
            assert actual == goal
            print(f"Restart: goal {actual['id']} {actual['status']} completed={actual['completed']}")
            for item in actual["items"]:
                bots = [entry["bot_id"] for entry in item["attempts"]]
                print(f"  {item['capability']} attempts={bots} result={item['result']}")
        print("PASS complete API history and results match after restart")
    else:
        goals = exercise(args.url, admin)
        if args.record:
            with args.record.open("x", encoding="utf-8") as output:
                json.dump(goals, output)


if __name__ == "__main__":
    main()
