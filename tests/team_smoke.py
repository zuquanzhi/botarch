"""Run the documented supervised team with four independent POSIX processes."""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from botarch import Client

url = sys.argv[1]
admin = os.environ["BOTARCH_ADMIN_TOKEN"]
client = Client(url, admin)
public_env = {"PATH": os.defpath, "LANG": "C.UTF-8", "BOTARCH_URL": url}
private_env = dict(public_env, BOTARCH_ADMIN_TOKEN=admin)
python = [sys.executable, "-B"]

with tempfile.TemporaryDirectory() as state:
    options = ["examples/team.toml", "--state", state]
    for _ in range(2):
        subprocess.run([*python, "team.py", "init", *options], env=private_env, check=True,
                       stdout=subprocess.DEVNULL, timeout=15)
    assert len(client.get("bots")) == 4
    assert len(list(Path(state).glob("*.bot.json"))) == 4
    team = subprocess.Popen([*python, "team.py", "run", *options], env=public_env,
                            stdout=subprocess.DEVNULL, start_new_session=True)
    try:
        session = subprocess.run([*python, "botarch.py", "goal", "Make setup easier for a new user",
                                  "--auto", "research", "coding", "--limit", "2", "--chat"],
                                 env=private_env, encoding="utf-8", input="approve\n\n",
                                 stdout=subprocess.PIPE, timeout=50, check=True)
        assert team.poll() is None and admin not in session.stdout
        assert "Type approve" in session.stdout and "No changes were published" in session.stdout
        goal, = client.get("goals")
        assert goal["work_completed"] == 3 and goal["unfinished"] == goal["pending"] == 0
        progress = client.get(f"goals/{goal['id']}")
        assert len({i["bot_id"] for i in progress["items"]}) == 4
        assert progress["decisions"][0]["status"] == "approved"
        follow = subprocess.run([*python, "botarch.py", "chat", str(goal["id"])],
                                env=private_env, encoding="utf-8",
                                input="Check another case\nA missing local file\nreject Keep it local\n\n",
                                stdout=subprocess.PIPE, timeout=40, check=True)
        assert "Which onboarding problem" in follow.stdout and "Stopped the proposed step" in follow.stdout
        saved = client.get(f"goals/{goal['id']}")
        assert saved["auto_used"] == 2 and saved["work_completed"] == 3 and saved["status"] == "active"
        assert [d["status"] for d in saved["decisions"]] == ["approved", "answered", "rejected"]
        assert saved["decisions"][-1]["reason"] == "Automatic step limit reached"
        assert "A missing local file" in saved["items"][-2]["result"]["instruction"]
        print("PASS idempotent init, worker supervision, user approval, follow-up, lifetime limit and refusal")
    finally:
        team.terminate()
        team.wait(timeout=10)
    assert team.returncode == 0
