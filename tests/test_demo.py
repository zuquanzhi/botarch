import sys
import unittest
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from demo import Coordinator


class CoordinatorTests(unittest.TestCase):
    def test_advance_requires_a_known_finding_and_no_followup(self):
        coordinator = Coordinator("http://127.0.0.1")
        item = dict(id=3, capability="research", result={"obstacle": "missing quickstart"})
        goal = dict(status="active", kind="work", total=1, completed=1, items=[item])
        coordinator.call = Mock()
        for change in [dict(completed=0), dict(total=2), dict(status="paused"),
                       dict(items=[dict(item, capability="writing")]),
                       dict(items=[dict(item, result={"obstacle": "unknown"})])]:
            with self.subTest(change=change):
                coordinator.call.reset_mock()
                coordinator.call.return_value = dict(goal, **change)
                self.assertIsNone(coordinator.advance(7))
                coordinator.call.assert_called_once_with("goals/7", method="GET")
