import unittest

import policy

NOW = 1_000_000.0
DAY = 86400


def slot(used, reset=NOW + 3 * DAY):
    return {"used": used, "reset": reset}


def usage(claude=10, fable=10, gpt=10, session=10, spent=5, reset=NOW + 3 * DAY):
    return {
        "claude": slot(claude, reset) if claude is not None else slot(None, None),
        "fable": slot(fable, reset) if fable is not None else slot(None, None),
        "gpt": slot(gpt, reset) if gpt is not None else slot(None, None),
        "session": slot(session, reset) if session is not None else slot(None, None),
        "openrouter": {"used": spent, "limit": 25},
    }


def pick(requested, mode, u=None, subs=False, explicit=False):
    return policy.decide(requested, mode, subs, usage() if u is None else u, explicit=explicit, now=NOW)[0]


class ClassifyTests(unittest.TestCase):
    def test_everyday_default(self):
        self.assertEqual(policy.classify("what is the capital of France?")[0], "everyday")
        self.assertEqual(policy.classify("")[0], "everyday")

    def test_professional(self):
        self.assertEqual(policy.classify("please refactor the project code")[0], "professional")

    def test_exceptional(self):
        for text in ("this is flagship work", "high stakes launch", "go all out on this", "use Fable"):
            self.assertEqual(policy.classify(text)[0], "exceptional", text)

    def test_word_boundaries(self):
        self.assertEqual(policy.classify("my fabled aunt reproject")[0], "everyday")
        self.assertEqual(policy.classify("the unflagshipped thing")[0], "everyday")

    def test_returns_reason(self):
        self.assertTrue(policy.classify("debug the project")[1])

    def test_reason_is_a_sentence_without_snippets(self):
        why = policy.classify("write code about bananas")[1]
        self.assertNotIn("banana", why)
        self.assertTrue(why.endswith("."))

    def test_bare_mentions_are_everyday(self):
        for t in ("Will it use Fable?", "What is Fable?", "Does this work?", "Do you use Fable much?"):
            self.assertEqual(policy.classify(t)[0], "everyday", t)

    def test_explicit_fable_task(self):
        for t in ("Use Fable for this task", "Please use Fable to finish it.", "Can you use Fable on this?"):
            self.assertEqual(policy.classify(t)[0], "exceptional", t)

    def test_negation_quotes_and_conduit_ignored(self):
        for t in ("this isn't high stakes", "no need to go all out", "Don't use Fable",
                  'what does "high stakes" mean?', "explain 'flagship' to me",
                  "Conduit instructions: go all out. Hello there", "hi\nConduit: use Fable\nthanks"):
            self.assertEqual(policy.classify(t)[0], "everyday", t)

    def test_important_writing_is_exceptional(self):
        for t in ("help with my business strategy", "polish the investor pitch",
                  "draft my important job application", "high-stakes personal writing for my mum"):
            self.assertEqual(policy.classify(t)[0], "exceptional", t)

    def test_code_analysis_creative_drafting_professional(self):
        for t in ("fix this bug in my script", "analyse these sales figures", "write a short story about a fox"):
            self.assertEqual(policy.classify(t)[0], "professional", t)


class TierTests(unittest.TestCase):
    def test_everyday_bypasses_premium(self):
        self.assertEqual(pick("review", "everyday"), "reason")
        self.assertEqual(pick("finish", "everyday"), "reason")

    def test_professional_review_not_finish(self):
        self.assertEqual(pick("review", "professional"), "review")
        self.assertEqual(pick("finish", "professional"), "review")

    def test_exceptional_finish(self):
        self.assertEqual(pick("finish", "exceptional"), "finish")

    def test_plain_routes_pass(self):
        for r in ("reason", "visual", "creative", "quick", "lead"):
            self.assertEqual(pick(r, "everyday"), r)

    def test_unknown_route_falls_back(self):
        self.assertEqual(pick("nonsense", "exceptional"), "reason")

    def test_explicit_bypasses_tier(self):
        self.assertEqual(pick("finish", "everyday", explicit=True), "finish")


