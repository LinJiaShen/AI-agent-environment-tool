import json
import os
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
HOOK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "claude", "hooks", "comment_budget.py")
TAGS = ("UNIT:", "ICD:", "REF:", "CONST:")


def run_hook(payload, workdir):
    env = dict(os.environ, COMMENT_BUDGET_FORCE="1", COMMENT_BUDGET_ALLOW_FILE=os.path.join(workdir, "no_allow_file"))
    done = subprocess.run([sys.executable, HOOK], input=json.dumps(payload).encode("utf-8"),
                          capture_output=True, env=env, cwd=workdir)
    return done.returncode, done.stdout.decode("utf-8"), done.stderr.decode("utf-8", "replace")


class AnnounceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def write_payload(self, name, content):
        return {"tool_name": "Write", "tool_input": {"file_path": os.path.join(self.dir, name), "content": content}}

    def test_clean_code_edit_announces_whitelist(self):
        rc, out, _ = run_hook(self.write_payload("a.c", "int f(void)\n{\n  return 1;\n}\n"), self.dir)
        self.assertEqual(rc, 0)
        context = json.loads(out)["hookSpecificOutput"]["additionalContext"]
        for tag in TAGS:
            self.assertIn(tag, context)

    def test_non_code_edit_is_silent(self):
        rc, out, _ = run_hook(self.write_payload("a.md", "# title\n"), self.dir)
        self.assertEqual((rc, out), (0, ""))

    def test_non_edit_tool_is_silent(self):
        rc, out, _ = run_hook({"tool_name": "Read", "tool_input": {"file_path": os.path.join(self.dir, "a.c")}}, self.dir)
        self.assertEqual((rc, out), (0, ""))

    def test_block_message_lists_whitelist(self):
        rc, out, err = run_hook(self.write_payload("b.c", "int f(void)\n{\n  // explains the sum\n  return 1;\n}\n"), self.dir)
        self.assertEqual((rc, out), (2, ""))
        for tag in TAGS:
            self.assertIn(tag, err)

    def test_tagged_comment_in_new_file_passes(self):
        rc, _, _ = run_hook(self.write_payload("c.c", "int f(void)\n{\n  // UNIT: m/s\n  return 1;\n}\n"), self.dir)
        self.assertEqual(rc, 0)


if __name__ == "__main__":
    unittest.main()
