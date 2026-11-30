import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
PLUGIN_UNDER_TEST = os.path.abspath(os.environ.get("FAILCLOSED_PLUGIN_ROOT") or ROOT)
FIXTURE_ENV = os.path.join(ROOT, "tests", "fixture", "agent_env.json")
CHILD_ENV_DROP = ("AGENT_ENV_FILE", "CLAUDE_PROJECT_DIR", "AGENT_PROJECT_DIR", "AGENT_STATE_DIR", "HOOK_METRICS_FILE", "HARNESS_PLUGIN_ROOT", "COMMENT_BUDGET_FORCE")
CRASH_LINE = 'raise RuntimeError("injected crash")\n'
TAIL = re.compile(r"^    sys\.exit\(main\(.*\)\)\s*$", re.M)
JUDGEMENT_FUNCTION = {"block_protected_git.py": "analyse", "comment_budget.py": "decide"}
PROBES = {
    "block_protected_git.py": {"tool_name": "Bash", "tool_input": {"command": "git status"}, "cwd": "D:/elsewhere"},
    "comment_budget.py": {"tool_name": "Write", "tool_input": {"file_path": "probe.py", "content": "x = 1\n"}},
}


def read_file(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def write_file(path, text):
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text)


def inject(plugin, hook, mode):
    path = os.path.join(plugin, "claude", "hooks", hook)
    source = read_file(path)
    if mode == "import":
        write_file(path, CRASH_LINE + source)
    elif mode == "uncaught":
        write_file(path, TAIL.sub('    raise RuntimeError("injected crash")', source, count=1))
    else:
        pattern = re.compile(r"^(def %s\(.*\):\s*)$" % JUDGEMENT_FUNCTION[hook], re.M)
        assert pattern.search(source), hook
        write_file(path, pattern.sub(lambda m: m.group(1) + "\n    " + CRASH_LINE.rstrip("\n"), source, count=1))


