"""Checks that every part of Babu loads, and the settings that differ between the Mac and Docker."""
import importlib
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

from instagram.modes import MODES
from instagram.modes.tools import sites_profile
from instagram.modes.tools.sites_profile import browser_args, sign_in_issue

ROOT = Path(__file__).resolve().parents[1]


class Imports(unittest.TestCase):
    def test_every_module_imports(self):
        modules = ["main"] + [".".join(path.relative_to(ROOT).with_suffix("").parts)
                              for path in (ROOT / "instagram").rglob("*.py") if path.name != "__init__.py"]
        for name in modules:
            with self.subTest(module=name):
                importlib.import_module(name)

    def test_modes_menu(self):
        self.assertEqual([mode.name for mode in MODES], ["Idle", "Persistance"])
        for mode in MODES:
            self.assertTrue(callable(getattr(mode, "run", None)))


class Browser(unittest.TestCase):
    def test_sandbox_stays_on_for_a_normal_user(self):
        with mock.patch.object(sys, "platform", "darwin"):
            self.assertNotIn("--no-sandbox", browser_args("/tmp/p"))
        with mock.patch.object(sys, "platform", "linux"), mock.patch.object(sites_profile.os, "geteuid",
                                                                              return_value=1000, create=True):
            self.assertNotIn("--no-sandbox", browser_args("/tmp/p"))

    def test_sandbox_off_only_for_root_on_linux(self):
        # Docker runs Babu as root, where Chromium refuses to start with its sandbox.
        with mock.patch.object(sys, "platform", "linux"), mock.patch.object(sites_profile.os, "geteuid",
                                                                              return_value=0, create=True):
            self.assertIn("--no-sandbox", browser_args("/tmp/p"))


class SignInMessages(unittest.TestCase):
    def test_messages_explain_the_problem(self):
        self.assertIn("Google showed its sign-in form",
                      sign_in_issue("", "", "", "Google showed its sign-in form"))
        self.assertIn("Chromium profile menu", sign_in_issue("a@x.com", "", ""))
        self.assertIn("different accounts", sign_in_issue("a@x.com", "b@x.com", ""))
        self.assertIn("different Google account", sign_in_issue("a@x.com", "a@x.com", "b@x.com"))
        self.assertEqual(sign_in_issue("a@x.com", "a@x.com", "a@x.com"), "")


class ProjectFiles(unittest.TestCase):
    def test_private_folders_stay_out_of_git_and_docker(self):
        for name in (".gitignore", ".dockerignore"):
            ignored = (ROOT / name).read_text()
            for folder in ("bot-profile", "sites-profile"):
                with self.subTest(file=name, folder=folder):
                    self.assertIn(folder, ignored)

    def test_commands_file_is_json(self):
        self.assertIn("commands", json.loads((ROOT / "commands.json").read_text()))

    def test_start_script_runs_babu(self):
        script = (ROOT / "start.sh").read_text()
        self.assertIn("exec python main.py", script)
        self.assertIn("-localhost", script)  # The viewer has no password, so keep VNC private.


if __name__ == "__main__":
    unittest.main()
