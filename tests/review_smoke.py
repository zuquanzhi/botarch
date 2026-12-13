"""Use the real review team on a private fixture and the current checkout."""
import os
import json
import re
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


def changes(directory, identity, expected=True):
    cmd = subprocess.run([sys.executable, "-B", "examples/review.py", directory, "--watch", identity, "--once"],
                         env=public, text=True, capture_output=True, timeout=10)
    assert (cmd.returncode == 0) == expected, cmd.stderr
    assert "channel_token" not in cmd.stdout + cmd.stderr
    return cmd.stdout


def verify_tour(approved, declined, text):
    """Keep only reproducible, non-identifying fields for the offline replay."""
    branch = approved["items"][-8:]
    trace = dict(title=approved["title"],status=approved["status"],
        plan=branch[0]["result"]["plan"],
        checks=[dict(role=i["capability"], result=i["result"]) for i in branch[1:3]],
        proposal=branch[3]["result"],draft=text,verification=branch[6]["result"]["checks"],
        report=branch[7]["result"]["message"],declined=declined["items"][-1]["result"]["message"])
    assert "lease_token" not in json.dumps(trace) and "bot_token" not in json.dumps(trace)
    if os.environ.get("BOTARCH_CAPTURE_TOUR") == "1":
        print("TOUR_JSON " + json.dumps(trace, ensure_ascii=True))
        return
    html = Path("docs/try.html").read_text(encoding="utf-8")
    embedded = re.search(r'<script id="trace" type="application/json">(.*?)</script>',html,re.S)
    assert embedded and json.loads(embedded.group(1))==trace, "Offline tour needs refreshing"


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
        assert report["work_completed"] == 4 and report["auto_used"] == 3
        writer, _, checker, _ = report["items"][-4:]
        assert writer["bot_id"] != checker["bot_id"] and checker["result"]["accepted"]
        assert all(checker["result"]["checks"].values()) and "draft" not in writer["result"]
        document, = api(f"goals/{gid}/knowledge")
        assert document["visible_to"] == [checker["bot_id"]] and document["source_item_id"] == writer["id"]
        assert "publish a license" in document["content"] and confidential not in document["content"]
        assert folder not in json.dumps(document) and "Private" not in json.dumps(document)
        run("examples/review.py",".","--state",state,"--follow",str(gid))
        fresh=wait(gid,lambda g:len(g["decisions"])==2)
        assert fresh["items"][-1]["result"]["action"]=="parallel" and fresh["auto_used"]==3
        api(f"decisions/{fresh['decisions'][-1]['id']}",dict(action="approve"),204)
        fresh=wait(gid,lambda g:len(g["decisions"])==3)
        assert all(not item["result"]["missing"] for item in fresh["items"][-3:-1])
        api(f"decisions/{fresh['decisions'][-1]['id']}",dict(action="approve"),204)
        verify=wait(gid,lambda g:len(g["decisions"])==4)
        assert verify["items"][-1]["result"]["capability"]=="feedback.check"
        api(f"decisions/{verify['decisions'][-1]['id']}",dict(action="approve"),204)
        final=wait(gid,lambda g:g["work_completed"]==8 and g["items"][-1]["state"]=="completed"
                   and g["items"][-1]["kind"]=="coordination")
        assert final["status"]=="active" and final["items"][-1]["result"]["action"]=="report"
        assert len({item["bot_id"] for item in final["items"]})==5
        file = Path(folder) / "verified.md"
        run("examples/review.py", "--export", str(gid), "--out", file)
        text = file.read_text(encoding="utf-8")
        current = api(f"goals/{gid}/knowledge")[0]
        assert text == current["content"] and "publish a license" not in text
        assert final["items"][-2]["result"]["artifact_id"] == current["id"]
        assert text.count("- [ ] ") == 4
        # Old approvals and a digest alone are insufficient after the owner
        # updates the current version, even when the text has not changed.
        api(f"knowledge/{current['id']}", dict(version=1,content=text), method="PATCH")
        rejected = file.with_name("old.md")
        stale = subprocess.run([sys.executable,"-B","examples/review.py","--export",str(gid),"--out",str(rejected)],
                               env=private, capture_output=True, text=True, timeout=10)
        assert stale.returncode != 0 and "changed" in stale.stderr and not rejected.exists()
        watcher = state / "project.channel.json"
        run("examples/review.py", project, "--state", state, "--submit", "--watch-file", watcher, "--rounds", "3")
        another=next(g["id"] for g in api("goals") if g["id"]!=gid)
        pending=wait(another,lambda g:len(g["decisions"])==1)
        assert pending["auto_limit"] == 9
        assert "Waiting" in changes(project, watcher)
        changes(folder, watcher, expected=False)
        api(f"decisions/{pending['decisions'][0]['id']}",dict(action="reject",message="Keep the two findings only."),204)
        declined=wait(another,lambda g:g["items"][-1]["state"]=="completed" and g["items"][-1]["result"].get("action")=="report")
        assert declined["work_completed"]==2 and declined["status"]=="active"
        assert not api(f"goals/{another}/knowledge")
        verify_tour(final, declined, text)
        assert "unchanged" in changes(project, watcher)
        project_readme = project / "README.md"
        project_readme.write_text("# Sample\n## Quickstart\n" + confidential)
        assert "1 change requests remaining" in changes(project, watcher)
        waiting = wait(another, lambda g: len(g["decisions"]) == 2)
        assert "start" not in waiting["items"][-3]["result"]["missing"]
        event, = api(f"goals/{another}/agenda")["events"]
        assert event["turn_id"] and confidential not in event["message"] and folder not in event["message"]
        assert all(type(flag) is bool for flag in json.loads(event["message"])["facts"].values())
        assert confidential not in watcher.read_text() and folder not in watcher.read_text()
        project_readme.write_text("# Sample\n" + confidential)
        assert "Waiting" in changes(project, watcher)
        api(f"decisions/{waiting['decisions'][-1]['id']}", dict(action="reject", message="No draft"), 204)
        wait(another, lambda g: g["items"][-1]["state"] == "completed" and g["items"][-1]["result"].get("action") == "report")
        assert "0 change requests remaining" in changes(project, watcher)
        assert "allowance used" in changes(project, watcher)
        assert api("channels")[0]["events_used"] == 2
        last = wait(another, lambda g: len(g["decisions"]) == 3)
        assert "start" in last["items"][-3]["result"]["missing"]
        assert len(api(f"goals/{another}/agenda")["events"]) == 2
        print("PASS scoped change watcher, idle suppression, reverting indicators and bounded event allowance")
        print("PASS five rule workers, parallel checks, private file, independent verification, export, stale version and fresh snapshot")
    finally:
        supervisor.terminate()
        supervisor.wait(timeout=12)
