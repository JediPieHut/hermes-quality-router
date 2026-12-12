import importlib
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from test_router import load


class EvolutionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "quality-router.allow-metered").write_bytes(b"enabled\n")
        self.mod, self.f = load()
        p = patch("hermes_constants.get_hermes_home", return_value=self.root)
        p.start()
        self.addCleanup(p.stop)
        self.path = self.root / "plugin-data/quality-router/routes.json"
        self.path.parent.mkdir(parents=True)
        self.alt = "qwen/qwen4-35b-a3b"
        self.doc = {
            "v": 1,
            "checked": time.time(),
            "roles": {"bulk": self.alt, "extract": "google/gemini-4-neon"},
            "prices": {
                "deepseek/deepseek-v4.1-flash-1017": [0.30, 1.20],
                self.alt: [0.18, 0.64],
                "google/gemini-4-neon": [3, 15],
            },
        }

    def test_hot_load_and_guard(self):
        m = self.mod
        self.assertNotEqual(m._route("bulk")["model"], self.alt)
        self.path.write_text(json.dumps(self.doc))
        self.assertEqual(m._route("bulk")["model"], self.alt)
        self.assertEqual(m._route("reason")["model"], "gpt-6.2-sol")
        b = importlib.import_module(m.__name__ + ".budget")
        self.assertAlmostEqual(
            b.estimate(self.alt, 500), (4500 * 0.18 + 4096 * 0.64) / 1e6
        )
        self.f["meters"]._openrouter = lambda: {"used": 25, "limit": 25}
        self.assertIsNone(
            b.guard(
                {"model": self.alt, **self.mod._route("bulk")["request_overrides"]},
                lambda req: self.fail("overspend"),
                provider="openrouter",
                model=self.alt,
            )
        )

    def test_name_pin_and_endpoint_cap(self):
        self.path.write_text(json.dumps(self.doc))
        self.assertEqual(
            self.mod._route("bulk", named=True)["model"],
            "deepseek/deepseek-v4.1-flash-1017",
        )
        b = importlib.import_module(self.mod.__name__ + ".budget")
        self.f["meters"]._openrouter = lambda: {"used": 2, "limit": 25}
        body = b.guard(
            {"model": self.alt, **self.mod._route("bulk")["request_overrides"]}, lambda req: req, provider="openrouter", model=self.alt
        )
        self.assertEqual(body["extra_body"]["provider"]["max_price"]["prompt"], 0.18)

    def test_lost_snapshot_does_not_remove_guard_on_dispatched_model(self):
        self.path.write_text(json.dumps(self.doc))
        self.assertEqual(self.mod._route("bulk")["model"],self.alt)
        req = {"model": self.alt, **self.mod._route("bulk")["request_overrides"]}
        self.path.unlink()
        guard = importlib.import_module(self.mod.__name__ + ".budget").guard
        self.assertIsNone(guard(req, lambda body: self.fail("unguarded dispatch"),
                                provider="openrouter", model=self.alt))

    def test_invalid_falls_back_to_subscription(self):
        for model in [
            "../../error",
            "https://foo",
            "anthropic/claude",
            "openai/gpt",
            "x/y:free",
            None,
        ]:
            self.doc["roles"]["bulk"] = model
            self.path.write_text(json.dumps(self.doc))
            self.assertEqual(self.mod._route("bulk")["provider"], "openai-codex")
        self.path.write_text("{")
        self.assertEqual(self.mod._route("bulk")["provider"], "openai-codex")

    def test_deny_unpriced_stale_or_over_ceiling(self):
        for rates in [[1, 10], [-1, 0.1], [0.2, float("nan")], None]:
            self.doc["prices"][self.alt] = rates
            self.path.write_text(json.dumps(self.doc))
            self.assertEqual(self.mod._route("bulk")["label"], "reason")
        self.doc["prices"][self.alt] = [0.1, 0.5]
        self.doc["checked"] = time.time() - 16 * 86400
        self.path.write_text(json.dumps(self.doc))
        self.assertEqual(self.mod._route("bulk")["label"], "reason")
