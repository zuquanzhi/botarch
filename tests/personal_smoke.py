"""Run six real local processes against four unrelated goals on an authenticated API."""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from http_fixture import admin, api, goal


def wait(gid, expected):
    deadline = time.monotonic() + 45
    while time.monotonic() < deadline:
        g = api(f"goals/{gid}")
        if expected(g):
            return g
        time.sleep(.2)
    raise AssertionError(f"goal #{gid} did not reach its checkpoint")


def report(gid):
    return wait(gid, lambda g: g["items"][-1]["kind"] == "coordination" and
                g["items"][-1]["state"] == "completed" and g["items"][-1]["result"]["action"] == "report")


def inspect_file(gid, title, contains):
    all_files = api(f"goals/{gid}/knowledge")
    note = all_files[0]
    assert note["title"] == title and contains in note["content"]
    assert note["visible_to"] == [] and note["shared_goals"] == []
    writer = api(f"goals/{gid}")["items"][-2]
    assert note["source_item_id"] == writer["id"] and writer["capability"] == "local.write"
    assert hashlib.sha256(note["content"].encode()).hexdigest() == writer["result"]["sha256"]
    return writer["bot_id"]


with tempfile.TemporaryDirectory() as folder:
    args = ["examples/personal.toml", "--state", folder]
    env = dict(PATH=os.defpath, LANG="C.UTF-8", BOTARCH_URL=sys.argv[1])
    owner = dict(env, BOTARCH_ADMIN_TOKEN=admin)
    python = [sys.executable, "-B"]
    subprocess.run([*python, "team.py", "init", *args], env=owner, capture_output=True, check=True, timeout=15)
    members = {b["name"]: b["id"] for b in api("bots")}
    assert len(members) == 6
    lead = members["desk-lead"]
    api("goals", dict(kind="work", title="Manual", initial_request="Discarded"), 400)
    api("goals", dict(kind="work", title="Too long", coordinator_id=lead, initial_request="界"*1400), 400)
    source = "启动失败\n安装没有说明\n文档不清楚"
    create = subprocess.run([*python, "botarch.py", "--json", "goal", "整理用户反馈", "--request", source,
                             "--lead", "auto", "--auto", "local.feedback", "local.write", "--limit", "4"],
                            env=owner, capture_output=True, text=True, check=True, timeout=10)
    feedback = json.loads(create.stdout)["id"]
    tasks = api("goals", dict(title="Plan weekend tasks", kind="life", priority=8, coordinator_id=lead,
        initial_request="P3 Fold laundry\nP1 Return a book\n[x] Done", auto_limit=2,
        auto_capabilities=["local.tasks", "local.write"]), 201)["id"]
    expenses = goal("家計を整理する", coordinator_id=lead, initial_request="Invalid row", auto_limit=3,
                    auto_capabilities=["local.expenses", "local.write"])
    snippet = goal("Check Python", coordinator_id=lead, auto_limit=2,
                   auto_capabilities=["local.python", "local.write"])
    team = subprocess.Popen([*python, "team.py", "run", *args], env=env, stdout=subprocess.DEVNULL,
                            stderr=subprocess.PIPE, start_new_session=True)
    try:
        f = report(feedback)
        assert f["items"][0]["instruction"] == source and f["status"] == "active"
        assert f["work_completed"] == 2 and f["items"][1]["bot_id"] == members["desk-research"]
        t = report(tasks)
        assert t["items"][1]["bot_id"] == members["desk-organizer"]
        assert report(feedback)["auto_used"] == t["auto_used"] == 2
        assert "laundry" not in str(f) and "启动失败" not in str(t)
        writer = inspect_file(feedback, "feedback.md", "2/3")
        assert writer == members["desk-writer"] == inspect_file(tasks, "tasks.md", "Return a book")
        for gid, text in ((expenses, "食費,24.50\n食費,5.60"), (snippet, "raise RuntimeError('never run')\ndef one(): pass")):
            g = wait(gid, lambda d: bool(d["decisions"]))
            question, = g["decisions"]
            assert question["kind"] == "question"
            api(f"decisions/{question['id']}", dict(action="answer", message=text), 204)
        money = report(expenses)
        assert money["blocked"] == 1 and money["work_completed"] == 2 and money["auto_used"] == 3
        assert inspect_file(expenses, "expenses.md", "30.10") == writer
        assert report(snippet)["work_completed"] == 2
        assert inspect_file(snippet, "python.md", "Functions · 1") == writer
        api(f"goals/{feedback}/messages", dict(report_id=f["items"][-1]["id"], message="文档\n说明\n文档"), 204)
        follow = report(feedback)
        assert follow["work_completed"] == 4 and follow["auto_used"] == 4
        assert "3/3" in follow["items"][-1]["result"]["message"] and "2/3" in follow["items"][-1]["result"]["message"]
        assert len(api(f"goals/{feedback}/knowledge")) == 2
        assert all(g["status"] == "active" for g in api("goals"))
        assert not any(api("inbox").values())
    finally:
        team.terminate()
        _, err = team.communicate(timeout=12)
    assert team.returncode == 0 and admin.encode() not in err
print("PASS four ongoing goals, six local workers, shared writer, correction, new round, exact totals and unexecuted Python")