class PluginSandbox(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="failclosed_t_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.project = os.path.join(self.tmp, "proj")
        os.makedirs(self.project)
        shutil.copy(FIXTURE_ENV, os.path.join(self.project, "agent_env.json"))
        self.plugin = os.path.join(self.tmp, "plugin")
        for sub in ("claude", "tools", "hooks"):
            shutil.copytree(os.path.join(PLUGIN_UNDER_TEST, sub), os.path.join(self.plugin, sub), ignore=shutil.ignore_patterns("__pycache__", "metrics.jsonl"))
        self.metrics = os.path.join(self.tmp, "metrics.jsonl")

    def run_hook(self, hook, payload, raw=None):
        if os.path.exists(self.metrics):
            os.remove(self.metrics)
        env = {k: v for k, v in os.environ.items() if k not in CHILD_ENV_DROP}
        env.update(PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1", CLAUDE_PROJECT_DIR=self.project, HOOK_METRICS_FILE=self.metrics, COMMENT_BUDGET_FORCE="1")
        launcher = os.path.join(self.plugin, "claude", "hooks", "run_hook.py")
        data = raw if raw is not None else json.dumps(payload).encode("utf-8")
        p = subprocess.run([sys.executable, launcher, hook], input=data, capture_output=True, cwd=self.project, env=env, timeout=90)
        decisions = []
        if os.path.exists(self.metrics):
            decisions = [json.loads(ln)["decision"] for ln in read_file(self.metrics).splitlines() if ln.strip()]
        return p.returncode, p.stderr.decode("utf-8", "replace"), decisions

    def hook_file(self, hook):
        return os.path.join(self.plugin, "claude", "hooks", hook)


class FailClosedPlugin(PluginSandbox):
    def test_control_probe_is_allowed(self):
        for hook, probe in PROBES.items():
            rc, err, decisions = self.run_hook(hook, probe)
            self.assertEqual(rc, 0, (hook, err))
            self.assertEqual(decisions, ["allow"], hook)

    def test_crash_inside_the_judgement_blocks(self):
        for hook, probe in PROBES.items():
            inject(self.plugin, hook, "crash")
            rc, err, decisions = self.run_hook(hook, probe)
            self.assertEqual(rc, 2, (hook, err))
            self.assertIn("injected crash", err)
            self.assertIn("Fix:", err)
            self.assertEqual(decisions, ["error"], hook)

    def test_uncaught_exception_blocks(self):
        for hook, probe in PROBES.items():
            inject(self.plugin, hook, "uncaught")
            rc, err, decisions = self.run_hook(hook, probe)
            self.assertEqual(rc, 2, (hook, err))
            self.assertEqual(decisions, ["error"], hook)

    def test_import_failure_blocks(self):
        for hook, probe in PROBES.items():
            inject(self.plugin, hook, "import")
            rc, err, decisions = self.run_hook(hook, probe)
            self.assertEqual(rc, 2, (hook, err))
            self.assertEqual(decisions, ["error"], hook)

    def test_unreadable_input_blocks(self):
        for hook in PROBES:
            for raw in (b"{not json", b"[]", b""):
                rc, err, _ = self.run_hook(hook, None, raw=raw)
                self.assertEqual(rc, 2, (hook, raw, err))
                self.assertIn("unreadable hook input", err)

    def test_repair_path_stays_open_while_broken(self):
        for hook, probe in PROBES.items():
            inject(self.plugin, hook, "crash")
            target = self.hook_file(hook)
            edit = {"tool_name": "Edit", "tool_input": {"file_path": target, "old_string": "a", "new_string": "b"}}
            rc, err, _ = self.run_hook(hook, edit)
            self.assertEqual(rc, 0, (hook, err))
            for tool in ("Read", "Grep"):
                rc, err, _ = self.run_hook(hook, {"tool_name": tool, "tool_input": {"file_path": target}})
                self.assertEqual(rc, 0, (hook, tool, err))
            self.assertEqual(self.run_hook(hook, probe)[0], 2, hook)

    def test_normal_verdicts_unchanged(self):
        rc, err, decisions = self.run_hook("block_protected_git.py", {"tool_name": "Bash", "tool_input": {"command": "git -C D:/ws/PRODUCT status"}, "cwd": "D:/elsewhere"})
        self.assertEqual((rc, decisions), (2, ["block"]), err)
        self.assertIn("BLOCKED by project hook (block_protected_git.py)", err)
        rc, err, decisions = self.run_hook("block_protected_git.py", {"tool_name": "Bash", "tool_input": {"command": "ls"}})
        self.assertEqual((rc, decisions), (0, ["allow"]), err)
        noisy = {"tool_name": "Write", "tool_input": {"file_path": "new_probe.py", "content": "# one\n# two\n# three\nx = 1\n"}}
        rc, err, decisions = self.run_hook("comment_budget.py", noisy)
        self.assertEqual((rc, decisions), (2, ["block"]), err)
        rc, err, decisions = self.run_hook("comment_budget.py", {"tool_name": "Read", "tool_input": {"file_path": "x.py"}})
        self.assertEqual(rc, 0, err)

    def test_comment_budget_unopted_project_ignores_garbage(self):
        env = {k: v for k, v in os.environ.items() if k not in CHILD_ENV_DROP}
        env.update(PYTHONUTF8="1", CLAUDE_PROJECT_DIR=self.project, HOOK_METRICS_FILE=self.metrics)
        launcher = os.path.join(self.plugin, "claude", "hooks", "run_hook.py")
        p = subprocess.run([sys.executable, launcher, "comment_budget.py"], input=b"{not json", capture_output=True, cwd=self.project, env=env, timeout=90)
        self.assertEqual(p.returncode, 0, p.stderr.decode("utf-8", "replace"))


class RunHookProject(PluginSandbox):
    def setUp(self):
        super().setUp()
        self.hooks_dir = os.path.join(self.tmp, "projhooks")
        os.makedirs(self.hooks_dir)

    def run_project(self, body, payload):
        script = os.path.join(self.hooks_dir, "probe_hook.py")
        write_file(script, body)
        code = "import sys; sys.path.insert(0, %r); import run_hook; sys.exit(run_hook.main_project(%r))" % (os.path.join(self.plugin, "claude", "hooks"), script)
        env = {k: v for k, v in os.environ.items() if k not in CHILD_ENV_DROP}
        env.update(PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1", CLAUDE_PROJECT_DIR=self.project, HOOK_METRICS_FILE=self.metrics, AGENT_ENV_FILE=os.path.join(self.project, "agent_env.json"))
        p = subprocess.run([sys.executable, "-c", code], input=json.dumps(payload).encode("utf-8"), capture_output=True, cwd=self.project, env=env, timeout=90)
        return p.returncode, p.stderr.decode("utf-8", "replace"), script

    def test_project_hook_exit_codes_pass_through(self):
        rc, err, _ = self.run_project("import sys\nsys.exit(2)\n", {"tool_name": "Bash", "tool_input": {"command": "x"}})
        self.assertEqual(rc, 2)
        rc, err, _ = self.run_project("import sys\nsys.exit(0)\n", {"tool_name": "Bash", "tool_input": {"command": "x"}})
        self.assertEqual(rc, 0, err)

    def test_project_hook_uncaught_and_import_failure_block(self):
        for body in ("raise RuntimeError('boom')\n", "import module_that_does_not_exist_xyz\n"):
            rc, err, _ = self.run_project(body, {"tool_name": "Bash", "tool_input": {"command": "x"}})
            self.assertEqual(rc, 2, err)
            self.assertIn("BLOCKED by run_hook", err)

    def test_project_hook_repair_and_read_only_pass(self):
        body = "raise RuntimeError('boom')\n"
        script = os.path.join(self.hooks_dir, "probe_hook.py")
        rc, err, _ = self.run_project(body, {"tool_name": "Edit", "tool_input": {"file_path": script, "old_string": "a", "new_string": "b"}})
        self.assertEqual(rc, 0, err)
        rc, err, _ = self.run_project(body, {"tool_name": "Read", "tool_input": {"file_path": script}})
        self.assertEqual(rc, 0, err)
        rc, err, _ = self.run_project(body, {"tool_name": "Edit", "tool_input": {"file_path": os.path.join(self.project, "notes.txt"), "old_string": "a", "new_string": "b"}})
        self.assertEqual(rc, 2, err)


if __name__ == "__main__":
    unittest.main()
