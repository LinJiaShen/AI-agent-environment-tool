import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
RUNNER = os.path.join(ROOT, "claude", "hooks", "run_hook.py")
FIXTURE_ENV = os.path.join(ROOT, "tests", "fixture", "agent_env.json")
CHILD_ENV_DROP = ("AGENT_ENV_FILE", "CLAUDE_PROJECT_DIR", "AGENT_PROJECT_DIR", "AGENT_STATE_DIR", "HOOK_METRICS_FILE", "HARNESS_PLUGIN_ROOT")
sys.path.insert(0, os.path.join(ROOT, "claude", "hooks"))
import hook_metrics


def sha(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


class Project:
    def __init__(self):
        self.base = tempfile.mkdtemp(prefix="metricsid_")
        self.dir = os.path.join(self.base, "proj")
        os.makedirs(self.dir)
        shutil.copy(FIXTURE_ENV, os.path.join(self.dir, "agent_env.json"))
        self.metrics = os.path.join(self.base, "metrics.jsonl")

    def close(self):
        shutil.rmtree(self.base, ignore_errors=True)

    def write(self, rel, data):
        path = os.path.join(self.dir, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)
        return path

    def run(self, hook, payload):
        env = {k: v for k, v in os.environ.items() if k not in CHILD_ENV_DROP}
        env.update(PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1", CLAUDE_PROJECT_DIR=self.dir, AGENT_STATE_DIR=os.path.join(self.dir, ".agent_state"),
                   HOOK_METRICS_FILE=self.metrics, COMMENT_BUDGET_FORCE="1")
        done = subprocess.run([sys.executable, RUNNER, hook], input=json.dumps(payload).encode("utf-8"), capture_output=True, env=env, cwd=self.dir)
        return done.returncode

    def rows(self):
        if not os.path.isfile(self.metrics):
            return []
        with open(self.metrics, encoding="utf-8") as f:
            return [json.loads(line) for line in f if line.strip()]


def edit_payload(path, old, new, tool_use_id="toolu_TEST1"):
    payload = {"tool_name": "Edit", "tool_input": {"file_path": path, "old_string": old, "new_string": new}, "hook_event_name": "PreToolUse", "cwd": os.path.dirname(path)}
    if tool_use_id is not None:
        payload["tool_use_id"] = tool_use_id
    return payload


class ToolUseIdRecorded(unittest.TestCase):
    def setUp(self):
        self.project = Project()

    def tearDown(self):
        self.project.close()

    def test_row_carries_tool_use_id(self):
        path = self.project.write("src/a.c", b"int a;\n")
        self.project.run("comment_budget.py", edit_payload(path, "int a;", "int b;"))
        row = self.project.rows()[-1]
        self.assertEqual(row["tool_use_id"], "toolu_TEST1")
        self.assertEqual(row["hook"], "comment_budget")

    def test_row_without_id_has_empty_fields(self):
        path = self.project.write("src/a.c", b"int a;\n")
        self.project.run("comment_budget.py", edit_payload(path, "int a;", "int b;", tool_use_id=None))
        row = self.project.rows()[-1]
        self.assertEqual(row["tool_use_id"], "")
        self.assertIn("inputs", row)

    def test_input_sha_is_the_file_the_hook_read(self):
        data = b"int a;\n"
        path = self.project.write("src/a.c", data)
        self.project.run("comment_budget.py", edit_payload(path, "int a;", "int b;"))
        inputs = self.project.rows()[-1]["inputs"]
        self.assertEqual(inputs["src/a.c"], sha(data))
        self.assertTrue(any(k.endswith("agent_env.json") for k in inputs))

    def test_changed_file_changes_sha(self):
        path = self.project.write("src/a.c", b"int a;\n")
        self.project.run("comment_budget.py", edit_payload(path, "int a;", "int b;"))
        self.project.write("src/a.c", b"int a;\nint z;\n")
        self.project.run("comment_budget.py", edit_payload(path, "int a;", "int b;", "toolu_TEST2"))
        first, second = self.project.rows()[-2:]
        self.assertNotEqual(first["inputs"]["src/a.c"], second["inputs"]["src/a.c"])

    def test_missing_file_is_recorded_absent(self):
        path = os.path.join(self.project.dir, "src", "new.c")
        os.makedirs(os.path.dirname(path))
        payload = {"tool_name": "Write", "tool_input": {"file_path": path, "content": "int n;\n"}, "hook_event_name": "PreToolUse", "tool_use_id": "toolu_TEST3"}
        self.project.run("comment_budget.py", payload)
        self.assertEqual(self.project.rows()[-1]["inputs"]["src/new.c"], hook_metrics.ABSENT)

    def test_existence_check_recorded(self):
        payload = {"tool_name": "Bash", "tool_input": {"command": "git push origin main"}, "hook_event_name": "PreToolUse", "tool_use_id": "toolu_TEST4"}
        self.project.run("block_git_push.py", payload)
        row = self.project.rows()[-1]
        self.assertEqual(row["tool_use_id"], "toolu_TEST4")
        self.assertEqual(row["decision"], "block")

    def test_live_block_records_source_session_and_reason(self):
        payload = {"tool_name": "Bash", "tool_input": {"command": "git push origin main"}, "hook_event_name": "PreToolUse",
                   "tool_use_id": "toolu_LIVE1", "session_id": "sess-1", "cwd": self.project.dir}
        self.project.run("block_git_push.py", payload)
        row = self.project.rows()[-1]
        self.assertEqual((row["source"], row["session_id"], row["decision"]), ("live", "sess-1", "block"))
        self.assertTrue(row["reason"].startswith("BLOCKED by hook block_git_push.py"))
        self.assertNotIn("origin main", row["reason"])

    def test_payload_without_session_is_marked_test_and_allow_has_no_reason(self):
        path = self.project.write("src/a.c", b"int a;\n")
        self.project.run("comment_budget.py", edit_payload(path, "int a;", "int b;"))
        row = self.project.rows()[-1]
        self.assertEqual((row["source"], row["decision"]), ("test", "allow"))
        self.assertNotIn("reason", row)

    def test_archive_hook_records_allow_file_state(self):
        os.makedirs(os.path.join(self.project.dir, "docs", "p2"))
        path = self.project.write("docs/p2/OLD_20200101.md", b"old\n")
        payload = {"tool_name": "Edit", "tool_input": {"file_path": path, "old_string": "old", "new_string": "new"}, "hook_event_name": "PreToolUse", "tool_use_id": "toolu_TEST5"}
        code = self.project.run("guard_archive.py", payload)
        row = self.project.rows()[-1]
        inputs = row["inputs"]
        self.assertTrue(any(k.endswith("ALLOW_ARCHIVE_EDIT") and v == hook_metrics.ABSENT for k, v in inputs.items()), inputs)
        self.assertEqual({k.lower(): v for k, v in inputs.items()}.get("docs/p2/old_20200101.md"), hook_metrics.PRESENT)
        self.assertEqual(code, 2)


class RecordApi(unittest.TestCase):
    def test_old_call_signature_still_works(self):
        with tempfile.TemporaryDirectory() as d:
            target = os.path.join(d, "m.jsonl")
            os.environ["HOOK_METRICS_FILE"] = target
            try:
                hook_metrics.record("x", "Bash", "allow")
            finally:
                del os.environ["HOOK_METRICS_FILE"]
            with open(target, encoding="utf-8") as f:
                row = json.loads(f.read())
            self.assertEqual(row["tool_use_id"], "")
            self.assertEqual(row["inputs"], {})
            self.assertEqual(set(row) & {"ts", "hook", "tool", "decision"}, {"ts", "hook", "tool", "decision"})


if __name__ == "__main__":
    unittest.main()
