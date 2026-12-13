"""No network access outside the process is required."""
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import botarch
import bridge
import runner


class IdentityTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "writer.bot.json"
        self.args = SimpleNamespace(url=botarch.DEFAULT_URL, out=self.path, name="writer", capabilities=["writing"])
        self.client = Mock()
        self.client.call.return_value = {"id": 17, "bot_token": "synthetic"}

    def test_exclusive_registration_keeps_token_out_of_output(self):
        result = botarch.register(self.client, self.args)
        self.assertEqual(result, {"id": 17, "identity": str(self.path)})
        self.assertEqual(runner.identity(self.path), (17, self.args.url, "synthetic"))
        with self.assertRaises(FileExistsError):
            botarch.register(self.client, self.args)
        self.client.call.assert_called_once()
        self.assertEqual(runner.identity(self.path)[2], "synthetic")

    def test_never_issue_a_credential_if_storage_is_unsafe(self):
        with patch("botarch.check_private_file", side_effect=ValueError("unsafe")):
            with self.assertRaises(ValueError):
                botarch.register(self.client, self.args)
        self.client.call.assert_not_called()
        self.assertFalse(self.path.exists())

    @unittest.skipUnless(os.name == "posix", "POSIX permission bits")
    def test_reject_group_readable_identity(self):
        botarch.register(self.client, self.args)
        self.path.chmod(0o640)
        with self.assertRaisesRegex(ValueError, "private file"):
            runner.identity(self.path)

    def test_error_cleans_up_reserved_file(self):
        self.client.call.side_effect = botarch.APIError("registration failed")
        with self.assertRaises(botarch.APIError):
            botarch.register(self.client, self.args)
        self.assertFalse(self.path.exists())


class BridgeTests(unittest.TestCase):
    def test_reading_attachment_text_and_emitting_a_handoff_are_separate_opt_ins(self):
        job = dict(id=3, goal_id=1, kind="work", instruction="review", capability="check",
                   lease_token="lease-secret", expires_at="unused", artifacts=[dict(id=7, version=2)])
        output = dict(result={"ok": True}, botarch_handoff=dict(artifacts=[dict(title="draft", content="sample")]))
        for enabled in (False, True):
            worker = runner.Worker(SimpleNamespace(mode="json", bot=1, read_artifacts=enabled,
                                                   collaborate=enabled), "bot-secret")
            worker.post = Mock(side_effect=[job, {"content": "approved draft"}, None] if enabled else [job, None])
            worker.execute = Mock(return_value=json.dumps(output))
            worker.run_one()
            sent = worker.execute.call_args.args[0]
            self.assertNotIn("lease-secret", sent)
            self.assertEqual("approved draft" in sent, enabled)
            completion = worker.post.call_args.args[1]
            if enabled:
                self.assertEqual(worker.post.call_args_list[1].args, ("items/3/knowledge",
                    dict(bot_id=1, lease_token="lease-secret", knowledge_id=7, version=2)))
                self.assertEqual(completion["handoff"], output["botarch_handoff"])
                self.assertEqual(completion["result"], output["result"])
            else:
                self.assertNotIn("handoff", completion)
                self.assertEqual(completion["result"], output)

    def test_container_image_is_data_and_never_a_docker_option(self):
        for image in ("--privileged", "-v", "", "bad image", "foo\nbar", "/", None):
            with self.subTest(image=image), self.assertRaises(ValueError):
                runner.isolated_args(image, Path("/tmp/fixture"))
        image = "localhost:5000/worker:v2"
        args = runner.isolated_args(image, Path("/tmp/fixture"))
        self.assertEqual(args[-1], image)
        for required in ("--network=none", "--pull=never", "--read-only", "--user=65534:65534",
                         "--cap-drop=ALL", "--security-opt=no-new-privileges", "--rm", "--cidfile",
                         "/tmp:rw,noexec,nosuid,nodev,size=16m,mode=1777"):
            self.assertIn(required, args)

    def test_adapter_and_workspace_destinations_are_separate(self):
        for origin in ["http://127.0.0.1:9000", "http://[::1]"]:
            botarch.local_origin(origin)
            bridge.check_endpoint(origin + "/run", False)
        for endpoint in ["http://remote.example", "http://user@127.0.0.1", "ftp://127.0.0.1",
                         "http://127.0.0.1:0", "http://127.0.0.1:90000", "http://127.0.0.1?x=y",
                         "https://remote.example", "http://127.0.0.1:123#test"]:
            with self.subTest(endpoint=endpoint):
                with self.assertRaises(ValueError):
                    botarch.local_origin(endpoint)
                with self.assertRaises(ValueError):
                    bridge.check_endpoint(endpoint, False)
        with self.assertRaises(ValueError):
            bridge.check_endpoint("http://remote.example", True)
        self.assertEqual(bridge.check_endpoint("https://remote.example/v1/chat/completions", True).hostname,
                         "remote.example")

    def request(self, status, body, job_kind="work"):
        with patch("bridge.HTTPConnection") as connect:
            response = connect.return_value.getresponse.return_value.__enter__.return_value
            response.status = status
            response.read.return_value = body
            try:
                return bridge.request_job({"kind": job_kind}, "chat", "http://127.0.0.1/chat",
                                          "fixture", "adapter-secret", False, 1)
            finally:
                connect.assert_called_once()
                connect.return_value.request.assert_called_once()
                connect.return_value.close.assert_called_once()

    def test_no_redirects_large_answers_or_partial_generations(self):
        for status, body in [(307, b""), (200, b"x" * 65537), (200, b"not JSON"),
                             (200, b'{"choices":[{"finish_reason":"length"}]}'),
                             (200, b'{"choices":[{"message":{"content":"hi","tool_calls":[{}]}}]}')]:
            with self.subTest(status=status, size=len(body)):
                with self.assertRaises(ValueError):
                    self.request(status, body)

    def test_only_coordinator_responses_are_interpreted_as_actions(self):
        proposal = dict(action="report", message="Synthetic report")
        raw = json.dumps({"choices": [{"message": {"content": json.dumps(proposal)}}]}).encode()
        self.assertEqual(self.request(200, raw), {"stdout": json.dumps(proposal)})
        self.assertEqual(self.request(200, raw, "coordination"), proposal)

    def test_untrusted_job_cannot_change_destination_or_see_internal_fields(self):
        worker = runner.Worker(SimpleNamespace(mode="webhook", bot=1), "bot-secret")
        job = dict(id=2, kind="work", goal_id=1, capability="writing", instruction="data",
                   lease_token="lease-secret", expires_at="unused", token="extra",
                   endpoint="http://wrong.example")
        worker.post = Mock(side_effect=[job, None])
        worker.execute = Mock(return_value='{"answer":"done"}')
        worker.run_one()
        sent = json.loads(worker.execute.call_args.args[0])
        self.assertEqual(set(sent), {"id", "kind", "goal_id", "capability", "instruction"})
        self.assertEqual(worker.post.call_args.args[1]["result"], {"answer": "done"})

    def test_manual_worker_renews_before_receiving_an_answer(self):
        worker = runner.Worker(SimpleNamespace(mode="manual", timeout=5), "fixture")
        expiry = (datetime.now(timezone.utc) + timedelta(seconds=10)).isoformat()
        renew = Mock(return_value=expiry)
        with patch("runner.select.select", side_effect=[([], [], []), ([1], [], [])]), \
                patch("sys.stdin", io.StringIO("completed manually\n")), redirect_stdout(io.StringIO()) as out:
            self.assertEqual(worker.manual("task \x1b[31m", expiry, renew), "completed manually")
        self.assertNotIn("\x1b", out.getvalue())
        renew.assert_called_once()

    def test_specialist_blocker_is_opt_in_and_has_no_action_authority(self):
        signal = {"botarch_blocker": "Missing input"}
        job = dict(id=3, goal_id=1, kind="work", source_item_id=2, instruction="Review the local sample",
                   capability="review", lease_token="lease", expires_at="unused")
        for enabled in (False, True):
            worker = runner.Worker(SimpleNamespace(mode="json", bot=1, report_blockers=enabled), "fixture")
            worker.execute = Mock(return_value=json.dumps(signal))
            worker.post = Mock(side_effect=[job, None])
            worker.run_one()
            path, body = worker.post.call_args.args
            self.assertEqual(path, "items/3/completion")
            if enabled:
                self.assertEqual(body["outcome"], "blocked")
                self.assertEqual(body["result"], {"message": "Missing input"})
            else:
                self.assertNotIn("outcome", body)
                self.assertEqual(body["result"], signal)
        for extra in [{"action": "approve"}, {"botarch_blocker": ""}, {"botarch_blocker": "界" * 700}]:
            worker.execute.return_value = json.dumps(dict(signal, **extra))
            worker.post = Mock(side_effect=[job])
            with self.assertRaisesRegex(ValueError, "blocker message"):
                worker.run_one()
            worker.post.assert_called_once()


