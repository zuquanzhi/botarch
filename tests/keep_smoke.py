"""Reopen the same private database and worker identities in three compiled workspaces."""
import json
import os
import re
import selectors
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from botarch import Client
from scripts.local_state import volume_label


@contextmanager
def workspace(state):
    env = dict(os.environ, BOTARCH_WORKSPACE_DIR=str(state), BOTARCH_TEST_DATABASE_URL="invalid-fixture",
               DATABASE_URL="invalid-fixture", BOTARCH_ADMIN_TOKEN="unrelated-owner")
    proc = subprocess.Popen(["bash", "scripts/demo.sh", "--workspace", ".", "--keep"], env=env,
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


with tempfile.TemporaryDirectory() as tmp:
    state = Path(tmp) / "local workspace"
    machine = None
    try:
        with workspace(state) as (client, initial_url):
            machine = json.loads((state / "workspace.json").read_text())["volume"]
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
    finally:
        # Only this isolated test removes the volume it just provisioned.
        if machine and re.fullmatch("botarch-local-[a-f0-9]{32}", machine) and volume_label(machine) == machine:
            subprocess.run(["docker", "volume", "rm", machine], check=True, stdout=subprocess.DEVNULL)
