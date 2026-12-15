import contextlib
import io
import os
import runpy
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent
WRAPPER_PACKAGE = "_quality_router_weekly"


class Wrapper(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.script = self.home / "scripts" / "weekly_openrouter.py"
        self.script.parent.mkdir()
        shutil.copyfile(ROOT / self.script.name, self.script)
        self.plugin = self.home / "plugins" / "quality-router"
        self.plugin.mkdir(parents=True)
        (self.plugin / "plugin.yaml").touch()
        (self.plugin / "__init__.py").write_text("def metered_enabled(): return True\n")
        (self.plugin / "weekly.py").write_text("def main(): print('fixture ran')\n")
        self.addCleanup(self.clear_package)

    @staticmethod
    def clear_package():
        for name in list(sys.modules):
            if name == WRAPPER_PACKAGE or name.startswith(WRAPPER_PACKAGE + "."):
                sys.modules.pop(name)

    def run_script(self, *, home=None):
        home = self.home if home is None else home
        with (patch.dict(os.environ, {"HERMES_HOME": str(home)}),
              patch("hermes_constants.get_hermes_home", return_value=home),
              patch("sys.path", sys.path[:])):
            runpy.run_path(str(self.script), run_name="__main__")

    def test_runs_only_the_installed_package_from_the_script_profile(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.run_script()
        self.assertEqual(output.getvalue(), "fixture ran\n")

    def test_wrong_profile_is_rejected_before_loading_plugin(self):
        (self.plugin / "__init__.py").write_text("raise AssertionError('not reached')\n")
        with self.assertRaisesRegex(SystemExit, "profile that contains it"):
            self.run_script(home=self.home / "other-profile")

    def test_wrong_script_location_is_rejected(self):
        self.script = self.script.rename(self.home / self.script.name)
        with self.assertRaisesRegex(SystemExit, "scripts directory"):
            self.run_script()

    def test_import_exception_does_not_expose_its_contents(self):
        (self.plugin / "__init__.py").write_text("raise ValueError('sensitive fixture')\n")
        with self.assertRaisesRegex(SystemExit, "^OpenRouter check stopped: ValueError$") as raised:
            self.run_script()
        self.assertTrue(raised.exception.__suppress_context__)

    def test_run_exception_does_not_expose_its_contents(self):
        (self.plugin / "weekly.py").write_text(
            "class Stop(Exception): pass\ndef main(): raise Stop('sensitive fixture')\n"
        )
        with self.assertRaisesRegex(SystemExit, "^OpenRouter check stopped: Stop$") as raised:
            self.run_script()
        self.assertTrue(raised.exception.__suppress_context__)
