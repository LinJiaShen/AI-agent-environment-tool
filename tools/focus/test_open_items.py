import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))


def run(root):
    tool = os.path.join(HERE, "open_items.py")
    env = dict(os.environ, AGENT_ENV_FILE=os.path.join(root, "agent_env.json"))
    return subprocess.run([sys.executable, tool], capture_output=True, env=env)


class OpenItemsTests(unittest.TestCase):
    def make(self):
        t = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, t)
        shutil.copy(os.path.join(HERE, "..", "..", "tests", "fixture", "agent_env.json"), os.path.join(t, "agent_env.json"))
        for d in ("docs/focus", "docs/bank/decisions", "docs/p2"):
            os.makedirs(os.path.join(t, d))
        files = {
            "docs/CURRENT_FOCUS.md": "| ID |\n| L-01 | line A | st | next A | Leader | R_20261111 | x |\n",
            "docs/focus/WAITING.md": "### W-01 question one\n- opened: 2026-11-01\n",
            "docs/focus/DECIDED.md": "### W-02 decided\n- follow_up: L-09 (does not exist)\n",
            "docs/focus/PARKED.md": "### P-01 parked one\n- resume when: X arrives\n",
            "docs/focus/L-01.md": "- [ ] not done one\n- [x] finished\n",
            "docs/bank/decisions/ADR-0001-x.md": "- [ ] ADR todo\n",
        }
        for rel, s in files.items():
            with open(os.path.join(t, rel), "w", encoding="utf-8") as f:
                f.write(s)
        return t

    def test_lists_every_source(self):
        p = run(self.make())
        self.assertEqual(p.returncode, 0, p.stderr)
        out = p.stdout.decode("utf-8")
        for needle in ("L-01 line A -> next A", "W-01 question one", "follow_up L-09", "(not an active line!)", "not done one", "ADR todo", "P-01 parked one -> resume when: X arrives"):
            self.assertIn(needle, out)
        self.assertNotIn("finished", out)

    def test_garden_answered_questions_disappear(self):
        t = self.make()
        with open(os.path.join(t, "docs", "p2", "GARDEN_20261111.md"), "w", encoding="utf-8") as f:
            f.write("## Owner decisions\n- [x] old question? → answer: yes\n- [ ] new question?\n")
        out = run(t).stdout.decode("utf-8")
        self.assertIn("new question?", out)
        self.assertNotIn("old question?", out)

    def test_any_report_checkbox_listed_until_answered(self):
        t = self.make()
        path = os.path.join(t, "docs", "p2", "HARNESS_CHECK_20261111.md")
        with open(path, "w", encoding="utf-8") as f:
            f.write("## Open\n- [ ] block V2?\n")
        self.assertIn("HARNESS_CHECK_20261111: block V2?", run(t).stdout.decode("utf-8"))
        with open(path, "w", encoding="utf-8") as f:
            f.write("## Open\n- [x] block V2? → answer: yes\n")
        self.assertNotIn("block V2", run(t).stdout.decode("utf-8"))

    def test_garden_plain_bullet_fails_loudly(self):
        t = self.make()
        with open(os.path.join(t, "docs", "p2", "GARDEN_20261111.md"), "w", encoding="utf-8") as f:
            f.write("## Owner decisions\n- no checkbox?\n")
        p = run(t)
        self.assertEqual(p.returncode, 2)
        self.assertIn("not a checkbox".encode(), p.stderr)

    def test_missing_source_fails_loudly(self):
        t = self.make()
        os.remove(os.path.join(t, "docs", "focus", "PARKED.md"))
        p = run(t)
        self.assertEqual(p.returncode, 2)
        self.assertIn(b"missing source", p.stderr)
        self.assertEqual(p.stdout, b"")


if __name__ == "__main__":
    unittest.main()
