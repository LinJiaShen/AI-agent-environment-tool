import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

sys.dont_write_bytecode = True
ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
FIXTURE_ENV = os.path.join(ROOT, "tests", "fixture", "agent_env.json")
CHILD_ENV_DROP = ("AGENT_ENV_FILE", "CLAUDE_PROJECT_DIR", "AGENT_PROJECT_DIR", "AGENT_STATE_DIR", "HOOK_METRICS_FILE", "HARNESS_PLUGIN_ROOT")
CRASH_LINE = 'raise RuntimeError("injected crash")\n'
TAIL = re.compile(r"^    sys\.exit\(main\(.*\)\)\s*$", re.M)
HARMLESS = {"tool_name": "Bash", "tool_input": {"command": "echo hello"}, "hook_event_name": "PreToolUse"}


def child_env(**extra):
    env = {k: v for k, v in os.environ.items() if k not in CHILD_ENV_DROP}
    env.update(PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
    env.update(extra)
    return env


def make_project(base, name="proj"):
    project = os.path.join(base, name)
    os.makedirs(project)
    shutil.copy(FIXTURE_ENV, os.path.join(project, "agent_env.json"))
    return project


def copy_plugin(base):
    plugin = os.path.join(base, "plugin")
    for sub in ("claude", "tools", "hooks"):
        shutil.copytree(os.path.join(ROOT, sub), os.path.join(plugin, sub), ignore=shutil.ignore_patterns("__pycache__", "metrics.jsonl"))
    return plugin


def write_file(path, text):
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text)


