"""Team settings must be explicit and local by default."""
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import botarch
import team


class TeamConfig(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "team.toml"
        self.config = """[[bots]]
name = "reader"
mode = "webhook"
capabilities = ["research"]
endpoint = "http://127.0.0.1:9090/work"
"""

    def load(self, config, allow_remote=False):
        self.path.write_text(config, encoding="utf-8")
        return team.load_team(self.path, allow_remote)

    def test_no_inline_secrets_or_surprise_configuration(self):
        for extra in ['key_env = "BOTARCH_ADMIN_TOKEN"', 'token = "plaintext"', 'backoff = 0',
                      'executable = "/bin/cat"', 'timeout = true', 'key_env = "HOME"',
                      'report_blockers = "true"', self.config]:
            with self.subTest(extra=extra):
                with self.assertRaises(ValueError):
                    self.load(self.config + extra)
        with self.assertRaises(ValueError):
            self.load(self.config.replace("reader", "../worker"))

    def test_remote_https_is_explicit(self):
        config = self.config.replace("http://127.0.0.1:9090", "https://model.example")
        with self.assertRaises(ValueError):
            self.load(config)
        parsed = self.load(config + 'key_env = "BOTARCH_ADAPTER_RESEARCH"', True)["reader"]
        self.assertIn("--allow-remote", parsed.options)
        self.assertEqual(parsed.key_env, "BOTARCH_ADAPTER_RESEARCH")

    def test_offline_validation_never_uses_keys_services_or_executors(self):
        config = """[adapters.remote]
mode = "webhook"
endpoint = "https://example.invalid/synthetic-path"
key_env = "BOTARCH_ADAPTER_READER"
[[bots]]
name = "reader"
adapter = "remote"
capabilities = ["research"]
cost_units = 4
[[bots]]
name = "reviewer"
adapter = "remote"
capabilities = ["review"]
"""
        with self.assertRaises(ValueError):
            self.load(config)
        members = self.load(config, True)
        self.assertEqual(members["reader"].options, members["reviewer"].options)
        args = ["team.py", "validate", str(self.path), "--allow-remote", "--json"]
        with patch.object(sys, "argv", args), patch.object(team, "prepare") as prepare, \
                patch.object(team, "supervise") as supervise, patch.dict(os.environ,
                BOTARCH_ADAPTER_READER="fixture-key"), redirect_stdout(io.StringIO()) as out:
            self.assertEqual(team.main(), 0)
        prepare.assert_not_called()
        supervise.assert_not_called()
        self.assertNotIn("fixture-key", out.getvalue())
        self.assertNotIn("synthetic-path", out.getvalue())
        reader, reviewer = json.loads(out.getvalue())
        self.assertTrue(reader["remote"] and reader["requires_key"])
        self.assertEqual(reader["cost_units"], 4)
        self.assertIsNone(reviewer["cost_units"])
        for bad in [config.replace("adapter = \"remote\"", "adapter = \"other\""),
                    config.replace("cost_units = 4", "mode = \"json\""),
                    config.replace("[adapters.remote]", "[adapters.remote]\ncost_units = 4"),
                    config.replace("cost_units = 4", "cost_units = true"),
                    config.replace("cost_units = 4", "cost_units = -1"),
                    config.replace("cost_units = 4", "cost_units = 2147483648")]:
            with self.assertRaises(ValueError):
                self.load(bad, True)

    def test_catalog_requires_no_team_or_identity(self):
        with patch.object(sys, "argv", ["team.py", "catalog", "--json"]), \
                patch.object(team, "load_team") as load, redirect_stdout(io.StringIO()) as out:
            self.assertEqual(team.main(), 0)
        load.assert_not_called()
        self.assertEqual(json.loads(out.getvalue()), team.MODES)

    def test_never_forward_peer_credentials_as_adapter_tokens(self):
        members = self.load(self.config + 'key_env = "BOTARCH_ADAPTER_READER"\n' +
                            self.config.replace("reader", "reviewer"))
        state = self.path.parent
        for name in members:
            (state / (name + ".bot.json")).touch()
        me = [dict(id=n, name=name, capabilities=["research"]) for n, name in enumerate(members, 1)]
        identities = [(row["id"], botarch.DEFAULT_URL, "local-" + row["name"]) for row in me]
        for credential in ("local-reader", "local-reviewer", "admin-token"):
            with patch.object(team, "identity", side_effect=identities), \
                    patch.object(botarch.Client, "get", side_effect=me), \
                    patch.dict(os.environ, BOTARCH_ADMIN_TOKEN="admin-token", BOTARCH_ADAPTER_READER=credential):
                with self.assertRaisesRegex(ValueError, "dedicated BOTARCH_ADAPTER_READER"):
                    team.prepare(members, state, botarch.DEFAULT_URL, False)

    def test_resolve_executable_relative_to_toml(self):
        fixture = self.path.with_name("sample")
        fixture.touch(mode=0o700)
        config = self.config.replace('mode = "webhook"', 'mode = "json"').replace(
            'endpoint = "http://127.0.0.1:9090/work"', 'executable = "sample"')
        self.assertIn(str(fixture.resolve()), self.load(config)["reader"].options)

    def test_auto_coordinator_does_not_guess_between_bots(self):
        client = Mock()
        for count in (0, 1, 2):
            client.get.return_value = [
                dict(id=1, status="ready", authenticated=False, capabilities=["coordinate"]),
                dict(id=2, status="offline", authenticated=True, capabilities=["coordinate"]),
                dict(id=3, status="ready", authenticated=True, capabilities=["research"]),
                *[dict(id=4+i, status="ready", authenticated=True, capabilities=["coordinate"]) for i in range(count)]
            ]
            if count == 1:
                self.assertEqual(botarch.coordinator_id(client, "auto"), 4)
            else:
                with self.assertRaises(ValueError):
                    botarch.coordinator_id(client, "auto")
        with self.assertRaises(ValueError):
            botarch.coordinator_id(client, "0")

    def test_backup_is_an_explicit_separate_identity(self):
        client = Mock()
        args = botarch.parser()
        for options in [["--backup", "2"], ["--lead", "1", "--backup", "1"]]:
            with self.assertRaises(ValueError):
                botarch.run(client, args.parse_args(["goal", "example", *options]))
        client.call.assert_not_called()
        botarch.run(client, args.parse_args(["goal", "example", "--lead", "1"]))
        self.assertNotIn("backup_coordinator_id", client.call.call_args.args[1])
        botarch.run(client, args.parse_args(["goal", "example", "--lead", "1", "--backup", "2"]))
        self.assertEqual(client.call.call_args.args[1]["backup_coordinator_id"], 2)
