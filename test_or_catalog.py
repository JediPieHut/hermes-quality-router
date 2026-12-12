import unittest

from or_catalog import parse, shortlist


def row(model_id="deepseek/deepseek-v4.1-flash-1017", **changes):
    return {
        "id": model_id,
        "created": 1_790_000_000,
        "description": "free preview beta",
        "supported_parameters": ["tools", "tool_choice", "max_tokens"],
        "architecture": {
            "input_modalities": ["text", "image"],
            "output_modalities": ["text"],
        },
        "context_length": 65536,
        "expiration_date": None,
        "pricing": {
            "prompt": "0.000000026",
            "completion": "0.00000026",
            "request": "0",
        },
        **changes,
    }


class ParseTests(unittest.TestCase):
    def test_incumbents_and_output_shape(self):
        flash = row()
        neon = row(
            "google/gemini-4-neon",
            supported_parameters=["tools", "tool_choice", "max_completion_tokens"],
            pricing={"prompt": "0.000003", "completion": "0.000015"},
        )
        self.assertEqual(
            parse([flash, neon]),
            {
                flash["id"]: {
                    "id": flash["id"],
                    "created": flash["created"],
                    "rates": [0.026, 0.26],
                    "context": 65536,
                },
                neon["id"]: {
                    "id": neon["id"],
                    "created": neon["created"],
                    "rates": [3.0, 15.0],
                    "context": 65536,
                },
            },
        )

    def test_excluded_ids(self):
        ids = [
            "google/model:free",
            "google/model:exacto",
            "google/model-preview-12",
            "google/model.latest",
            "google/model-experimental",
            "google/model-alpha2",
            "google/model-beta",
            "google/model-deprecated",
            "google/auto",
            "google/model-free",
            "google/model-router",
            "openrouter/auto",
            "anthropic/claude",
            "openai/gpt",
            "router/model",
            "google/ modèle",
            "google/model\n",
            "google/model/extra",
            "google/../",
            "/model",
        ]
        self.assertEqual(parse([row(model_id) for model_id in ids]), {})

    def test_rejects_bad_fields(self):
        cases = [
            {"supported_parameters": ["tools", "max_tokens"]},
            {"supported_parameters": "tools tool_choice max_tokens"},
            {
                "architecture": {
                    "input_modalities": ["image"],
                    "output_modalities": ["text"],
                }
            },
            {
                "architecture": {
                    "input_modalities": ["text"],
                    "output_modalities": ["text", "image"],
                }
            },
            {"context_length": 65535},
            {"context_length": "65536"},
            {"created": True},
            {"created": -1},
            {"expiration_date": "2027-01-01"},
        ]
        for changes in cases:
            with self.subTest(changes=changes):
                self.assertEqual(parse([None, row(**changes)]), {})
        missing_expiry = row()
        del missing_expiry["expiration_date"]
        self.assertEqual(parse([missing_expiry]), {})

    def test_prices_cover_every_window_and_reasoning(self):
        model = row(
            pricing={
                "prompt": "0.0000002",
                "completion": "0.000001",
                "internal_reasoning": "0.0000012",
                "overrides": [
                    {"prompt": "0.0000003", "completion": "0.0000008"},
                    {
                        "prompt": "0.0000001",
                        "completion": "0.0000011",
                        "internal_reasoning": "0.000002",
                    },
                ],
            }
        )
        self.assertEqual(parse([model])[model["id"]]["rates"], [0.3, 2.0])

    def test_rejects_unsupported_or_implausible_pricing(self):
        cases = [
            {"prompt": value}
            for value in [
                "0",
                "-1",
                "NaN",
                "Infinity",
                "1",
                True,
                None,
                "1e-999",
            ]
        ] + [
            {"completion": "0"},
            {"request": "0.001"},
            {"tiers": [{"prompt": "0.000001"}]},
            {"internal_reasoning": "NaN"},
            {"overrides": {}},
            {"overrides": [{"prompt": "0.000001"}]},
            {
                "overrides": [
                    {"prompt": "0.000001", "completion": "0.000001", "request": "1"}
                ]
            },
            {
                "overrides": [
                    {"prompt": "0.000001", "completion": "0.000001", "tiers": [{}]}
                ]
            },
        ]
        for changes in cases:
            with self.subTest(changes=changes):
                pricing = {**row()["pricing"], **changes}
                self.assertEqual(parse([row(pricing=pricing)]), {})


class ShortlistTests(unittest.TestCase):
    def test_mix_rotation_diversity_and_caps(self):
        candidates = [
            ("google/new", 8, [0.35, 1.5]),
            ("google/cheap", 7, [0.01, 0.01]),
            ("deepseek/value", 6, [0.02, 0.10]),
            ("qwen/rotate", 5, [0.1, 0.2]),
            ("mistralai/rotate", 4, [0.2, 0.4]),
            ("google/incumbent", 99, [0.1, 0.1]),
            ("x-ai/expensive", 10, [0.35, 1.51]),
            ("moonshotai/premium", 12, [3, 15]),
            ("z-ai/over-budget", 13, [3.01, 15]),
        ]
        catalog = {
            model_id: {
                "id": model_id,
                "created": created,
                "rates": rates,
                "context": 65536,
            }
            for model_id, created, rates in candidates
        }
        first = shortlist(catalog, "bulk", "google/incumbent", 0)
        second = shortlist(
            dict(reversed(list(catalog.items()))), "bulk", "google/incumbent", 1
        )
        self.assertEqual(first[:2], ["google/new", "deepseek/value"])
        self.assertEqual(first[:2], second[:2])
        self.assertEqual({first[2], second[2]}, {"qwen/rotate", "mistralai/rotate"})
        self.assertEqual(
            shortlist(catalog, "extract", "google/incumbent", 0)[0],
            "moonshotai/premium",
        )
        self.assertEqual(shortlist({}, "bulk", "", 0), [])
        with self.assertRaises(ValueError):
            shortlist(catalog, "unknown", "", 0)

    def test_can_fill_from_one_vendor(self):
        catalog = parse([row("google/one"), row("google/two"), row("google/three")])
        self.assertEqual(
            set(shortlist(catalog, "bulk", "google/one", 0)),
            {"google/two", "google/three"},
        )
