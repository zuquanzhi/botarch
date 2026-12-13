"""A syntactically successful write can still fail the independent quality check."""
import json
import sys
from pathlib import Path

from http_fixture import api, bot, claim, finish, goal, worker_call

root = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(root), str(root / "examples")]
from planner import coordinate
from review_bot import CHECKS, digest, draft, evaluate, verify

lead = bot("planner", "coordinate")
auditors = [bot(name, name) for name in CHECKS]
writer = bot("writer", "feedback.draft")
reviewer = bot("reviewer", "feedback.check")
facts = {field: True for checks in CHECKS.values() for field in checks}


def plan():
    job = claim(lead)
    output = coordinate(job)
    finish(lead, job, output)
    return output


def approve(gid):
    decision, = api("inbox")["decisions"]
    assert decision["goal_id"] == gid and decision["proposal"]["capability"] == "feedback.draft"
    api(f"decisions/{decision['id']}", dict(action="approve"), 204)


def write_and_review(broken):
    job = claim(writer)
    text = "# Incomplete draft" if broken else draft(job["instruction"].splitlines()[1:])
    handoff = dict(artifacts=[dict(title="first-run.md", content=text)])
    finish(writer, job, dict(sha256=digest(text)), handoff=handoff)
    assert plan()["capability"] == "feedback.check"
    check = claim(reviewer)
    spec = json.loads(check["instruction"])
    assert spec["item_id"] == job["id"]
    for file in check["artifacts"]:
        file["content"] = worker_call(reviewer, check, "knowledge", 200,
                                     knowledge_id=file["id"], version=file["version"])["content"]
    verified = verify(spec, check["artifacts"])
    assert verified["accepted"] is not broken and verified["source_item_id"] == job["id"]
    finish(reviewer, check, verified)


for repair in (True, False):
    gid = goal("First run", coordinator_id=lead["id"], worker_ids=[b["id"] for b in [*auditors, writer, reviewer]],
               artifact_readers=[reviewer["id"]], auto_capabilities=[*CHECKS, "feedback.check"], auto_limit=4,
               constraints=json.dumps(dict(profile="project-review-v2", facts=facts)))
    assert plan()["action"] == "parallel"
    for auditor in auditors:
        job = claim(auditor)
        finish(auditor, job, evaluate(job["capability"], json.loads(job["instruction"])))
    assert plan()["capability"] == "feedback.draft"
    approve(gid)
    write_and_review(True)
    revision = plan()
    assert revision["risk"] == "direction" and "first-run checklist" in revision["instruction"]
    claim(writer, 204)  # a failed check cannot reuse approval
    approve(gid)
    write_and_review(not repair)
    report = plan()
    assert report["action"] == "report"
    assert ("Verified first-run.md" in report["message"]) == repair
    assert ("could not be verified" in report["message"]) != repair
    snapshot = api(f"goals/{gid}")
    assert snapshot["status"] == "active" and snapshot["auto_used"] == 4
    assert len(api(f"goals/{gid}/knowledge")) == len(snapshot["decisions"]) == 2
    claim(lead, 204)
    claim(writer, 204)

print("PASS failed first draft, fresh owner review, exact-file repair and bounded stop on repeated failure")
