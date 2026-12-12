"""Exercise the setup CLI against an isolated profile and a fake Hermes CLI."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import setup_quality_router as setup


class SetupTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.installed = self.home / "plugins" / "quality-router"
        self.installed.mkdir(parents=True)
        (self.installed / "plugin.yaml").write_text("name: quality-router\n")
        self.config = self.home / "config.yaml"
        self.config.write_text("untouched fixture\n")
        self.calls = []
        self.backend = "default"

    def cli(self, argv, **_):
        args = argv[1:]
        self.calls.append(args)
        if args == ["config", "path"]:
            out = str(self.config)
        elif args == ["config", "get", "plugins.enabled", "--json"]:
            out = json.dumps(["quality-router"])
        elif args == ["config", "get", "delegation.backend", "--json"]:
            out = json.dumps(self.backend)
        elif args == ["config", "set", "delegation.backend", "quality"]:
            out = ""
            self.backend = "quality"
        else:
            self.fail(f"Unexpected command: {args}")
        return subprocess.CompletedProcess(argv, 0, stdout=out + "\n", stderr="")

    def run_setup(self, *args):
        with patch.object(setup.subprocess, "run", side_effect=self.cli):
            return setup.main(list(args))

    def test_explicit_copies_and_backend_keep_other_files(self):
        self.assertEqual(self.run_setup("--enable-backend", "--copy-desktop", "--copy-weekly"), 0)
        self.assertEqual(self.calls.count(["config", "get", "delegation.backend", "--json"]), 2)
        self.assertEqual((self.home / "desktop-plugins/quality-router/plugin.js").read_bytes(), (setup.ROOT / "desktop/plugin.js").read_bytes())
        self.assertEqual((self.home / "scripts/weekly_openrouter.py").read_bytes(), (setup.ROOT / "weekly_openrouter.py").read_bytes())
        self.assertEqual(self.config.read_text(), "untouched fixture\n")
        self.assertFalse((self.home / "quality-router.allow-metered").exists())

    def test_refuses_to_replace_other_backend(self):
        self.backend = "other"
        self.assertEqual(self.run_setup("--enable-backend", "--copy-weekly"), 1)
        self.assertFalse((self.home / "scripts").exists())
        self.assertFalse(any(args[:2] == ["config", "set"] for args in self.calls))

    def test_copies_do_not_overwrite_existing_files(self):
        target = self.home / "scripts/weekly_openrouter.py"
        target.parent.mkdir()
        target.write_text("already here\n")
        self.assertEqual(self.run_setup("--copy-weekly", "--enable-backend"), 1)
        self.assertEqual(target.read_text(), "already here\n")
        self.assertEqual(self.backend, "default")

    def test_no_flags_do_not_call_hermes(self):
        self.assertEqual(self.run_setup(), 0)
        self.assertEqual(self.calls, [])

    def test_cli_help_executes_without_hermes(self):
        result = subprocess.run([sys.executable, str(setup.ROOT / "setup_quality_router.py"), "--help"], capture_output=True, text=True, check=True)
        self.assertIn("--copy-weekly", result.stdout)
