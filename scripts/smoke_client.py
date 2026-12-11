"""Operator-side synthetic smoke. Run through hermes-smoke.sh."""
import getpass
import json
import os
import subprocess
import sys
from pathlib import Path
from urllib.request import ProxyHandler, Request, build_opener

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from runner import NoRedirect, SMOKE_CODE, SMOKE_PROMPT


def exercise(port, executable, admin, dedicated_key):
    if not dedicated_key:
        raise ValueError("dedicated key required")
    url = "http://127.0.0.1:" + str(int(port))
    http = build_opener(ProxyHandler({}), NoRedirect())
    def request(path, data=None):
        req = Request(url + "/v1/" + path,
                      data=None if data is None else json.dumps(data).encode(),
                      headers={"Authorization": "Bearer " + admin, "Content-Type": "application/json"})
        with http.open(req, timeout=5) as response:
            return json.load(response)
    bot = request("bots", dict(name="smoke", capabilities=["smoke"], status="ready"))
    goal = request("goals", dict(kind="work", title="Synthetic smoke", priority=1))
    path = f"goals/{goal['id']}"
    item = request(path + "/items", dict(capability="smoke", instruction=SMOKE_PROMPT))
    subprocess.run([sys.executable, "-B", str(ROOT / "runner.py"), "--once", "--mode",
                    "deepseek-smoke", "--url", url, "--bot", str(bot["id"]),
                    "--executable", executable, "--timeout", "90"], check=True,
                   env={"PATH": os.defpath, "BOTARCH_BOT_TOKEN": bot["bot_token"],
                        "BOTARCH_SMOKE_DEEPSEEK_KEY": dedicated_key})
    progress = request(path)
    work, = progress["items"]
    attempt, = work["attempts"]
    if not (work["id"] == item["id"] and attempt["bot_id"] == bot["id"] and
            attempt["completed_at"] and work["state"] == "completed" and
            work["result"] == {"stdout": SMOKE_CODE} and progress["completed"] == 1 and
            progress["status"] == "active"):
        raise ValueError("unexpected persisted evidence")
    print(f"claim bot={bot['id']} item={work['id']} attempts=1")
    print("completion stdout=" + SMOKE_CODE)
    print("goal status=active completed=1")


if __name__ == "__main__":
    if not sys.stdin.isatty():
        sys.exit("Run interactively to enter a dedicated test key.")
    import warnings
    warnings.simplefilter("error", getpass.GetPassWarning)
    exercise(sys.argv[1], sys.argv[2], os.environ.pop("BOTARCH_ADMIN_TOKEN"),
             getpass.getpass("Dedicated DeepSeek smoke key (hidden): "))