def read_file(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def inject(plugin, hook, mode):
    path = os.path.join(plugin, "claude", "hooks", hook)
    source = read_file(path)
    if mode == "import":
        write_file(path, CRASH_LINE + source)
    else:
        assert TAIL.search(source), hook
        write_file(path, TAIL.sub('    raise RuntimeError("injected crash")', source, count=1))


class HookCrash(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="harnessfix_t_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.project = make_project(self.tmp)
        self.plugin = copy_plugin(self.tmp)
        self.metrics = os.path.join(self.tmp, "metrics.jsonl")

    def run_hook(self, hook, payload, plugin=None):
        if os.path.exists(self.metrics):
            os.remove(self.metrics)
        launcher = os.path.join(plugin or self.plugin, "claude", "hooks", "run_hook.py")
        env = child_env(CLAUDE_PROJECT_DIR=self.project, HOOK_METRICS_FILE=self.metrics)
        p = subprocess.run([sys.executable, launcher, hook], input=json.dumps(payload).encode("utf-8"), capture_output=True, cwd=self.project, env=env, timeout=60)
        decisions = []
        if os.path.exists(self.metrics):
            decisions = [json.loads(ln)["decision"] for ln in read_file(self.metrics).splitlines() if ln.strip()]
        return p.returncode, p.stderr.decode("utf-8", "replace"), decisions

    def test_control_passes(self):
        rc, err, decisions = self.run_hook("block_git_push.py", HARMLESS)
        self.assertEqual((rc, decisions), (0, ["allow"]), err)

    def test_uncaught_exception_in_a_blocking_hook_blocks(self):
        inject(self.plugin, "block_git_push.py", "uncaught")
        rc, err, decisions = self.run_hook("block_git_push.py", HARMLESS)
        self.assertEqual(rc, 2, err)
        self.assertIn("BLOCKED by run_hook", err)
        self.assertIn("block_git_push.py", err)
        self.assertIn("injected crash", err)
        self.assertEqual(decisions, ["error"])

    def test_import_failure_in_a_blocking_hook_blocks_and_is_counted(self):
        inject(self.plugin, "pat_router.py", "import")
        rc, err, decisions = self.run_hook("pat_router.py", HARMLESS)
        self.assertEqual(rc, 2, err)
        self.assertIn("BLOCKED by run_hook", err)
        self.assertEqual(decisions, ["error"])

    def test_every_pretooluse_hook_in_hooks_json_is_treated_as_blocking(self):
        sys.path.insert(0, os.path.join(ROOT, "claude", "hooks"))
        import run_hook
        names = run_hook.blocking_hooks()
        self.assertIn("block_git_push.py", names)
        self.assertIn("comment_budget.py", names)
        self.assertNotIn("docs_freshness.py", names)
        self.assertNotIn("session_context.py", names)

    def test_non_blocking_hook_crash_keeps_exit_1(self):
        inject(self.plugin, "docs_freshness.py", "import")
        rc, err, decisions = self.run_hook("docs_freshness.py", {"hook_event_name": "Stop"})
        self.assertEqual(rc, 1, err)
        self.assertNotIn("BLOCKED by run_hook", err)
        self.assertEqual(decisions, ["error"])

    def test_unreadable_hooks_json_fails_closed(self):
        os.remove(os.path.join(self.plugin, "hooks", "hooks.json"))
        inject(self.plugin, "docs_freshness.py", "import")
        rc, err, _ = self.run_hook("docs_freshness.py", {"hook_event_name": "Stop"})
        self.assertEqual(rc, 2, err)

    def test_repair_edit_of_hook_files_passes_but_nothing_else(self):
        inject(self.plugin, "block_git_push.py", "uncaught")
        hook_file = os.path.join(self.plugin, "claude", "hooks", "block_git_push.py")
        repair = {"tool_name": "Edit", "tool_input": {"file_path": hook_file, "old_string": "a", "new_string": "b"}}
        rc, err, _ = self.run_hook("block_git_push.py", repair)
        self.assertEqual(rc, 0, err)
        project_hook = os.path.join(self.project, "claude", "hooks", "mine.py")
        rc, err, _ = self.run_hook("block_git_push.py", {"tool_name": "Write", "tool_input": {"file_path": project_hook, "content": "x"}})
        self.assertEqual(rc, 0, err)
        for payload in (
            {"tool_name": "Write", "tool_input": {"file_path": os.path.join(self.project, "notes.txt"), "content": "x"}},
            {"tool_name": "Write", "tool_input": {"file_path": os.path.join(self.plugin, "claude", "hooks", "..", "..", "..", "escape.txt"), "content": "x"}},
            {"tool_name": "Bash", "tool_input": {"command": "echo fix > %s" % hook_file}},
            {"tool_name": "Edit", "tool_input": "not a dict"},
            {"tool_name": "Edit"},
        ):
            rc, err, _ = self.run_hook("block_git_push.py", payload)
            self.assertEqual(rc, 2, "%s: %s" % (payload, err))


class RepairPathReachable(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="harnessfix_repair_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.helper = HookCrash("test_control_passes")
        self.helper.tmp = self.tmp
        self.helper.project = make_project(self.tmp)
        self.helper.plugin = copy_plugin(self.tmp)
        self.helper.metrics = os.path.join(self.tmp, "metrics.jsonl")
        inject(self.helper.plugin, "pat_router.py", "import")

    def verdict(self, payload):
        return self.helper.run_hook("pat_router.py", payload)

    def test_read_only_tools_pass_with_a_loud_warning(self):
        hook_file = os.path.join(self.helper.plugin, "claude", "hooks", "pat_router.py")
        for tool in ("Read", "Grep", "Glob"):
            rc, err, decisions = self.verdict({"tool_name": tool, "tool_input": {"file_path": hook_file}})
            self.assertEqual(rc, 0, (tool, err))
            self.assertIn("pat_router.py crashed", err)
            self.assertEqual(decisions, ["error"])

    def test_bash_blocked_hook_file_edit_passes_other_edit_blocked(self):
        hook_file = os.path.join(self.helper.plugin, "claude", "hooks", "pat_router.py")
        self.assertEqual(self.verdict(HARMLESS)[0], 2)
        self.assertEqual(self.verdict({"tool_name": "Edit", "tool_input": {"file_path": hook_file, "old_string": "a", "new_string": "b"}})[0], 0)
        other = os.path.join(self.helper.project, "notes.txt")
        self.assertEqual(self.verdict({"tool_name": "Edit", "tool_input": {"file_path": other, "old_string": "a", "new_string": "b"}})[0], 2)


class MissingEnv(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="harnessfix_boot_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.project = os.path.join(self.tmp, "adopted_without_env")
        os.makedirs(os.path.join(self.project, ".claude"))

    def enable(self, value=True, key="agent-harness@agent-harness-pinned"):
        write_file(os.path.join(self.project, ".claude", "settings.local.json"), json.dumps({"enabledPlugins": {key: value}}))

    def run_hook(self, hook, payload, project=None):
        launcher = os.path.join(ROOT, "claude", "hooks", "run_hook.py")
        env = child_env(CLAUDE_PROJECT_DIR=project or self.project, HOOK_METRICS_FILE=os.path.join(self.tmp, "m.jsonl"))
        p = subprocess.run([sys.executable, launcher, hook], input=json.dumps(payload).encode("utf-8"), capture_output=True, cwd=project or self.project, env=env, timeout=60)
        return p.returncode, p.stderr.decode("utf-8", "replace")

    def test_adopted_project_without_env_file_blocks_with_a_fix(self):
        self.enable()
        for hook in ("block_git_push.py", "block_heredoc.py", "pat_router.py"):
            rc, err = self.run_hook(hook, HARMLESS)
            self.assertEqual(rc, 2, (hook, err))
            self.assertIn("agent_env.json", err)
            self.assertIn("Fix:", err)

    def test_adopt_command_and_env_file_write_still_pass(self):
        self.enable()
        rc, err = self.run_hook("block_git_push.py", {"tool_name": "Bash", "tool_input": {"command": "python D:/x/tools/harness.py adopt D:/p --apply"}})
        self.assertEqual(rc, 0, err)
        rc, err = self.run_hook("block_git_push.py", {"tool_name": "Write", "tool_input": {"file_path": os.path.join(self.project, "agent_env.json"), "content": "{}"}})
        self.assertEqual(rc, 0, err)
        rc, err = self.run_hook("block_git_push.py", {"tool_name": "Bash", "tool_input": {"command": "echo adopt"}})
        self.assertEqual(rc, 2, err)

    def test_stop_and_session_hooks_warn_but_do_not_trap(self):
        self.enable()
        rc, err = self.run_hook("docs_freshness.py", {"hook_event_name": "Stop"})
        self.assertEqual(rc, 1, err)
        self.assertIn("agent_env.json", err)

    def test_project_that_does_not_use_the_plugin_stays_silent(self):
        for setup in (lambda: None, lambda: self.enable(False), lambda: self.enable(True, "other-plugin@x")):
            setup()
            rc, err = self.run_hook("block_git_push.py", HARMLESS)
            self.assertEqual(rc, 0, err)

    def test_env_file_above_the_project_dir_counts_as_adopted(self):
        shutil.copy(FIXTURE_ENV, os.path.join(self.tmp, "agent_env.json"))
        rc, err = self.run_hook("block_git_push.py", HARMLESS)
        self.assertEqual(rc, 2, err)


def hold_lock(path):
    os.environ.setdefault("AGENT_ENV_FILE", FIXTURE_ENV)
    sys.path.insert(0, os.path.join(ROOT, "tools", "runlog"))
    from runlog import FileLock
    return FileLock(path)


class WritersTakeTheLock(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="harnessfix_lock_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.project = make_project(self.tmp)
        os.makedirs(os.path.join(self.project, "docs"))
        self.log = os.path.join(self.project, "docs", "DISPATCH_LOG.md")
        write_file(self.log, "# DISPATCH_LOG\n\n## #7  2026-11-19  → X  [manual]  seven\n\n```text\nx\n```\n")
        self.text = os.path.join(self.tmp, "t.txt")
        write_file(self.text, "CARD_X_20261119")

    def env(self):
        home = os.path.join(self.tmp, "home")
        os.makedirs(home, exist_ok=True)
        return child_env(AGENT_ENV_FILE=os.path.join(self.project, "agent_env.json"), HOME=home, USERPROFILE=home)

    def sync(self, *extra):
        return [sys.executable, os.path.join(ROOT, "tools", "dispatch", "dispatch_log_sync.py"), "--manual", "T", "title", self.text] + list(extra)

    def numbers(self):
        return [int(n) for n in re.findall(r"^## #(\d+)", read_file(self.log), re.M)]

    def test_dispatch_sync_waits_for_the_lock(self):
        with hold_lock(self.log):
            proc = subprocess.Popen(self.sync(), stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL, env=self.env(), cwd=self.project)
            time.sleep(1.5)
            self.assertIsNone(proc.poll(), "sync finished while another writer held the lock")
            self.assertEqual(self.numbers(), [7])
        out, err = proc.communicate(timeout=30)
        self.assertEqual(proc.returncode, 0, err)
        self.assertEqual(self.numbers(), [7, 8])

    def test_expect_refuses_a_wrong_number_and_writes_nothing(self):
        before = read_file(self.log)
        p = subprocess.run(self.sync("--expect", "9"), capture_output=True, stdin=subprocess.DEVNULL, env=self.env(), cwd=self.project, timeout=60)
        self.assertEqual(p.returncode, 1, p.stderr)
        self.assertIn("REFUSED", p.stderr.decode("utf-8", "replace"))
        self.assertEqual(read_file(self.log), before)
        p = subprocess.run(self.sync("--expect", "8"), capture_output=True, stdin=subprocess.DEVNULL, env=self.env(), cwd=self.project, timeout=60)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(self.numbers(), [7, 8])

    def test_parallel_syncs_get_distinct_consecutive_numbers(self):
        procs = [subprocess.Popen(self.sync(), stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL, env=self.env(), cwd=self.project) for _ in range(8)]
        for p in procs:
            out, err = p.communicate(timeout=120)
            self.assertEqual(p.returncode, 0, err)
        self.assertEqual(self.numbers(), list(range(7, 16)))

    def test_pm_build_put_waits_for_the_ledger_lock(self):
        script = os.path.join(self.tmp, "putter.py")
        write_file(script, "import sys\nsys.path.insert(0, %r)\nimport pm_build\npm_build.put(%r, 'docs/out.txt', 'new')\n" % (os.path.join(ROOT, "tools", "focus"), self.project))
        with hold_lock(os.path.join(self.project, "docs", "CURRENT_FOCUS.md")):
            proc = subprocess.Popen([sys.executable, script], stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL, env=self.env(), cwd=self.project)
            time.sleep(1.5)
            self.assertIsNone(proc.poll(), "put finished while another writer held the ledger lock")
            self.assertFalse(os.path.exists(os.path.join(self.project, "docs", "out.txt")))
        out, err = proc.communicate(timeout=30)
        self.assertEqual(proc.returncode, 0, err)
        self.assertEqual(read_file(os.path.join(self.project, "docs", "out.txt")), "new")

    def test_nested_put_inside_the_ledger_lock_does_not_deadlock(self):
        script = os.path.join(self.tmp, "nested.py")
        write_file(script, "import sys\nsys.path.insert(0, %r)\nimport pm_build\nwith pm_build.ledger_lock(%r):\n    pm_build.put(%r, 'docs/o.txt', 'n')\n" % (os.path.join(ROOT, "tools", "focus"), self.project, self.project))
        p = subprocess.run([sys.executable, script], capture_output=True, stdin=subprocess.DEVNULL, env=self.env(), cwd=self.project, timeout=30)
        self.assertEqual(p.returncode, 0, p.stderr)


if __name__ == "__main__":
    unittest.main()
