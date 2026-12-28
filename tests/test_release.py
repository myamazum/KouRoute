"""Negative tests for the offline publication checks."""
import unittest
from unittest.mock import patch

import check_release as checks


class ReleaseTest(unittest.TestCase):
    def test_artifacts(self):
        for item in ("build/archive.zip", "pfr", "foo/.env", "out/a.svg", "client.kicad_pcb",
                     "tmp/project.kicad_prl", "demo_kouroute/result.json"):
            self.assertTrue(checks.private_name(item), item)
        self.assertFalse(checks.private_name("examples/demo.kicad_pcb"))

    def test_private_data(self):
        for data in (b"/" + b"home/user/board", b"ghp_" + b"a" * 33, b"cpu\0data"):
            self.assertIsNotNone(checks.content_issue(data))
        self.assertIsNone(checks.content_issue(b"https://example.org/report.html"))

    @patch.object(checks, "PAIRS", ["README"])
    def test_guide_pair(self):
        docs = {"README.md": "```json\n{}\n```", "README.en.md": "```json\n{}\n```"}
        self.assertEqual(checks.check_docs(docs, docs), [])
        docs["README.md"] = "```json\n{\n```"
        self.assertEqual(len(checks.check_docs(docs, docs)), 2)

    @patch.object(checks, "PAIRS", [])
    def test_missing_target_and_heading(self):
        docs = {"docs/a.md": "[b](../b.md#one)", "b.md": "## One"}
        self.assertEqual(checks.check_docs(docs, docs), [])
        docs["docs/a.md"] += " [bad](../b.md#two) [bad](missing.md)"
        self.assertEqual(len(checks.check_docs(docs, docs)), 2)


if __name__ == "__main__":
    unittest.main()
