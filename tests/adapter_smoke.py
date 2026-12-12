"""An offline coordinator and specialist wired through the real CLI and HTTP bridges."""
import json
import os
import queue
import secrets
import subprocess
import sys
import tempfile
import threading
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


bot_tokens = []
with tempfile.TemporaryDirectory() as folder, HTTPServer(("127.0.0.1", 0), Endpoint) as server:
    root = Path(folder)
    endpoint = f"http://127.0.0.1:{server.server_port}"
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .05}, daemon=True)
    thread.start()
    try:
        scenario()
    finally:
        server.shutdown()
        thread.join()