class OperatorTests(unittest.TestCase):
    def test_invalid_bearer_is_never_echoed_by_http_client(self):
        with self.assertRaisesRegex(ValueError, "^invalid bearer credential$"):
            botarch.Client(botarch.DEFAULT_URL, "fixture-private-token\n")

    def test_missing_poll_exits_chat_with_a_recovery_hint(self):
        client = Mock()
        client.get.side_effect = [
            dict(items=[], decisions=[], status="active", coordinator_id=1),
            dict(stalled=[], decisions=[], unmatched=[],
                 waiting=[dict(goal_id=1, item_id=2, waiting_since="earlier", capability="writing")]),
        ]
        with redirect_stdout(io.StringIO()) as out:
            botarch.chat(client, 1)
        self.assertIn("No recent poll for writing", out.getvalue())
        client.call.assert_not_called()

    def test_explicit_decision_and_detach(self):
        client = Mock()
        proposal = {"action": "delegate", "capability": "writing", "instruction": "Draft", "reason": "Intro",
                    "risk": "permission"}
        pending = dict(items=[dict(id=4, state="completed", kind="coordination", result=proposal)],
                       status="active", coordinator_id=5,
                       decisions=[dict(id=7, item_id=4, status="pending", kind="approval", reason="Needs approval")])
        for inputs, decision in [([""], None), (["yes", ""], None),
                                 (["approve"], {"action": "approve"}),
                                 (["reject try locally"], {"action": "reject", "message": "try locally"})]:
            with self.subTest(inputs=inputs):
                client.reset_mock()
                client.get.side_effect = [pending] * len(inputs) + [dict(pending, status="paused")]
                with patch("builtins.input", side_effect=inputs), redirect_stdout(io.StringIO()):
                    botarch.chat(client, 1)
                if decision:
                    client.call.assert_called_once_with("decisions/7", decision, 204)
                else:
                    client.call.assert_not_called()
