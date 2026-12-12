import json
import unittest

from or_probes import case, follow_up, score


class Probes(unittest.TestCase):
    def test_strict(self):
        for role in ["bulk", "extract"]:
            for i in range(3):
                payload, expected = case(role, i)
                self.assertLess(len(json.dumps(payload)), 5200)
                self.assertLess(len(json.dumps(expected["args"])), 400)
                f = {
                    "name": expected["name"],
                    "arguments": json.dumps(expected["args"]),
                }
                calls = [{"id": "abc", "type": "function", "function": f}]
                response = {
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "tool_calls": calls,
                                "content": None,
                            }
                        }
                    ]
                }
                self.assertTrue(score(response, expected))
                self.assertIn("NONCE", str(follow_up(payload, response, "NONCE")))
                calls.append(calls[0])
                self.assertFalse(score(response, expected))
                calls.pop()
                f["arguments"] = "{}"
                self.assertFalse(score(response, expected))
                for invalid in [None, {}, {"choices": []}]:
                    self.assertFalse(score(invalid, expected))
