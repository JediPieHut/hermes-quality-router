"""Tests for the per-inference OpenRouter guard. No network: meters._openrouter is faked."""

import importlib.util
import os
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent
PKG = "quality_budget_under_test"
FLASH, NEON = "deepseek/deepseek-v4.1-flash-1017", "google/gemini-4-neon"


def load():
    for name in [n for n in sys.modules if n == PKG or n.startswith(PKG + ".")]:
        del sys.modules[name]
    spec = importlib.util.spec_from_file_location(PKG, ROOT / "__init__.py", submodule_search_locations=[str(ROOT)])
    pkg = importlib.util.module_from_spec(spec)
    sys.modules[PKG] = pkg
    meters = type(sys)("meters")
    meters.reading = {"used": 1.0, "limit": 25}
    meters.calls = 0

    def _openrouter():
        meters.calls += 1
        if isinstance(meters.reading, Exception):
            raise meters.reading
        return meters.reading
    meters._openrouter = _openrouter
    sys.modules[f"{PKG}.meters"] = meters
    pkg.meters = meters
    budget_spec = importlib.util.spec_from_file_location(f"{PKG}.budget", ROOT / "budget.py")
    budget = importlib.util.module_from_spec(budget_spec)
    sys.modules[f"{PKG}.budget"] = budget
    budget_spec.loader.exec_module(budget)
    return budget, meters


