"""Team settings must be explicit and local by default."""
import os
import sys
import tempfile
import unittest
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
