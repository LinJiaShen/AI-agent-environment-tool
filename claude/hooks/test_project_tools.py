import os
import shutil
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


class ProjectToolsTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="pt_")
        self.addCleanup(shutil.rmtree, self.root, True)
        os.environ["AGENT_PROJECT_DIR"] = self.root
        import bank_check
        import pat_router
        self.bank_check = bank_check
        self.pat_router = pat_router
        pat_router.AG = self.root

    def test_graph_check_runs_project_graph_lib(self):
        self.assertEqual(self.bank_check.graph_findings(self.root), [])
        write(os.path.join(self.root, "tools", "graphify", "graph_lib.py"), "def stale_findings():\n    return ['graph: docs/bank/graph/x is out of date']\n")
        self.assertEqual(self.bank_check.graph_findings(self.root), ["graph: docs/bank/graph/x is out of date"])

    def test_codemap_check_runs_project_builder(self):
        write(os.path.join(self.root, "tools", "codemap", "build.py"), "def source_hash(root):\n    return 'bbbb'\n")
        write(os.path.join(self.root, "docs", "bank", "codemap.html"), '<meta name="source-hash" content="aaaa">')
        found = [f for f in self.bank_check.bank_findings(self.root, None) if f.startswith("codemap:")]
        self.assertEqual(len(found), 1)
        self.assertIn("out of date", found[0])

    def test_card_lint_is_the_plugin_copy(self):
        write(os.path.join(self.root, "tools", "card_lint.py"), "def lint_text(text):\n    return [('FAIL', 'R9', 1, 'project copy must not be used')]\n")
        message = self.pat_router.check_card_lint({"tool_name": "Write", "tool_input": {"file_path": "x/CARD_T.md", "content": "flag on: seeds 180, 210, 240 = 6 runs\n"}})
        self.assertNotIn("R9", message[1] if isinstance(message, tuple) else message)
        self.assertIn("card_lint FAIL: R1", message)


class StateDirTests(unittest.TestCase):
    def test_boot_creates_the_state_dir(self):
        import agent_locate
        project = tempfile.mkdtemp(prefix="sd_")
        self.addCleanup(shutil.rmtree, project, True)
        fixture = os.path.join(HERE, "..", "..", "tests", "fixture", "agent_env.json")
        shutil.copy(fixture, os.path.join(project, "agent_env.json"))
        saved = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(saved)))
        os.environ["AGENT_ENV_FILE"] = os.path.join(project, "agent_env.json")
        self.assertEqual(os.path.abspath(agent_locate.boot()), os.path.abspath(project))
        self.assertTrue(os.path.isdir(os.path.join(project, ".agent_state")))

    def test_boot_reports_a_state_dir_that_cannot_be_created(self):
        import agent_locate
        project = tempfile.mkdtemp(prefix="sd_")
        self.addCleanup(shutil.rmtree, project, True)
        fixture = os.path.join(HERE, "..", "..", "tests", "fixture", "agent_env.json")
        shutil.copy(fixture, os.path.join(project, "agent_env.json"))
        write(os.path.join(project, ".agent_state"), "a file where the directory must be")
        saved = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(saved)))
        os.environ["AGENT_ENV_FILE"] = os.path.join(project, "agent_env.json")
        with self.assertRaises(SystemExit) as raised:
            agent_locate.boot()
        self.assertEqual(raised.exception.code, 2)


class RestampTests(unittest.TestCase):
    def test_restamp_rebuilds_the_codemap_with_the_projects_builder(self):
        import subprocess
        root = tempfile.mkdtemp(prefix="rs_")
        self.addCleanup(shutil.rmtree, root, True)
        for kind in ("decisions", "patterns", "architecture", "troubleshooting"):
            os.makedirs(os.path.join(root, "docs", "bank", kind))
        write(os.path.join(root, "docs", "bank", "codemap.html"), "<html></html>")
        write(os.path.join(root, "tools", "codemap", "build.py"), "def build(root):\n    return (0, 'project builder ran')\n")
        shutil.copy(os.path.join(HERE, "..", "..", "tests", "fixture", "agent_env.json"), os.path.join(root, "agent_env.json"))
        env = dict(os.environ, AGENT_ENV_FILE=os.path.join(root, "agent_env.json"), PYTHONUTF8="1")
        result = subprocess.run([sys.executable, os.path.join(HERE, "..", "..", "tools", "bank", "restamp.py"), "--all", "--root", root], capture_output=True, env=env)
        self.assertIn("codemap rebuilt: project builder ran", result.stdout.decode("utf-8"), result.stderr.decode("utf-8"))


class PatRouterProjectPolicyTests(unittest.TestCase):
    def project(self, pat_floor, repair_dirs):
        import json
        import subprocess
        root = tempfile.mkdtemp(prefix="pr_")
        self.addCleanup(shutil.rmtree, root, True)
        os.makedirs(os.path.join(root, "docs", "bank", "patterns"))
        with open(os.path.join(HERE, "..", "..", "tests", "fixture", "agent_env.json"), encoding="utf-8") as f:
            cfg = json.load(f)
        cfg["bank_min_count"]["PAT"] = pat_floor
        cfg["repair_dirs"] = repair_dirs
        write(os.path.join(root, "agent_env.json"), json.dumps(cfg))
        env = dict(os.environ, AGENT_ENV_FILE=os.path.join(root, "agent_env.json"), AGENT_PROJECT_DIR=root, AGENT_STATE_DIR=os.path.join(root, ".agent_state"), PYTHONUTF8="1")
        env.pop("ST_PAT_DIR", None)

        def run(payload):
            return subprocess.run([sys.executable, os.path.join(HERE, "run_hook.py"), "pat_router.py"], input=json.dumps(payload).encode("utf-8"), capture_output=True, env=env).returncode
        return root, run

    def test_empty_pat_dir_allows_only_when_the_project_requires_no_rules(self):
        bash = {"tool_name": "Bash", "tool_input": {"command": "ls"}}
        self.assertEqual(self.project(0, [])[1](bash), 0)
        self.assertEqual(self.project(12, [])[1](bash), 2)

    def test_repair_dirs_stay_editable_while_rules_are_broken(self):
        root, run = self.project(12, ["hook_source"])
        inside = {"tool_name": "Write", "tool_input": {"file_path": os.path.join(root, "hook_source", "pat_router.py"), "content": "x"}}
        outside = {"tool_name": "Write", "tool_input": {"file_path": os.path.join(root, "elsewhere.txt"), "content": "x"}}
        self.assertEqual(run(inside), 0)
        self.assertEqual(run(outside), 2)


if __name__ == "__main__":
    unittest.main()
