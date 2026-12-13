"""Rules must work without any local model or account."""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import planner


class PlannerTests(unittest.TestCase):
    def test_generic_follow_up_does_not_rescan_an_old_snapshot(self):
        profile = json.dumps(dict(profile="project-review-v2", facts={"readme": True}))
        job = dict(kind="coordination", instruction="Check for new feedback", context=dict(
            title="Check a project", kind="work", constraints=profile, history=[],
            capabilities=["docs.audit", "community.audit", "feedback.draft", "feedback.check"],
            last_report="Previous summary"))
        outcome = planner.coordinate(job)
        self.assertEqual(outcome["action"], "report")
        self.assertIn("--follow", outcome["message"])
        job["instruction"] = profile
        self.assertEqual(planner.coordinate(job)["action"], "parallel")

    def decide(self, history=(), counts=None, capabilities=None, title="Improve a software project", kind="work"):
        return planner.coordinate(dict(kind="coordination", instruction=title, context=dict(
            title=title, kind=kind, constraints="Only offline fixtures", history=list(history),
            capabilities=capabilities if capabilities is not None else ["research","coding","test"],
            round_steps=counts or {})))

    def test_discovery_and_role_order(self):
        first=self.decide()
        self.assertEqual(first["plan"],["research","coding","test"])
        self.assertEqual(first["capability"],"research")
        self.assertIn("Only offline fixtures",first["instruction"])
        done=dict(kind="work",capability="research",state="completed",result={"finding":"Missing manual"})
        next_step=self.decide([done],dict(research=1))
        self.assertEqual(next_step["risk"],"direction")
        self.assertIn("Missing manual",next_step["instruction"])
        self.assertEqual(self.decide(capabilities=[])["action"],"ask")
        self.assertEqual(self.decide(title="规划下周",kind="life",capabilities=["planning"])["capability"],"planning")

    def test_rejection_and_bounded_rework(self):
        refused=dict(kind="coordination",state="completed",result={},decision="rejected",reply="Keep local")
        self.assertEqual(self.decide([refused])["action"],"report")
        code=dict(kind="work",capability="coding",state="completed",result={"change":"first"})
        fail=dict(kind="work",capability="test",state="completed",result={"accepted":False,"message":"regression"})
        retry=self.decide([code,fail],dict(research=1,coding=1,test=1))
        self.assertEqual(retry["capability"],"coding")
        self.assertEqual(retry["risk"],"direction")
        self.assertEqual(self.decide([code,fail],dict(coding=2))["action"],"report")

    def test_clarification_and_size_bound(self):
        blocked=dict(kind="work",state="blocked",capability="research",instruction="Inspect",result={"message":"Missing data"})
        self.assertEqual(self.decide([blocked],dict(research=1))["action"],"ask")
        answer=dict(kind="coordination",state="completed",result={},decision="answered",reply="Use the sample")
        self.assertIn("Use the sample", self.decide([blocked,answer],dict(research=1))["instruction"])
        big = self.decide(title="项目"*680)
        self.assertLess(len(json.dumps(big,ensure_ascii=False).encode()),8192)
        self.assertIsNone(planner.project_facts('{"profile":"project-review-v1","facts":{"text":"private"}}'))
