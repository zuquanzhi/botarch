"""Reopen retained workspaces and supervised teams across process restarts."""
import json
import os
import re
import secrets
import selectors
import socket
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from botarch import Client
from scripts.local_state import volume_label


@contextmanager
def workspace(state, mode=".", *options, **keys):
    env = dict(os.environ, BOTARCH_WORKSPACE_DIR=str(state), BOTARCH_TEST_DATABASE_URL="invalid-fixture",
               DATABASE_URL="invalid-fixture", BOTARCH_ADMIN_TOKEN="unrelated-owner", **keys)
    proc = subprocess.Popen(["bash", "scripts/demo.sh", "--workspace", mode, *options, "--keep"], env=env,
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    output = b""
    try:
        deadline = time.monotonic() + 90
        with selectors.DefaultSelector() as poll:
            poll.register(proc.stdout, selectors.EVENT_READ)
            while b"Press Enter" not in output:
                assert time.monotonic() < deadline, "workspace startup timed out"
                if poll.select(1):
                    chunk = os.read(proc.stdout.fileno(), 4096)
                    assert chunk, "workspace quit before it was ready"
                    output += chunk
        url = re.search(rb"Open (http://127\.0\.0\.1:[0-9]+)/", output).group(1).decode()
        token = (state / "admin").read_text().strip()
        assert token.encode() not in output and (state / "password").read_bytes().strip() not in output
        assert all(value.encode() not in output for key, value in keys.items() if key.startswith("BOTARCH_ADAPTER_"))
        for profile in (state / "team").glob("*.connector.json"):
            assert json.loads(profile.read_text())["connector_token"].encode() not in output
        if mode == "--team":
            assert b"No sample tasks were submitted." in output
        elif mode == "." and b"Reopened" not in output:
            assert b"Two specialist results are ready." in output
        assert url.split(":")[-1] == (state / "port").read_text().strip()
        assert proc.poll() is None
        yield Client(url, token), url
    finally:
        try:
            proc.communicate(input=b"\n", timeout=45)
        except subprocess.TimeoutExpired:
            proc.terminate()
            proc.wait(timeout=30)
            raise
    assert proc.returncode == 0


def identities(state):
    return {p.name: p.read_bytes() for p in (state / "team").glob("*.bot.json")}


@contextmanager
def isolated_state():
    with tempfile.TemporaryDirectory() as tmp:
        state = Path(tmp) / "local workspace"
        try:
            yield state
        finally:
            manifest = state / "workspace.json"
            # Only remove this fixture's volume in the test-specific directory.
            if manifest.is_file():
                machine = json.loads(manifest.read_text())["volume"]
                if re.fullmatch("botarch-local-[a-f0-9]{32}", machine) and volume_label(machine) == machine:
                    subprocess.run(["docker", "volume", "rm", machine], check=True, stdout=subprocess.DEVNULL)


def project_review():
    with isolated_state() as state:
        with workspace(state) as (client, initial_url):
            saved = identities(state)
            assert len(saved) == len(client.get("bots")) == 5
            info, = client.get("goals")
            path = f"goals/{info['id']}"
            initial = client.get(path)
            assert initial["work_completed"] == 2
            waiting, = client.get("inbox")["decisions"]
        with workspace(state) as (client, url):
            assert url == initial_url and identities(state) == saved
            assert len(client.get("goals")) == 1 and client.get(path) == initial
            client.call(f"decisions/{waiting['id']}", {"action": "approve"}, 204)
            deadline = time.monotonic() + 40
            while time.monotonic() < deadline:
                goal = client.get(path)
                if (goal["work_completed"] == 4 and goal["items"][-1]["state"] == "completed"
                        and goal["items"][-1]["result"].get("action") == "report"):
                    break
                time.sleep(.25)
            else:
                raise AssertionError("retained workers did not resume")
            assert goal["items"][-2]["result"]["accepted"] is True
            file, = client.get(path + "/knowledge")
        with workspace(state) as (client, url):
            assert url == initial_url and identities(state) == saved
            assert len(client.get("bots")) == 5 and len(client.get("goals")) == 1
            assert client.get(path) == goal and client.get(path + "/knowledge") == [file]
            assert client.get(path)["status"] == "active"
        print("PASS kept workspace reopened twice with stable origin, five identities, one goal and verified Markdown")


def personal_team():
    with isolated_state() as state:
        with workspace(state, "--personal") as (client, initial_url):
            assert not client.get("goals") and len(client.get("bots")) == 6
            env = dict(os.environ, BOTARCH_ADMIN_TOKEN=client.token)
            subprocess.run(["node", "tests/personal_browser.cjs", initial_url], env=env, check=True, timeout=90)
            info, = client.get("goals")
            path = f"goals/{info['id']}"
            goal = client.get(path)
            files = client.get(path + "/knowledge")
            assert [d["status"] for d in goal["decisions"]] == ["approved", "approved"]
            assert len(files) == 1 and "40.10" in files[0]["content"]
        with workspace(state, "--personal") as (client, url):
            assert url == initial_url
            assert client.get(path) == goal and client.get(path + "/knowledge") == files
            assert len(client.get("goals")) == 1 and len(client.get("bots")) == 6
        print("PASS retained personal goal, browser approvals and exact private file after restart")


class Specialist(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        raw = self.rfile.read(int(self.headers["Content-Length"]))
        self.server.calls.append((self.path, self.headers, raw))
        if self.path == "/research":
            reply = {"result": {"finding": "Missing setup guide"}}
        else:
            reply = {"choices": [{"message": {"content": "Here is a synthetic guide."}}]}
        body = json.dumps(reply).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def custom_team(state, server):
    config = state.parent / "custom team.toml"
    template = Path("examples/mixed.toml").read_text(encoding="utf-8")
    config.write_text(re.sub(r"127\.0\.0\.1:900[12]", f"127.0.0.1:{server.server_port}", template),
                      encoding="utf-8")
    keys = {k: secrets.token_urlsafe(20) for k in ("BOTARCH_ADAPTER_READER", "BOTARCH_ADAPTER_WRITER")}

    def wait_for(client, condition):
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            goal = client.get(path)
            if condition(goal):
                return goal
            time.sleep(.15)
        raise AssertionError("custom team did not reach the expected stage")

    with workspace(state, "--team", config, **keys) as (client, origin):
        saved = identities(state)
        bots = {b["name"]: b["id"] for b in client.get("bots")}
        assert len(bots) == len(saved) == 3 and not client.get("goals") and not server.calls
        private = [client.token, (state / "password").read_text().strip(),
                   *(json.loads(data)["bot_token"] for data in saved.values())]
        created = client.call("goals", dict(title="Write a guide", kind="work", coordinator_id=bots["planner"],
                                          auto_capabilities=["research"], auto_limit=1), 201)
        path = f"goals/{created['id']}"
        pending = wait_for(client, lambda g: g["decisions"])
        decision, = pending["decisions"]
        assert decision["status"] == "pending" and pending["work_completed"] == 1
        assert pending["items"][1]["bot_id"] == bots["reader"]
        assert [p for p, _, _ in server.calls] == ["/research"]

    old_key = keys["BOTARCH_ADAPTER_WRITER"]
    keys["BOTARCH_ADAPTER_WRITER"] = secrets.token_urlsafe(20)
    with workspace(state, "--team", config, **keys) as (client, url):
        assert url == origin and identities(state) == saved and client.get(path) == pending
        client.call(f"decisions/{decision['id']}", {"action": "approve"}, 204)
        final = wait_for(client, lambda g: (g["items"][-1]["result"] or {}).get("action") == "report")
        assert final["work_completed"] == 2 and final["status"] == "active"
        assert final["items"][-2]["bot_id"] == bots["writer"]
        assert "synthetic guide" in final["items"][-1]["result"]["message"]
        assert [p for p, _, _ in server.calls] == ["/research", "/v1/chat/completions"]
        for (_, headers, raw), key in zip(server.calls, keys.values(), strict=True):
            assert headers["Authorization"] == "Bearer " + key
            for secret in [*private, old_key, *keys.values(), "lease_token", "bot_token"]:
                assert secret.encode() not in raw
                if secret != key:
                    assert secret not in str(headers)
        chat = json.loads(server.calls[1][2])
        assert chat["model"] == "local-writer"
        job = json.loads(chat["messages"][1]["content"])
        assert "Missing setup guide" in job["instruction"] and "context" not in job
    print("PASS custom team, empty start, webhook evidence, retained approval, rotated chat key and no duplicate work")


def assistant_team():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        addr = f"127.0.0.1:{sock.getsockname()[1]}"
    with isolated_state() as state:
        def launch():
            return workspace(state, "--team", "examples/muse-dot.toml", BOTARCH_CONNECTOR_ADDR=addr)

        def invoke(action, **args):
            proc = subprocess.run([sys.executable, "-B", "botarch_mcp.py", "--connector",
                                   state / "team/muse.connector.json", "--call", action],
                                  capture_output=True, input=json.dumps(args).encode(), check=True, timeout=10)
            return json.loads(proc.stdout)

        with launch() as (client, origin):
            profile = (state / "team/muse.connector.json").read_bytes()
            assert json.loads(profile)["url"] == "http://" + addr
            assert not client.get("goals")
            reader = invoke("status")
            assert not reader["available"] and not reader["busy"]
            gid = client.call("goals", dict(title="Sample", kind="work", worker_ids=[reader["id"]]), 201)["id"]
            path = f"goals/{gid}"
            client.call(path + "/items", dict(capability="research", instruction="Inspect the sample."), 201)
            job = invoke("claim", request_id="stable")
            assert job["state"] == "assigned"
        with launch() as (client, url):
            assert origin == url and (state / "team/muse.connector.json").read_bytes() == profile
            assert invoke("claim", request_id="stable") == job
            for _ in range(2):
                assert invoke("complete", receipt=job["receipt"], text="Verified")["state"] == "completed"
            item, = client.get(path)["items"]
            assert item["result"]["summary"] == "Verified" and len(item["attempts"]) == 1
            assert len(client.get("bots")) == 3
    print("PASS assistant workspace, scoped connector, live receipt across binary restarts and one recorded result")


if __name__ == "__main__":
    project_review()
    personal_team()
    assistant_team()
    with isolated_state() as state, HTTPServer(("127.0.0.1", 0), Specialist) as server:
        server.calls = []
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            custom_team(state, server)
        finally:
            server.shutdown()
            thread.join()
