import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from runner import Worker


class ExecutorLimits(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / "fixture"
        self.worker = Worker(SimpleNamespace(executable=path, mode="stdin", bot=2,
                                             timeout=2, url="http://127.0.0.1"), "fixture")

    def fixture(self, body):
        path = self.worker.opts.executable
        path.write_text("#!" + sys.executable + "\n" + body)
        path.chmod(0o700)

    def claim(self, seconds):
        return {"id": 1, "instruction": "synthetic", "lease_token": "fixture",
                "expires_at": (datetime.now(timezone.utc) + timedelta(seconds=seconds)).isoformat()}

    def test_renewal_loss_discards_output(self):
        self.fixture("import time; print('partial', flush=True); time.sleep(10)")
        self.worker.post = Mock(side_effect=[self.claim(.6), ValueError("lease lost")])
        before = time.monotonic()
        with self.assertRaisesRegex(ValueError, "lease lost"):
            self.worker.run_one()
        self.assertLess(time.monotonic() - before, 2)
        self.assertEqual([c.args[0] for c in self.worker.post.call_args_list],
                         ["bots/2/claims", "items/1/renewal"])

    def test_output_limit(self):
        self.fixture("print('x'*9000)")
        self.worker.post = Mock(return_value=self.claim(10))
        with self.assertRaisesRegex(ValueError, "output limit"):
            self.worker.run_one()
        self.worker.post.assert_called_once()

    def test_timeout(self):
        self.fixture("import time; time.sleep(10)")
        self.worker.opts.timeout = .15
        self.worker.post = Mock(return_value=self.claim(10))
        with self.assertRaisesRegex(ValueError, "timed out"):
            self.worker.run_one()
        self.worker.post.assert_called_once()

    def test_smoke_rejects_missing_dedicated_key_or_continuous_mode(self):
        opts = self.worker.opts
        opts.mode = "deepseek-smoke"
        opts.once = True
        with self.assertRaises(ValueError):
            Worker(opts, "fixture")
        opts.once = False
        with self.assertRaises(ValueError):
            Worker(opts, "fixture", "synthetic")

    def test_smoke_accepts_only_fixed_prompt_and_result(self):
        opts = self.worker.opts
        opts.mode = "deepseek-smoke"
        opts.once = True
        worker = Worker(opts, "fixture", "synthetic")
        self.fixture("import os; print(os.environ['DEEPSEEK_API_KEY'])")
        claim = self.claim(10)
        worker.post = Mock(return_value=claim)
        with self.assertRaisesRegex(ValueError, "unexpected smoke instruction"):
            worker.run_one()
        claim["instruction"] = "Return exactly BOTARCH-SMOKE-2026"
        with self.assertRaisesRegex(ValueError, "unexpected smoke response"):
            worker.run_one()
        self.assertEqual([c.args[0] for c in worker.post.call_args_list], ["bots/2/claims"] * 2)
