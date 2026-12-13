import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import local_state


@unittest.skipUnless(os.name == "posix", "workspace requires POSIX file permissions")
class RetainedStateTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "private"
        self.project = Path(directory.name) / "project"
        self.project.mkdir(mode=0o700)

    def create(self):
        with patch.object(local_state, "volume_label", side_effect=lambda name: name):
            name = local_state.prepare(self.path, str(self.project))
        local_state.write(self.path / "port", "8111")
        local_state.write(self.path / "ready", name)
        return name

    def test_reopen_preserves_credentials_and_checks_project(self):
        name = self.create()
        admin = local_state.read(self.path / "admin")
        with patch.object(local_state, "volume_label", return_value=name), \
                patch.object(local_state.subprocess, "run") as create:
            self.assertEqual(local_state.prepare(self.path, str(self.project)), name)
            self.assertEqual(admin, local_state.read(self.path / "admin"))
            self.assertEqual((self.path / ".gitignore").read_text(), "*\n")
            with self.assertRaisesRegex(ValueError, "another project"):
                local_state.prepare(self.path, "")
            create.assert_not_called()

    def test_missing_volume_never_replaced_with_an_empty_database(self):
        self.create()
        for value in (None, "different"):
            with patch.object(local_state, "volume_label", return_value=value), \
                    patch.object(local_state.subprocess, "run") as create:
                with self.assertRaisesRegex(ValueError, "volume unavailable"):
                    local_state.prepare(self.path, str(self.project))
                create.assert_not_called()

    def test_reject_unsafe_or_foreign_storage(self):
        with self.assertRaisesRegex(ValueError, "in use"):
            local_state.prepare(self.project, "")
        self.create()
        (self.path / "admin").chmod(0o644)
        with self.assertRaisesRegex(ValueError, "private file"):
            local_state.prepare(self.path, str(self.project))

    def custom(self):
        path = self.project / "trusted team.toml"
        path.write_text("""[[bots]]
name = "lead"
capabilities = ["coordinate"]
mode = "planner"

[[bots]]
name = "reader"
capabilities = ["research"]
mode = "webhook"
endpoint = "http://127.0.0.1:8100/work"
key_env = "BOTARCH_ADAPTER_READER"
""", encoding="utf-8")
        return path

    def test_team_checks_keys_and_remote_opt_in_before_provisioning(self):
        path = self.custom()
        with patch.object(local_state, "volume_label") as lookup, patch.dict(os.environ, clear=True):
            with self.assertRaisesRegex(ValueError, "BOTARCH_ADAPTER_READER"):
                local_state.prepare(self.path, "--team", path)
            os.environ["BOTARCH_ADAPTER_READER"] = "fixture"
            os.environ["BOTARCH_ADMIN_TOKEN"] = "fixture"
            with self.assertRaisesRegex(ValueError, "BOTARCH_ADAPTER_READER"):
                local_state.prepare(self.path, "--team", path)
            del os.environ["BOTARCH_ADMIN_TOKEN"]
            path.write_text(path.read_text().replace("http://127.0.0.1:8100", "https://example.invalid"))
            with self.assertRaises(ValueError):
                local_state.prepare(self.path, "--team", path)
            self.assertEqual(local_state.prepare(None, "--team", path, allow_remote=True), "")
            lookup.assert_not_called()
            self.assertFalse(self.path.exists())

    def test_custom_workspace_preserves_origin_and_rejects_shared_credentials(self):
        path = self.custom()
        with patch.object(local_state, "volume_label", side_effect=lambda name: name), \
                patch.dict(os.environ, BOTARCH_ADAPTER_READER="adapter-only-fixture"):
            volume = local_state.prepare(self.path, "--team", path)
            local_state.write(self.path / "port", "8101")
            local_state.write(self.path / "ready", volume)
            self.assertNotIn("adapter-only-fixture", (self.path / "workspace.json").read_text())
            os.environ["BOTARCH_ADAPTER_READER"] = "rotated"
            self.assertEqual(local_state.prepare(self.path, "--team", path), volume)
            other = path.with_name("other.toml")
            other.write_bytes(path.read_bytes())
            with self.assertRaisesRegex(ValueError, "another project"):
                local_state.prepare(self.path, "--team", other)
            with self.assertRaisesRegex(ValueError, "another project"):
                local_state.prepare(self.path, "--personal")
            for filename in ("admin", "password"):
                os.environ["BOTARCH_ADAPTER_READER"] = local_state.read(self.path / filename)
                with self.assertRaisesRegex(ValueError, "BOTARCH_ADAPTER_READER"):
                    local_state.prepare(self.path, "--team", path)
