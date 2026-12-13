"""A lost response must not spend a second event or drop the pending snapshot."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "examples")]
import botarch
import review_watch
from review_bot import CHECKS


class WatcherTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "progress"
        self.config = dict(id=2, goal_id=8, allowance=1)
        self.state = dict(channel=2, last="baseline", sent=0)
        self.client = Mock()
        self.row = dict(id=8, status="active", pending=0, unfinished=0, pending_events=0)
        self.client.get.return_value = [self.row]
        self.scan = Mock(return_value={k: True for group in CHECKS.values() for k in group})

    def check(self):
        return review_watch.check(self.client, self.config, self.state, self.path, self.scan)

    def test_retry_the_same_snapshot_after_losing_the_final_response(self):
        self.client.call.side_effect = [TimeoutError(), botarch.APIError("duplicate", 409, "event already recorded")]
        with self.assertRaises(TimeoutError):
            self.check()
        self.state = json.loads(self.path.read_text())
        self.assertIn("pending", self.state)
        self.assertTrue(self.check()[1])
        first, retry = self.client.call.call_args_list
        self.assertEqual(first, retry)
        self.assertEqual(first.args[0], "feed/8/events")
        self.assertEqual(self.scan.call_count, 1)
        self.assertEqual(self.state["sent"], 1)
        self.assertNotIn("pending", json.loads(self.path.read_text()))
        self.assertTrue(self.check()[1])
        self.assertEqual(self.client.call.call_count, 2)

    def test_other_conflicts_are_not_treated_as_acknowledgements(self):
        self.client.call.side_effect = botarch.APIError("closed", 409, "open coordinated goal required")
        with self.assertRaises(botarch.APIError):
            self.check()
        self.assertEqual(self.state["sent"], 0)

    def test_paused_or_busy_goal_does_not_read_the_project(self):
        for change in (dict(status="paused"), dict(pending=1), dict(unfinished=1), dict(pending_events=1)):
            self.client.get.return_value = [dict(self.row, **change)]
            self.assertFalse(self.check()[1])
        self.client.get.return_value = [dict(self.row, status="closed")]
        self.assertTrue(self.check()[1])
        self.scan.assert_not_called()
        self.client.call.assert_not_called()
