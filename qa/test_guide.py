"""Public S2 archive, read-only reproduction, and evidence for the operator walkthrough."""

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from studio import guide, transport
from studio.base import Problem
from studio.knowledge import Library


class RecordedExecutionTests(unittest.TestCase):
    def setUp(self):
        self.lib = Library()
        self.addCleanup(self.lib.close)
        self.jobs = SimpleNamespace(library=self.lib)

    def test_receipts_and_recorded_tool_results(self):
        self.assertNotIn(b'"session"', guide.ARCHIVE.read_bytes())
        self.assertNotIn(b'"profile"', guide.ARCHIVE.read_bytes())
        with (
            patch.object(transport, "send", side_effect=AssertionError("not offline")),
            patch.object(transport, "complete", side_effect=AssertionError("not offline")),
        ):
            d = guide.replay(self.jobs)
        self.assertEqual(d["recommended"], "substitute")
        a, b, c = [step["answer"] for step in d["steps"]]
        self.assertEqual([a["action"], b["action"], c["action"]], ["cause", "move", "improve"])
        for response in (a, b, c):
            self.assertEqual(response["model"]["mode"], "replay")
            self.assertEqual(response["model"]["requests"], 0)
            self.assertEqual(response["model"]["submitted"], response["action"])
            self.assertTrue(response["evidence"])
            self.assertGreater(response["model"]["recorded_requests"], 0)
        self.assertEqual((a["task"], a["at"]), ("T06", 780))
        self.assertIn("须先完成同机任务 T02", str(a["lines"]))
        self.assertEqual(b["move"], {"at": 600, "task": "T05", "machine": "M02", "start": 670})
        self.assertEqual(d["tracks"]["example"]["orders"]["J02"]["delay"], 10)
        self.assertEqual(c["suggestion"]["metrics"]["urgent_delay"], 0)
        self.assertEqual(c["suggestion"]["metrics"]["total_delay"], 90)
        self.assertEqual(c["suggestion"]["pinned"], ["T05"])

    def test_untrusted_guide_is_not_loaded(self):
        with patch.object(guide, "QUESTION_DIGEST", "0" * 64), self.assertRaises(Problem):
            guide.replay(self.jobs)


if __name__ == "__main__":
    unittest.main()
