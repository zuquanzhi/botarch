"""One goal, four JSON executors and an approval that survives API restart."""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import botarch
from runner import identity

url, phase, snapshot = sys.argv[1:]
client = botarch.Client(url, os.environ["BOTARCH_ADMIN_TOKEN"])
parser = botarch.parser()


def admin(*args):
    return botarch.run(client, parser.parse_args(["--url", url, *map(str, args)]))


def credentials(name):
    return Path(snapshot + "." + name + ".bot.json")


def execute(name):
    path = credentials(name)
    cmd = [sys.executable, "-B", "runner.py", "--once", "--mode", "json", "--executable", str(exe)]
    env = {"PATH": os.defpath}
    if phase == "--record":
        cmd += ["--identity", str(path)]
    else:
        # The second ephemeral HTTP server listens on a new test port.
        bot_id, _, token = identity(path)
        cmd += ["--bot", str(bot_id), "--url", url]
        env["BOTARCH_BOT_TOKEN"] = token
    subprocess.run(cmd, env=env, check=True, timeout=20)


def start():
    for name in ["coordinate", "research", "coding", "writing"]:
        admin("register", name, name, "--out", credentials(name))
    lead, _, _ = identity(credentials("coordinate"))
    goal = admin("goal", "Make setup easier for a new user", "--lead", lead,
                 "--auto", "research", "coding", "--limit", 2, "--constraints", "No publishing.")["id"]
    for name in ["coordinate", "research", "coordinate", "coding", "coordinate"]:
        execute(name)
    decision, = admin("inbox")["decisions"]
    assert decision["proposal"]["capability"] == "writing"
    execute("writing")
    progress = admin("show", goal)
    assert progress["work_completed"] == 2 and progress["total"] == 5
    assert progress["items"][1]["result"]["finding"] in progress["items"][3]["instruction"]
    assert progress["items"][3]["result"]["change"] in decision["proposal"]["instruction"]
    with open(snapshot, "x", encoding="utf-8") as out:
        json.dump(progress, out)
    print("Research -> coding complete. Writing needs approval. Restarting with the decision pending.")


def resume():
    with open(snapshot, encoding="utf-8") as f:
        previous = json.load(f)
    goal = previous["id"]
    assert admin("show", goal) == previous
    decision, = admin("inbox")["decisions"]
    assert decision["id"] == previous["decisions"][0]["id"]
    admin("approve", decision["id"])
    execute("writing")
    execute("coordinate")
    progress = admin("show", goal)
    assert progress["decisions"][0]["status"] == "approved"
    assert not any(admin("inbox").values())
    assert (progress["status"], progress["work_completed"], progress["completed"]) == ("active", 3, 7)
    items = progress["items"]
    assert [i["source_item_id"] for i in items] == [None] + [i["id"] for i in items[:-1]]
    assert items[-1]["result"]["action"] == "report"
    assert items[-2]["result"]["draft"] in items[-1]["result"]["message"]
    print(f"Report: {items[-1]['result']['message']}")
    print("PASS one user goal, four identities, three specialist results, one approval, goal active")


if not __debug__:
    sys.exit("Python assertions must be enabled")
with tempfile.TemporaryDirectory() as td:
    exe = Path(td) / "example"
    source = Path("examples/team_bot.py").read_text(encoding="utf-8")
    exe.write_text("#!" + sys.executable + "\n" + source.partition("\n")[2], encoding="utf-8")
    exe.chmod(0o700)
    if phase == "--record":
        start()
    elif phase == "--verify":
        resume()
    else:
        sys.exit("invalid test phase")
