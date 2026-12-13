"""An offline coordinator and specialist wired through the real CLI and HTTP bridges."""
import json
import os
import queue
import secrets
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

base = sys.argv[1]
admin = os.environ["BOTARCH_ADMIN_TOKEN"]
provider_key = secrets.token_urlsafe(24)
requests = queue.Queue()
replies = queue.Queue()


class Endpoint(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        data = self.rfile.read(int(self.headers["Content-Length"]))
        requests.put((self.path, self.headers, data))
        code, body = replies.get(timeout=5)
        raw = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


def run(args, env, text="", expected=0):
    process = subprocess.run([sys.executable, "-B", *map(str, args)], input=text, encoding="utf-8",
                             capture_output=True, timeout=20, env=dict(env, PATH=os.defpath, LANG="C.UTF-8"))
    assert admin not in process.stdout + process.stderr
    assert provider_key not in process.stdout + process.stderr
    assert process.returncode == expected, (args[0], process.returncode, process.stderr)
    return process.stdout


def cli(*args):
    return json.loads(run(["botarch.py", "--url", base, "--json", *args], {"BOTARCH_ADMIN_TOKEN": admin}))


def invoke(name, mode, path, response):
    args = ["runner.py", "--identity", root / (name + ".bot.json"), "--mode", mode,
            "--endpoint", endpoint + path, "--once"]
    if mode == "chat":
        args += ["--model", "offline-coordinator"]
        response = {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(response)}}]}
    replies.put((200, response))
    run(args, {"BOTARCH_ADAPTER_TOKEN": provider_key})
    actual_path, headers, raw = requests.get(timeout=3)
    assert actual_path == path and headers["Authorization"] == "Bearer " + provider_key
    for secret in (admin, *bot_tokens, "lease_token", "bot_token", "expires_at"):
        assert secret.encode() not in raw and secret not in str(headers)
    body = json.loads(raw)
    if mode == "chat":
        assert body["model"] == "offline-coordinator" and body["stream"] is False
        assert [m["role"] for m in body["messages"]] == ["system", "user"]
        return json.loads(body["messages"][1]["content"])
    assert headers["Idempotency-Key"] == f"botarch-{body['goal_id']}-{body['id']}"
    return body


def scenario():
    lead = cli("register", "lead", "coordinate", "--out", root / "lead.bot.json")
    cli("register", "researcher", "research", "--out", root / "researcher.bot.json")
    bot_tokens.extend(json.loads(p.read_text())["bot_token"] for p in root.glob("*.bot.json"))
    assert len(set(bot_tokens)) == 2
    g = cli("goal", "Improve onboarding", "--lead", lead["id"], "--auto", "research",
            "--limit", 1, "--constraints", "No publishing")["id"]
    request = invoke("lead", "chat", "/chat", dict(action="ask", message="Which audience?"))
    assert request["context"]["title"] == "Improve onboarding"
    assert request["context"]["constraints"] == "No publishing"
    # A user can safely detach without accidentally answering or approving.
    chat = ["botarch.py", "--url", base, "chat", g]
    text = run(chat, {"BOTARCH_ADMIN_TOKEN": admin}, "\n")
    assert "Which audience?" in text
    question, = cli("inbox")["decisions"]
    cli("answer", question["id"], "New users")
    proposal = dict(action="delegate", instruction="Summarize the synthetic feedback for new users",
                    capability="research", reason="Find a first fix", risk="routine")
    second = invoke("lead", "chat", "/chat", proposal)
    assert second["context"]["history"][-1]["reply"] == "New users"
    result = {"finding": "缺少安装说明"}
    task = invoke("researcher", "webhook", "/work", {"result": result})
    assert task["instruction"] == proposal["instruction"] and "context" not in task
    final = invoke("lead", "chat", "/chat", dict(action="report", message="Add a setup guide"))
    assert final["context"]["history"][-1]["result"] == result
    assert "Add a setup guide" in run(chat, {"BOTARCH_ADMIN_TOKEN": admin}, "\n")
    goal = cli("show", g)
    assert goal["status"] == "active" and goal["work_completed"] == 1 and goal["auto_used"] == 1
    assert not any(cli("inbox").values())
    assert requests.empty() and replies.empty()
    print("PASS CLI, user question, loopback chat and webhook, scoped context, credential isolation")