class BudgetTests(unittest.TestCase):
    def setUp(self):
        self.budget, self.meters = load()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.marker = self.dir / "quality-router.allow-metered"
        self.marker.write_bytes(b"enabled\n")
        p = patch("hermes_constants.get_hermes_home", return_value=self.dir)
        p.start()
        self.addCleanup(p.stop)
        self.budget._dir = lambda: self.dir
        evolution = sys.modules[f"{PKG}.evolution"]
        p = patch.object(evolution, "directory", return_value=self.dir)
        p.start()
        self.addCleanup(p.stop)
        self.sent = []

    def call(self, request=None, provider="openrouter", model=FLASH):
        def nxt(req):
            self.sent.append(req)
            return "RESPONSE"
        request = request or {"model": model, "messages": [{"role": "user", "content": "hi"}]}
        if provider == "openrouter" and model in (FLASH, NEON):
            request = dict(request, _quality_router_worker=model)
        return self.budget.guard(request=request, next_call=nxt, provider=provider, model=model)

    def reservations(self):
        return [p for p in self.dir.rglob("*") if p.is_file() and p.suffix in (".res", ".unsettled")]

    def test_unrelated_calls_to_the_same_model_are_untouched(self):
        for enabled in (True, False):
            if not enabled:
                self.marker.unlink()
            for model in (FLASH, NEON):
                req = {"model": model, "messages": [], "max_tokens": 8000}
                result = self.budget.guard(req, lambda body: body, provider="openrouter", model=model)
                self.assertIs(result, req)
                self.assertEqual(self.meters.calls, 0)

    def test_route_tag_is_removed_before_inference(self):
        self.assertEqual(self.call(), "RESPONSE")
        self.assertNotIn("_quality_router_worker", self.sent[0])
        self.assertEqual(self.meters.calls, 1)

    def test_pass_through_and_no_retry(self):
        self.assertEqual(self.call(), "RESPONSE")
        self.assertEqual(len(self.sent), 1)  # next_call used once only
        self.assertEqual(len(self.reservations()), 1)

    def test_missing_opt_in_blocks_priced_model_before_meter(self):
        self.marker.unlink()
        self.assertIsNone(self.call())
        self.assertEqual(self.meters.calls, 0)
        self.assertEqual(self.sent, [])

    def test_veto_before_dispatch_does_not_keep_an_unsettled_hold(self):
        b = self.budget
        with patch.object(b, "metered_enabled", side_effect=[True, False]):
            self.assertIsNone(self.call())
        self.assertEqual(self.sent, [])
        self.assertEqual(self.reservations(), [])

    def test_other_flows_untouched(self):
        for provider, model in (("openai-codex", "gpt-6.2-sol"), ("openrouter", "other/model")):
            self.meters.calls = 0
            req = {"model": model, "max_tokens": 99999, "messages": []}
            self.assertEqual(self.call(req, provider, model), "RESPONSE")
            self.assertIs(self.sent[-1], req)
            self.assertEqual(self.meters.calls, 0)

    def test_output_bound_and_original_untouched(self):
        req = {"model": FLASH, "max_tokens": 99999, "messages": []}
        self.call(req)
        self.assertEqual(self.sent[0]["max_tokens"], 4096)
        self.assertEqual(req["max_tokens"], 99999)
        self.call({"model": FLASH, "messages": []})
        self.assertEqual(self.sent[1]["max_tokens"], 4096)
        self.call({"model": FLASH, "input": [], "max_output_tokens": 10})
        self.assertEqual(self.sent[2]["max_output_tokens"], 10)
        self.call({"model": FLASH, "input": []})
        self.assertEqual(self.sent[3]["max_output_tokens"], 4096)

    def test_fresh_reading_each_request(self):
        self.call(); self.call()
        self.assertEqual(self.meters.calls, 2)

    def test_declines_by_returning_none(self):
        for reading in ({"used": 0, "limit": 0}, {"used": None, "limit": 25}, {"used": 24.9999, "limit": 25}, {"used": 1, "limit": 1.0},
                        RuntimeError("down"), None, "junk"):
            self.meters.reading = reading
            self.assertIsNone(self.call(model=NEON), reading)
        self.assertEqual(self.sent, [])

    def test_nonfinite_usage_or_limit_declines(self):
        for field in ("used", "limit"):
            for bad in (float("nan"), float("inf"), -float("inf")):
                with self.subTest(field=field, bad=bad):
                    self.meters.reading = dict({"used": 1, "limit": 25}, **{field: bad})
                    self.assertIsNone(self.call())
        self.assertEqual(self.sent, [])

    def test_invalid_reservation_cannot_create_headroom(self):
        b = self.budget
        for cost in (-3, float("nan"), float("inf"), True):
            with self.subTest(cost=cost):
                self.assertIsNone(b.reserve(cost))
        (self.dir / "bad.res").write_text("-3")
        self.assertIsNone(b.reserve(1, used=25))

    def test_tagged_worker_with_disappeared_stock_price_declines(self):
        # An unusable routes report suppresses price discovery for the already-tagged worker.
        (self.dir / "routes.json").write_text("{}")
        req = {"model": FLASH, "messages": [], "_quality_router_worker": FLASH}
        self.assertIsNone(self.budget.guard(req, lambda body: body, provider="openrouter", model=FLASH))
        self.assertEqual(self.meters.calls, 0)

    def test_limit_never_above_25(self):
        self.meters.reading = {"used": 24.99, "limit": 1000}
        self.assertIsNone(self.call(model=NEON))

    def test_costs(self):
        b = self.budget
        self.assertAlmostEqual(b.estimate(NEON, 1000), (1000 + 4000) * 3 / 1e6 + 4096 * 15 / 1e6)
        self.assertAlmostEqual(b.estimate(FLASH, 1000), 5000 * 0.30 / 1e6 + 4096 * 1.2 / 1e6)

    def test_oversize_input_rejected(self):
        big = {"model": NEON, "messages": [{"role": "user", "content": "x" * 400_000}]}
        self.assertIsNone(self.call(big, model=NEON))
        self.assertEqual(self.sent, [])

    def test_utf8_bytes_count(self):
        ascii_cost = self.budget.cost_of({"model": NEON, "m": "a" * 100})
        utf_cost = self.budget.cost_of({"model": NEON, "m": "é" * 100})
        self.assertGreater(utf_cost, ascii_cost)

    def test_inflight_reservations_count(self):
        self.meters.reading = {"used": 0.0, "limit": 25}
        hold = self.budget.reserve(24.95)
        self.assertIsNotNone(hold)
        self.assertIsNone(self.call(model=NEON))
        self.budget.release(hold)
        self.assertIsNone(self.call(model=NEON))

    def test_concurrent_calls_cannot_overspend(self):
        self.meters.reading = {"used": 0.0, "limit": 25}
        holds = []
        def worker():
            h = self.budget.reserve(4.0)
            if h:
                holds.append(h)
        ts = [threading.Thread(target=worker) for _ in range(12)]
        [t.start() for t in ts]; [t.join() for t in ts]
        self.assertEqual(len(holds), 6)  # 6 * 4 = 24 <= 25

    def test_concurrent_guard_admits_only_one_worker_under_stale_usage(self):
        self.meters.reading = {"used": 24.9, "limit": 25}
        start = threading.Barrier(2, timeout=5)

        def run():
            start.wait()
            return self.call(model=NEON)

        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = [pool.submit(run) for _ in range(2)]
            self.assertCountEqual([job.result(timeout=5) for job in jobs], ["RESPONSE", None])
        self.assertIsNone(self.call(model=NEON))
        self.assertEqual(len(self.sent), 1)

    def test_downstream_error_propagates_and_keeps_hold(self):
        def boom(req):
            raise ValueError("provider")
        with self.assertRaises(ValueError):
            self.budget.guard(request={"model": FLASH, "messages": [], "_quality_router_worker": FLASH}, next_call=boom,
                              provider="openrouter", model=FLASH)
        self.assertEqual(len(self.reservations()), 1)

    def test_stale_usage_cannot_readmit_just_finished_spend(self):
        self.meters.reading = {"used": 24.9, "limit": 25}
        self.assertEqual(self.call(model=NEON), "RESPONSE")
        self.assertIsNone(self.call(model=NEON))
        self.assertEqual(len(self.sent), 1)

    def test_lag_window_starts_at_completion_not_admission(self):
        b = self.budget
        clock = SimpleNamespace(now=100_000.0)
        with patch.object(b, "time", SimpleNamespace(time=lambda: clock.now)):
            h = b.reserve(24.9)
            clock.now += b.TTL + 1
            os.utime(h, (1, 1))
            self.assertIsNone(b.reserve(1.0), "active hold must not expire mid-execution")
            b.release(h)
            clock.now += b.TTL - 1
            self.assertIsNone(b.reserve(1.0))
            clock.now += 2
            self.assertIsNotNone(b.reserve(1.0))
            self.assertEqual(len(self.reservations()), 1)

    def test_read_started_within_lag_window_cannot_expire_hold(self):
        b = self.budget
        clock = SimpleNamespace(now=100_000.0)
        self.meters.reading = {"used": 24.9, "limit": 25}
        with patch.object(b, "time", SimpleNamespace(time=lambda: clock.now)):
            self.assertEqual(self.call(model=NEON), "RESPONSE")
            clock.now += b.TTL - 1

            def slow_read():
                clock.now += 2
                return self.meters.reading

            with patch.object(self.meters, "_openrouter", side_effect=slow_read):
                self.assertIsNone(self.call(model=NEON))
            self.meters.reading = {"used": 24.97, "limit": 25}
            self.assertIsNone(self.call(model=NEON))
            self.assertEqual(self.reservations(), [])

    def test_reserve_fails_closed_on_bad_dir(self):
        self.budget._dir = lambda: (_ for _ in ()).throw(OSError("nope"))
        self.assertIsNone(self.budget.reserve(0.01))
        self.assertIsNone(self.call())


if __name__ == "__main__":
    unittest.main()
