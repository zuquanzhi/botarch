"""Run the actual management CLI against the authenticated test database."""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from http_fixture import admin, api, bot, claim, finish


def command(*args, ok=True):
    result = subprocess.run([sys.executable, "-B", "botarch.py", "--json", "--url", sys.argv[1],
                             *map(str, args)], env={"PATH": os.defpath, "BOTARCH_ADMIN_TOKEN": admin,
                                                  "LANG": "C.UTF-8"},
                            capture_output=True, text=True, timeout=6)
    assert admin not in result.stdout + result.stderr
    assert (result.returncode == 0) == ok, (args[0], result.stderr)
    return json.loads(result.stdout) if ok else None


lead = bot("operator-lead", "coordinate")
with tempfile.TemporaryDirectory() as state:
    path = Path(state) / "operator.bot.json"
    registered = command("register", "worker", "docs", "--cost-units", 3, "--out", path)
    worker = json.loads(path.read_text())
    assert worker["id"] == registered["id"] and "bot_token" not in registered
wid = worker["id"]
policy = command("controls", "--daily-limit-units", 12, "--review", "docs")
assert not policy["stopped"] and policy["review_capabilities"] == ["docs"]
assert command("policy") == policy
command("controls", ok=False)
command("bot-settings", wid, "--cost-units", 4)
deadline = "2030-07-01T00:00:00Z"
gid = command("goal", "Long term test", "--workers", wid, "--criteria", "Two drafts",
              "--budget-units", 6, "--target-at", deadline, "--adaptive")["id"]
item = command("item", gid, "docs", "Create a draft")["id"]
assert command("inbox")["holds"][0]["reason"] == "approval"
command("authorize", item)
job = claim(worker)
finish(worker, job, {"draft": "first"})
command("review", item, 5, "Meets the brief")
assert any(s["avg_rating"] == 5 for s in command("skills"))
command("budget", gid, 9)
goal = command("show", gid)
assert (goal["spent_units"], goal["budget_units"], goal["worker_ids"]) == (4, 9, [wid])
assert goal["target_at"].startswith("2030-") and goal["adaptive"] and goal["success_criteria"] == "Two drafts"
assert goal["items"][0]["review"]["comment"] == "Meets the brief"
second = command("goal", "Review a second project", "--lead", "auto")["id"]
command("schedule", second, deadline, "Check progress", "--every", 3600, "--times", 2)
command("event", second, "batch/1", "Check new local data")
command("event", second, "batch/1", "Duplicate", ok=False)
agenda = command("agenda", second)
assert agenda["schedule"]["remaining"] == 2 and len(agenda["events"]) == 1
assert next(g for g in command("overview") if g["id"] == second)["pending_events"] == 1
command("unschedule", second)
assert command("agenda", second)["schedule"] is None
assert command("controls", "--stop")["stopped"]
claim(lead, 204)
assert command("controls", "--resume", "--clear-review")["review_capabilities"] == []
command("bot-settings", wid, "--revoke", "--cost-units", 1, ok=False)
command("bot-settings", wid, "--revoke")
api("me", key=worker["bot_token"], status=401)
assert any(log["event"] == "item.authorized" for log in command("audit"))
print("PASS real CLI registration, budgets, workspace review, ratings, scheduling, events and revocation")