def mixed_team():
    """Reuse the two existing identities under one supervisor with distinct adapter bearers."""
    config = root / "team.toml"
    config.write_text(f"""
[[bots]]
name = "lead"
mode = "chat"
capabilities = ["coordinate"]
model = "synthetic"
endpoint = "{endpoint}/chat"
key_env = "BOTARCH_ADAPTER_LEAD"
backoff = 0.2

[[bots]]
name = "researcher"
mode = "webhook"
capabilities = ["research"]
endpoint = "{endpoint}/work"
key_env = "BOTARCH_ADAPTER_RESEARCH"
report_blockers = true
backoff = 0.2
""", encoding="utf-8")
    keys = {path: secrets.token_urlsafe(24) for path in ["/chat", "/work"]}
    args = [sys.executable, "-B", "team.py", "run", str(config), "--url", base, "--state", str(root)]
    env = dict(PATH=os.defpath, LANG="C.UTF-8", BOTARCH_ADAPTER_LEAD=keys["/chat"],
               BOTARCH_ADAPTER_RESEARCH=keys["/work"])

    def exchange(path, result):
        actual, headers, raw = requests.get(timeout=15)
        assert actual == path and headers["Authorization"] == "Bearer " + keys[path]
        for secret in (admin, *bot_tokens, *keys.values(), "lease_token", "bot_token", "expires_at"):
            assert secret.encode() not in raw
            if secret != keys[path]:
                assert secret not in str(headers)
        body = json.loads(raw)
        if path == "/chat":
            replies.put((200, {"choices": [{"message": {"content": json.dumps(result)}}]}))
            return json.loads(body["messages"][1]["content"])
        replies.put((200, {"result": result}))
        return body

    def wait_for_goal(condition):
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            snapshot = cli("show", goal_id)
            if condition(snapshot):
                return snapshot
            time.sleep(.1)
        raise AssertionError("expected coordinator state did not arrive")

    team = subprocess.Popen(args, env=env, start_new_session=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        goal_id = cli("goal", "Second synthetic goal", "--lead", "auto",
                      "--auto", "research", "--limit", 2)["id"]
        proposal = dict(action="delegate", risk="budget", capability="research",
                        instruction="Compare two synthetic plans", reason="Review the documented cost")
        turn = exchange("/chat", proposal)
        assert turn["goal_id"] == goal_id and turn["context"]["history"] == []
        pending = wait_for_goal(lambda g: g["decisions"])
        review, = pending["decisions"]
        assert review["status"] == "pending" and review["reason"] == "Declared risk: budget"
        assert pending["total"] == 1 and pending["auto_used"] == 0 and requests.empty()
        cli("approve", review["id"])
        finding = {"finding": "Both fixtures have zero cost."}
        work = exchange("/work", finding)
        assert work["instruction"] == proposal["instruction"] and "context" not in work
        final = exchange("/chat", dict(action="report", message="No charges."))
        assert final["context"]["history"][-1]["result"] == finding
        goal = wait_for_goal(lambda g: g["completed"] == 3)
        assert goal["status"] == "active" and goal["items"][1]["max_attempts"] == 1
        assert goal["work_completed"] == 1 and goal["auto_used"] == 0
        cli("message", goal_id, goal["items"][-1]["id"], "Check one more sample")
        exchange("/chat", dict(proposal, risk="routine", instruction="Review the third sample."))
        exchange("/work", {"botarch_blocker": "There is no third sample."})
        follow = exchange("/chat", {"action": "report", "message": "Stopped at two samples."})
        last = follow["context"]["history"][-1]
        assert last["state"] == "blocked" and last["result"]["message"] == "There is no third sample."
        goal = wait_for_goal(lambda g: g["completed"] == 5)
        assert goal["work_completed"] == goal["blocked"] == goal["auto_used"] == 1
    finally:
        team.terminate()
        out, err = team.communicate(timeout=10)
    assert team.returncode == 0 and requests.empty() and replies.empty()
    assert all(secret.encode() not in out + err for secret in (admin, *bot_tokens, *keys.values()))
    print("PASS supervised chat + webhook, separate adapter keys, risk review and blocked handoff")


bot_tokens = []
with tempfile.TemporaryDirectory() as folder, HTTPServer(("127.0.0.1", 0), Endpoint) as server:
    root = Path(folder)
    endpoint = f"http://127.0.0.1:{server.server_port}"
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .05}, daemon=True)
    thread.start()
    try:
        scenario()
        mixed_team()
    finally:
        server.shutdown()
        thread.join()
