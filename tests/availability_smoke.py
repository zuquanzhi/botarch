"""A disabled credential must never block the remaining supervised workers."""
import os
import subprocess
import sys
import tempfile
import time

from http_fixture import admin, api, patch


def polling(ids):
    wait_until = time.monotonic() + 20
    while time.monotonic() < wait_until:
        if team.poll() is not None:
            raise AssertionError(f"healthy workers stopped with a disabled teammate ({team.returncode})")
        bots = api("bots")
        assert len(bots) == 4
        if {b["id"] for b in bots if b["last_poll_at"]} == ids:
            return
        time.sleep(.15)
    raise AssertionError("worker did not resume polling")


public = dict(PATH=os.defpath, LANG="C.UTF-8", BOTARCH_URL=sys.argv[1])
with tempfile.TemporaryDirectory() as folder:
    options = ["examples/team.toml", "--state", folder]
    cmd = [sys.executable, "-B", "team.py"]
    subprocess.run([*cmd, "init", *options], env=dict(public, BOTARCH_ADMIN_TOKEN=admin),
                   capture_output=True, check=True, timeout=12)
    paused, revoked, first, second = [b["id"] for b in api("bots")]
    patch(f"bots/{paused}", status="offline")
    patch(f"bots/{revoked}", revoke=True)
    strict = subprocess.run([*cmd, "run", *options], env=public, capture_output=True, timeout=10)
    assert strict.returncode == 1
    team = subprocess.Popen([*cmd, "run", *options, "--wait-for-ready"], env=public,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
    try:
        polling({first, second})
        patch(f"bots/{paused}", status="ready")
        polling({first, second, paused})
        assert api("bots")[1]["revoked_at"] is not None
    finally:
        if team.poll() is None:
            team.terminate()
        output, error = team.communicate(timeout=10)
    assert admin.encode() not in output + error
    assert team.returncode == 0
print("PASS strict registration checks, isolated unavailable identities, reactivation and permanent revocation")
