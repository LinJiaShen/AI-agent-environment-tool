import os
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ.setdefault("AGENT_PROJECT_DIR", tempfile.gettempdir())
sys.path.insert(0, os.path.join(ROOT, "claude", "hooks"))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pat_router


def payload(name, content):
    return {"tool_name": "Write", "tool_input": {"file_path": "D:/p/docs/phase3_lineage/" + name, "content": content}}


class CardWritesAtWriteTime(unittest.TestCase):
    def test_new_card_without_writes_is_blocked_with_the_rule_number(self):
        fix = pat_router.check_card_lint(payload("CARD_X_20261201.md", "limit 5 minutes\n"))
        self.assertIsInstance(fix, str)
        self.assertIn("R6", fix)

    def test_new_card_with_writes_passes(self):
        fix = pat_router.check_card_lint(payload("CARD_X_20261201.md", "limit 5 minutes\nWRITES: docs/p2/X.md\n"))
        self.assertFalse(isinstance(fix, str) and "FAIL" in fix, fix)

    def test_old_card_is_not_chased(self):
        fix = pat_router.check_card_lint(payload("CARD_X_20261130.md", "limit 5 minutes\n"))
        self.assertFalse(isinstance(fix, str) and "R6" in fix, fix)


if __name__ == "__main__":
    unittest.main()
