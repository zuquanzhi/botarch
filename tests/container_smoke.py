"""Exercise a real, local-only Linux Docker worker built from scratch by CI."""
import json
import os
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from runner import Worker, isolated_args


image = "botarch-worker-fixture:local"
opts = SimpleNamespace(mode="container", executable=None, timeout=12, image=image)
worker = Worker(opts, "synthetic")


def run(instruction):
    expiry = (datetime.now(timezone.utc) + timedelta(seconds=60)).isoformat()
    return worker.execute(json.dumps({"instruction": instruction}), expiry, lambda: expiry)


def containers():
    return subprocess.check_output(
        ["docker", "ps", "-aq", "--filter", "ancestor=" + image], timeout=5).strip()


assert not containers()
try:
    report = json.loads(run("sample"))
except ValueError:
    # Only this trusted, synthetic scratch image may print Docker diagnostics.
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run(isolated_args(image, Path(tmp) / "cid"), timeout=12,
                       env={"PATH": os.defpath, "HOME": tmp, "LANG": "C.UTF-8"},
                       input=b'{"instruction":"diagnose"}', check=True)
    raise
assert report["isolated"] == "sample"
assert report["checks"] and all(report["checks"].values()), report
opts.timeout = 3
try:
    run("wait")
except ValueError as exc:
    assert str(exc) == "executor timed out", exc
else:
    raise AssertionError("expected a timeout")
deadline = time.monotonic() + 5
while containers():
    if time.monotonic() >= deadline:
        raise AssertionError("container remained after timeout")
    time.sleep(.1)
print("PASS real container, unprivileged UID, read-only root, loopback only, no capabilities and timeout cleanup")
