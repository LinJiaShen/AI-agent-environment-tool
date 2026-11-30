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
CHILD_ENV_DROP = ("AGENT_ENV_FILE", "CLAUDE_PROJECT_DIR", "AGENT_PROJECT_DIR", "AGENT_STATE_DIR", "HOOK_METRICS_FILE", "HARNESS_PLUGIN_ROOT", "HOOK_INPUT_STORE")
sys.path.insert(0, os.path.join(ROOT, "claude", "hooks"))
import hook_metrics

PAT_TEXT = "---\nid: PAT-9001\nstatus: active\ntrigger: Bash :: cmd~zzword\naction: remind\nrule: say no to zzword\n---\nbody\n"


def sha_hex(data):
    return hashlib.sha256(data).hexdigest()


class Project:
    def __init__(self):
        self.base = tempfile.mkdtemp(prefix="hookinput_")
        self.dir = os.path.join(self.base, "proj")
        os.makedirs(self.dir)
        shutil.copy(FIXTURE_ENV, os.path.join(self.dir, "agent_env.json"))
        self.metrics = os.path.join(self.base, "metrics.jsonl")
        self.state = os.path.join(self.dir, ".agent_state")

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
        env.update(PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1", CLAUDE_PROJECT_DIR=self.dir, AGENT_STATE_DIR=self.state,
                   HOOK_METRICS_FILE=self.metrics, COMMENT_BUDGET_FORCE="1")
        done = subprocess.run([sys.executable, RUNNER, hook], input=json.dumps(payload).encode("utf-8"), capture_output=True, env=env, cwd=self.dir)
        return done.returncode

    def last_inputs(self):
        with open(self.metrics, encoding="utf-8") as f:
            return [json.loads(line) for line in f if line.strip()][-1]["inputs"]

    def stored(self, value):
        hexa = value.split(":")[1]
        path = os.path.join(self.state, "inputs", hexa[:2], hexa)
        if not os.path.isfile(path):
            return None
        with open(path, "rb") as f:
            return f.read()


def write_payload(path, tool_use_id="toolu_HI1"):
    return {"tool_name": "Write", "tool_input": {"file_path": path, "content": "x = 1\n"}, "hook_event_name": "PreToolUse", "tool_use_id": tool_use_id, "cwd": os.path.dirname(path)}


def edit_payload(path, old, new, tool_use_id="toolu_HI2"):
    return {"tool_name": "Edit", "tool_input": {"file_path": path, "old_string": old, "new_string": new}, "hook_event_name": "PreToolUse", "tool_use_id": tool_use_id, "cwd": os.path.dirname(path)}


def bash_payload(command, tool_use_id="toolu_HI3"):
    return {"tool_name": "Bash", "tool_input": {"command": command}, "hook_event_name": "PreToolUse", "tool_use_id": tool_use_id}


class RestorableInputs(unittest.TestCase):
    def setUp(self):
        self.project = Project()

    def tearDown(self):
        self.project.close()

    def test_directory_listing_is_restorable_after_the_directory_changes(self):
        os.makedirs(os.path.join(self.project.dir, "scratchpad", "alpha"))
        os.makedirs(os.path.join(self.project.dir, "scratchpad", "beta"))
        target = os.path.join(self.project.dir, "scratchpad", "alpha", "x.py")
        self.project.run("guard_scratch_birth.py", write_payload(target))
        value = self.project.last_inputs()["scratchpad"]
        os.makedirs(os.path.join(self.project.dir, "scratchpad", "gamma"))
        shutil.rmtree(os.path.join(self.project.dir, "scratchpad", "beta"))
        self.assertEqual(self.project.stored(value), b"alpha\nbeta")

    def test_pat_files_are_restorable_after_the_pat_is_edited(self):
        self.project.write("docs/bank/patterns/PAT-9001-test.md", PAT_TEXT.encode("utf-8"))
        self.project.run("pat_router.py", bash_payload("echo hi"))
        value = self.project.last_inputs()["docs/bank/patterns/PAT-*.md"]
        self.project.write("docs/bank/patterns/PAT-9001-test.md", b"changed\n")
        manifest = self.project.stored(value)
        self.assertIsNotNone(manifest)
        entries = dict(line.split("\t") for line in manifest.decode("utf-8").splitlines())
        self.assertEqual(list(entries), ["PAT-9001-test.md"])
        self.assertEqual(self.project.stored("sha256:" + entries["PAT-9001-test.md"]), PAT_TEXT.encode("utf-8"))

    def test_edited_file_is_restorable_after_the_file_changes(self):
        original = b"int a;\n"
        path = self.project.write("src/a.c", original)
        self.project.run("comment_budget.py", edit_payload(path, "int a;", "int b;"))
        value = self.project.last_inputs()["src/a.c"]
        self.project.write("src/a.c", b"int a;\nint z;\n")
        self.assertEqual(self.project.stored(value), original)

    def test_env_file_is_restorable(self):
        self.project.run("guard_scratch_birth.py", bash_payload("echo hi"))
        value = self.project.last_inputs()["agent_env.json"]
        with open(FIXTURE_ENV, "rb") as f:
            self.assertEqual(self.project.stored(value), f.read())


