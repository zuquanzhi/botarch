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