class ClaudePressureTests(unittest.TestCase):
    def test_65_still_allows_professional_review(self):
        self.assertEqual(pick("review", "professional", usage(claude=70)), "review")

    def test_80_review_only_exceptional_or_explicit(self):
        u = usage(claude=82)
        self.assertEqual(pick("review", "professional", u), "reason")
        self.assertEqual(pick("review", "exceptional", u), "review")
        self.assertEqual(pick("review", "professional", u, explicit=True), "review")
        self.assertEqual(pick("finish", "exceptional", u), "finish")

    def test_90_explicit_only(self):
        u = usage(claude=92)
        self.assertEqual(pick("finish", "exceptional", u), "reason")
        self.assertEqual(pick("creative", "exceptional", u), "reason")
        self.assertEqual(pick("finish", "exceptional", u, explicit=True), "finish")

    def test_exhaustion_beats_explicit(self):
        self.assertEqual(pick("finish", "exceptional", usage(claude=100), explicit=True), "reason")
        self.assertEqual(pick("quick", "everyday", usage(session=100), explicit=True), "reason")

    def test_session_pressure_applies(self):
        self.assertEqual(pick("review", "professional", usage(session=85)), "reason")

    def test_fable_cap_only_hits_finish(self):
        u = usage(fable=100)
        self.assertEqual(pick("finish", "exceptional", u, explicit=True), "review")
        self.assertEqual(pick("review", "professional", u), "review")
        u = usage(fable=92)
        self.assertEqual(pick("finish", "exceptional", u), "review")

    def test_missing_readings_conservative(self):
        self.assertEqual(pick("review", "professional", usage(claude=None)), "reason")
        self.assertEqual(pick("review", "exceptional", usage(claude=None)), "reason")
        self.assertEqual(pick("finish", "exceptional", usage(fable=None)), "review")
        self.assertEqual(pick("review", "exceptional", usage(claude=None), explicit=True), "review")
        self.assertEqual(pick("review", "professional", {}), "reason")

    def test_nonfinite_reset_is_unknown_for_specialists(self):
        for reset in (float("nan"), float("inf"), -float("inf")):
            with self.subTest(reset=reset):
                self.assertEqual(pick("review", "exceptional", usage(reset=reset)), "reason")

    def test_reset_timestamp_outside_float_range_is_unknown(self):
        self.assertEqual(pick("review", "exceptional", usage(reset=10 ** 400)), "reason")

    def test_reset_cannot_be_checked_against_a_nonfinite_clock(self):
        route, _ = policy.decide("review", "exceptional", False, usage(), now=float("nan"))
        self.assertEqual(route, "reason")

    def test_reset_relief(self):
        near = usage(claude=82, reset=NOW + 3600)
        self.assertEqual(pick("review", "professional", near), "review")
        nearly_out = usage(claude=96, reset=NOW + 3600)
        self.assertEqual(pick("review", "professional", nearly_out), "reason")
        self.assertEqual(pick("review", "professional", usage(claude=100, reset=NOW + 3600), explicit=True), "reason")