class StoreRules(unittest.TestCase):
    def setUp(self):
        self.base = tempfile.mkdtemp(prefix="hookinput_unit_")
        self.saved = {k: os.environ.get(k) for k in ("AGENT_STATE_DIR", "HOOK_INPUT_STORE", "HOOK_METRICS_FILE")}
        os.environ["AGENT_STATE_DIR"] = self.base
        os.environ.pop("HOOK_INPUT_STORE", None)
        hook_metrics.INPUTS.clear()

    def tearDown(self):
        for k, v in self.saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        hook_metrics.INPUTS.clear()
        shutil.rmtree(self.base, ignore_errors=True)

    def test_oversized_content_keeps_only_the_sha(self):
        data = b"x" * (hook_metrics.MAX_STORE_BYTES + 1)
        hook_metrics.note_bytes(os.path.join(self.base, "big.bin"), data)
        value = [v for k, v in hook_metrics.INPUTS.items() if k.endswith("big.bin")][0]
        self.assertEqual(value, "sha256:" + sha_hex(data) + ":toolarge")
        self.assertFalse(os.path.isdir(os.path.join(self.base, "inputs")))

    def test_content_at_the_limit_is_stored_once(self):
        data = b"y" * hook_metrics.MAX_STORE_BYTES
        hook_metrics.note_bytes(os.path.join(self.base, "edge.bin"), data)
        digest = sha_hex(data)
        path = os.path.join(self.base, "inputs", digest[:2], digest)
        self.assertEqual(os.path.getsize(path), len(data))
        before = os.stat(path).st_mtime_ns
        hook_metrics.note_bytes(os.path.join(self.base, "edge2.bin"), data)
        self.assertEqual(os.stat(path).st_mtime_ns, before)

    def test_store_failure_is_noted_and_does_not_raise(self):
        with open(os.path.join(self.base, "inputs"), "w") as f:
            f.write("a file where the store directory should be")
        hook_metrics.note_bytes(os.path.join(self.base, "a.txt"), b"abc")
        self.assertIn("!store_error", hook_metrics.INPUTS)
        self.assertEqual([v for k, v in hook_metrics.INPUTS.items() if k.endswith("a.txt")], ["sha256:" + sha_hex(b"abc")])

    def test_store_failure_leaves_the_hook_decision_unchanged(self):
        project = Project()
        try:
            os.makedirs(project.state, exist_ok=True)
            with open(os.path.join(project.state, "inputs"), "w") as f:
                f.write("blocker")
            os.makedirs(os.path.join(project.dir, "scratchpad"))
            target = os.path.join(project.dir, "scratchpad", "newtop", "x.py")
            code = project.run("guard_scratch_birth.py", write_payload(target))
            self.assertEqual(code, 2)
            self.assertIn("!store_error", project.last_inputs())
        finally:
            project.close()


if __name__ == "__main__":
    unittest.main()
