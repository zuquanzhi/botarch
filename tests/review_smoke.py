"""Use the real review team on a private fixture and the current checkout."""
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from http_fixture import api, admin

url = sys.argv[1]
private = dict(PATH=os.defpath, LANG="C.UTF-8", BOTARCH_ADMIN_TOKEN=admin, BOTARCH_URL=url)
public = dict(PATH=os.defpath, LANG="C.UTF-8", BOTARCH_URL=url)


def run(*args):
    cmd = subprocess.run([sys.executable, "-B", *args], env=private, text=True, capture_output=True, timeout=30)
    assert admin not in cmd.stdout + cmd.stderr
    assert cmd.returncode==0, cmd.stderr
    return cmd.stdout


def wait(gid, check):
    deadline = time.monotonic()+40
    while time.monotonic()<deadline:
        data=api(f"goals/{gid}")
        if check(data):
            return data
        time.sleep(0.2)
    raise AssertionError("Review team timed out")


with tempfile.TemporaryDirectory() as folder:
    state = Path(folder) / "state"
    project = Path(folder) / "private-project"
    project.mkdir()
    confidential = "fake-private-text-must-never-be-sent"
    (project / "README.md").write_text("# Sample\n"+confidential)
    (project / ".env").write_text(confidential)
    assert confidential not in run("examples/review.py",project)
    config = ["examples/review.toml","--state",state]
    run("team.py","init",*config)
    supervisor = subprocess.Popen([sys.executable,"-B","team.py","run",*config],
                                  env=public, stdout=subprocess.DEVNULL,start_new_session=True)
    try:
        run("examples/review.py",project,"--state",state,"--submit")
        gid=api("goals")[0]["id"]
        first=wait(gid,lambda g:len(g["decisions"])==1)
        assert first["work_completed"]==2 and first["auto_used"]==2
        assert confidential not in str(first) and folder not in str(first)
        assert "license" in first["items"][2]["result"]["missing"]
        gate=first["decisions"][0]
        api(f"decisions/{gate['id']}",dict(action="approve"),204)
        report=wait(gid,lambda g:g["items"][-1]["state"]=="completed" and g["items"][-1]["kind"]=="coordination"
                    and g["items"][-1]["result"]["action"]=="report")
        assert "publish a license" in report["items"][-1]["result"]["message"]
        run("examples/review.py",".","--state",state,"--follow",str(gid))
        fresh=wait(gid,lambda g:len(g["decisions"])==2)
        assert fresh["items"][-1]["result"]["action"]=="parallel" and fresh["auto_used"]==2
        api(f"decisions/{fresh['decisions'][-1]['id']}",dict(action="approve"),204)
        fresh=wait(gid,lambda g:len(g["decisions"])==3)
        assert all(not item["result"]["missing"] for item in fresh["items"][-3:-1])
        api(f"decisions/{fresh['decisions'][-1]['id']}",dict(action="approve"),204)
        final=wait(gid,lambda g:g["work_completed"]==6 and g["items"][-1]["state"]=="completed"
                   and g["items"][-1]["kind"]=="coordination")
        assert final["status"]=="active" and final["items"][-1]["result"]["action"]=="report"
        assert len({item["bot_id"] for item in final["items"]})==4
        print("PASS four real local rule workers, redacted fixture, parallel checks, approval, report, fresh project snapshot")
    finally:
        supervisor.terminate()
        supervisor.wait(timeout=12)