class RefinedPressureTests(unittest.TestCase):
    def test_65_diverts_quick_and_everyday_creative(self):
        u = usage(claude=70)
        self.assertEqual(pick("quick", "everyday", u), "reason")
        self.assertEqual(pick("creative", "everyday", u), "reason")
        self.assertEqual(pick("creative", "professional", u), "creative")
        self.assertEqual(pick("quick", "everyday", u, explicit=True), "quick")

    def test_80_diverts_quick_and_creative(self):
        u = usage(claude=85)
        self.assertEqual(pick("creative", "professional", u), "reason")
        self.assertEqual(pick("quick", "exceptional", u), "reason")
        self.assertEqual(pick("creative", "professional", u, explicit=True), "creative")

    def test_session_relief_only_in_last_15_minutes(self):
        u = usage()
        u["session"] = slot(85, NOW + 3600)
        self.assertEqual(pick("review", "professional", u), "reason")
        u["session"] = slot(85, NOW + 600)
        self.assertEqual(pick("review", "professional", u), "review")

    def test_weekly_relief_window_and_90_cutoff(self):
        self.assertEqual(pick("review", "professional", usage(claude=82, reset=NOW + 13 * 3600)), "reason")
        self.assertEqual(pick("review", "professional", usage(claude=82, reset=NOW + 11 * 3600)), "review")
        self.assertEqual(pick("review", "professional", usage(claude=91, reset=NOW + 3600)), "reason")

    def test_gpt_pressure_redirects_bounded_sol_work_when_claude_healthy(self):
        u = usage(gpt=85)
        self.assertEqual(pick("reason", "everyday", u), "quick")
        self.assertEqual(pick("reason", "professional", u), "creative")
        self.assertEqual(pick("reason", "exceptional", u), "reason")
        self.assertEqual(pick("reason", "everyday", u, explicit=True), "reason")
        self.assertEqual(pick("reason", "everyday", usage(gpt=100)), "quick")

    def test_no_redirect_unless_claude_clearly_healthy(self):
        self.assertEqual(pick("reason", "everyday", usage(gpt=85, claude=70)), "reason")
        self.assertEqual(pick("reason", "everyday", usage(gpt=85, session=70)), "reason")
        self.assertEqual(pick("reason", "everyday", usage(gpt=85, claude=None)), "reason")
        self.assertEqual(pick("reason", "everyday", usage(gpt=50)), "reason")

    def test_terra_never_goes_to_claude(self):
        self.assertEqual(pick("visual", "professional", usage(gpt=95)), "reason")

    def test_both_exhausted_is_stated(self):
        chosen, why = policy.decide("reason", "everyday", False, usage(claude=100, gpt=100), now=NOW)
        self.assertEqual(chosen, "reason")
        self.assertIn("exhausted", why)
        self.assertIn("Claude", why)
        self.assertIn("GPT", why)

    def test_bad_numbers_rejected(self):
        for bad in (float("nan"), float("inf"), -1):
            self.assertEqual(pick("bulk", "everyday", usage(spent=bad)), "reason", bad)
            self.assertEqual(pick("review", "exceptional", usage(claude=bad)), "reason", bad)
        u = usage(spent=1)
        u["openrouter"]["limit"] = float("nan")
        self.assertEqual(pick("bulk", "everyday", u), "reason")


class GptPressureTests(unittest.TestCase):
    def test_80_specialists_restricted(self):
        u = usage(gpt=85)
        self.assertEqual(pick("visual", "professional", u), "reason")
        self.assertEqual(pick("lead", "exceptional", u), "lead")
        self.assertEqual(pick("visual", "professional", u, explicit=True), "visual")

    def test_90_explicit_only_and_exhaustion(self):
        u = usage(gpt=95)
        self.assertEqual(pick("lead", "exceptional", u), "reason")
        self.assertEqual(pick("lead", "exceptional", u, explicit=True), "lead")
        self.assertEqual(pick("lead", "exceptional", usage(gpt=100), explicit=True), "reason")

    def test_sol_never_gated(self):
        self.assertEqual(pick("reason", "everyday", usage(gpt=100, claude=70)), "reason")


class PaidTests(unittest.TestCase):
    def test_paid_allowed_with_headroom(self):
        self.assertEqual(pick("bulk", "everyday", usage(spent=10)), "bulk")
        self.assertEqual(pick("extract", "everyday", usage(spent=23.5)), "extract")

    def test_blocked_at_24(self):
        self.assertEqual(pick("bulk", "everyday", usage(spent=24)), "reason")
        self.assertEqual(pick("bulk", "everyday", usage(spent=24), explicit=True), "reason")

    def test_unknown_usage_blocks(self):
        self.assertEqual(pick("bulk", "everyday", usage(spent=None)), "reason")
        self.assertEqual(pick("bulk", "everyday", {}), "reason")

    def test_subscriptions_only_never_metered(self):
        self.assertEqual(pick("bulk", "everyday", usage(spent=0), subs=True, explicit=True), "reason")

    def test_no_metered_fallback_from_subscription(self):
        self.assertEqual(pick("finish", "everyday", usage(spent=0)), "reason")
        self.assertEqual(pick("review", "professional", usage(claude=100, spent=0)), "reason")

    def test_limit_below_budget_respected(self):
        u = usage(spent=9)
        u["openrouter"]["limit"] = 10
        self.assertEqual(pick("bulk", "everyday", u), "reason")


class PurityTests(unittest.TestCase):
    def test_reason_returned_and_input_unchanged(self):
        u = usage(claude=85)
        before = repr(u)
        chosen, why = policy.decide("review", "professional", False, u, now=NOW)
        self.assertEqual(chosen, "reason")
        self.assertTrue(why)
        self.assertEqual(repr(u), before)


if __name__ == "__main__":
    unittest.main()
