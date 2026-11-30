import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN = os.environ.get("STOPSCOPE_PLUGIN_ROOT") or os.path.abspath(os.path.join(HERE, ".."))
FIXTURE_ENV = os.path.join(HERE, "fixture", "agent_env.json")
CHILD_ENV_DROP = ("AGENT_ENV_FILE", "CLAUDE_PROJECT_DIR", "AGENT_PROJECT_DIR", "AGENT_STATE_DIR", "HOOK_METRICS_FILE", "HARNESS_PLUGIN_ROOT")

GRAPH_LIB = '''import hashlib
import os

AG = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
SCOPES = {"s1": {"components": ["c"]}}
TOOL_FILES = []


def load_cfg():
    return {}


def component_cfg(cfg, name):
    return name


def list_component_files(c):
    return [(n, os.path.join(AG, "tools", n)) for n in ("a.py", "c.py")]


def source_hash():
    h = hashlib.sha256()
    for _, p in list_component_files(None):
        with open(p, "rb") as f:
            h.update(f.read())
    return h.hexdigest()[:16]


def stale_findings():
    import json
    with open(os.path.join(AG, "docs", "bank", "graph", "s1", "meta.json"), encoding="utf-8") as f:
        have = json.load(f)["source_hash"]
    if have != source_hash():
        return ["graph: docs/bank/graph/s1 is out of date (source files changed) -> run: python tools/graphify/build_all.py --scope s1"]
    return []
'''

TRB = '''---
id: TRB-0001
title: b trap
status: active
date: 2026-11-20
sources:
  - tools/b.py
code_refs:
  - tools/b.py@%s
verified_by: test
truth_tree: none
---
## Symptoms
x
## Diagnostics
x
## Fix
x
## Affected Versions
x
## Prevention
x
## Related
x
'''


CLOCK = [time.time()]


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    CLOCK[0] += 2
    os.utime(path, (CLOCK[0], CLOCK[0]))


def sha16(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()[:16]


def child_env(**extra):
    env = {k: v for k, v in os.environ.items() if k not in CHILD_ENV_DROP}
    env.update(PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
    env.update(extra)
    return env


def git(project, *args):
    subprocess.run(["git", "-C", project] + list(args), check=True, capture_output=True, stdin=subprocess.DEVNULL)


def transcript_line(project, name, tool_input, seconds_ago=None):
    entry = {"type": "assistant", "cwd": project, "message": {"content": [{"type": "tool_use", "id": "t", "name": name, "input": tool_input}]}}
    if seconds_ago is not None:
        entry["timestamp"] = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(time.time() - seconds_ago))
    return json.dumps(entry)


class StopScope(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="stopscope_t_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.project = os.path.join(self.tmp, "proj")
        self.metrics = os.path.join(self.tmp, "metrics.jsonl")
        self.transcript = os.path.join(self.tmp, "session.jsonl")
        os.makedirs(self.project)
        shutil.copy(FIXTURE_ENV, os.path.join(self.project, "agent_env.json"))
        write(os.path.join(self.project, ".gitignore"), ".agent_state/\n")
        write(os.path.join(self.project, "tools", "a.py"), "A = 1\n")
        write(os.path.join(self.project, "tools", "b.py"), "B = 1\n")
        write(os.path.join(self.project, "tools", "graphify", "graph_lib.py"), GRAPH_LIB)
        write(os.path.join(self.project, "tools", "c.py"), "C = 1\n")
        built = hashlib.sha256()
        for name in ("a.py", "c.py"):
            with open(os.path.join(self.project, "tools", name), "rb") as f:
                built.update(f.read())
        write(os.path.join(self.project, "docs", "bank", "graph", "s1", "meta.json"), json.dumps({"source_hash": built.hexdigest()[:16]}))
        write(os.path.join(self.project, "docs", "bank", "troubleshooting", "TRB-0001-b.md"), TRB % sha16(os.path.join(self.project, "tools", "b.py")))
        env_file = os.path.join(self.project, "agent_env.json")
        subprocess.run([sys.executable, os.path.join(PLUGIN, "tools", "bank", "gen_index.py")], cwd=self.project, check=True, capture_output=True,
                       stdin=subprocess.DEVNULL, env=child_env(AGENT_ENV_FILE=env_file, CLAUDE_PROJECT_DIR=self.project))
        git(self.project, "init", "-q")
        git(self.project, "config", "user.name", "t")
        git(self.project, "config", "user.email", "t@local")
        git(self.project, "add", "-A")
        git(self.project, "commit", "-q", "-m", "base")
        self.session_lines = []

    def path(self, *parts):
        return os.path.join(self.project, *parts)

    def commit_all(self, message="more"):
        git(self.project, "add", "-A")
        git(self.project, "commit", "-q", "-m", message)

    def session_does(self, name, tool_input, seconds_ago=None):
        self.session_lines.append(transcript_line(self.project, name, tool_input, seconds_ago))

    def stop(self, hook="bank_check.py", transcript=True):
        payload = {"hook_event_name": "Stop"}
        if transcript:
            write(self.transcript, "\n".join(self.session_lines) + "\n")
            payload["transcript_path"] = self.transcript
        else:
            payload["transcript_path"] = os.path.join(self.tmp, "absent.jsonl")
        if os.path.exists(self.metrics):
            os.remove(self.metrics)
        launcher = os.path.join(PLUGIN, "claude", "hooks", "run_hook.py")
        p = subprocess.run([sys.executable, launcher, hook], input=json.dumps(payload).encode("utf-8"), capture_output=True, cwd=self.project,
                           env=child_env(CLAUDE_PROJECT_DIR=self.project, HOOK_METRICS_FILE=self.metrics), timeout=120)
        decisions = []
        if os.path.exists(self.metrics):
            with open(self.metrics, encoding="utf-8") as f:
                decisions = [json.loads(ln)["decision"] for ln in f if ln.strip()]
        return p.returncode, p.stderr.decode("utf-8", "replace"), decisions

    def test_control_clean_project_passes(self):
        rc, err, decisions = self.stop()
        self.assertEqual((rc, decisions), (0, ["allow"]), err)

    def test_a_others_uncommitted_change_that_stales_the_graph_only_warns(self):
        write(self.path("tools", "a.py"), "A = 2\n")
        rc, err, decisions = self.stop()
        self.assertEqual(rc, 0, err)
        self.assertIn("[warn:", err)
        self.assertIn("graph: docs/bank/graph/s1 is out of date", err)
        self.assertEqual(decisions, ["warn"])

    def test_b_a_file_this_session_edited_still_blocks(self):
        write(self.path("tools", "a.py"), "A = 2\n")
        self.session_does("Edit", {"file_path": self.path("tools", "a.py"), "old_string": "1", "new_string": "2"})
        rc, err, decisions = self.stop()
        self.assertEqual(rc, 2, err)
        self.assertIn("[block: this session edited tools/a.py]", err)
        self.assertEqual(decisions, ["block"])

    def test_a2_old_session_edit_of_an_unchanged_source_does_not_hide_the_cause(self):
        self.session_does("Edit", {"file_path": self.path("tools", "c.py"), "old_string": "0", "new_string": "1"})
        write(self.path("tools", "a.py"), "A = 2\n")
        rc, err, decisions = self.stop()
        self.assertEqual(rc, 0, err)
        self.assertEqual(decisions, ["warn"])

    def test_a3_one_committed_and_one_uncommitted_cause_blocks(self):
        write(self.path("tools", "c.py"), "C = 2\n")
        self.commit_all()
        write(self.path("tools", "a.py"), "A = 2\n")
        rc, err, decisions = self.stop()
        self.assertEqual(rc, 2, err)
        self.assertIn("[block: no uncommitted change explains it", err)

    def test_a4_session_edit_already_committed_then_someone_else_dirties_it_warns(self):
        self.session_does("Edit", {"file_path": self.path("tools", "a.py")}, seconds_ago=3600)
        write(self.path("tools", "a.py"), "A = 3\n")
        self.commit_all()
        write(self.path("tools", "a.py"), "A = 4\n")
        rc, err, decisions = self.stop()
        self.assertEqual(rc, 0, err)
        self.assertEqual(decisions, ["warn"])

    def test_a5_session_edit_after_the_last_commit_blocks(self):
        write(self.path("tools", "a.py"), "A = 3\n")
        self.commit_all()
        self.session_does("Edit", {"file_path": self.path("tools", "a.py")}, seconds_ago=-60)
        write(self.path("tools", "a.py"), "A = 4\n")
        rc, err, decisions = self.stop()
        self.assertEqual(rc, 2, err)
        self.assertIn("[block: this session edited tools/a.py]", err)

    def test_c_committed_lag_blocks(self):
        write(self.path("tools", "a.py"), "A = 2\n")
        self.commit_all()
        rc, err, decisions = self.stop()
        self.assertEqual(rc, 2, err)
        self.assertIn("[block: no uncommitted change explains it", err)
        self.assertEqual(decisions, ["block"])

    def test_d_unreadable_transcript_blocks(self):
        write(self.path("tools", "a.py"), "A = 2\n")
        rc, err, decisions = self.stop(transcript=False)
        self.assertEqual(rc, 2, err)
        self.assertIn("[block: this session's transcript is unreadable", err)
        self.assertEqual(decisions, ["block"])

    def test_e_unattributable_finding_blocks(self):
        write(self.path("docs", "bank", "INDEX.md"), "tampered by someone else\n")
        rc, err, decisions = self.stop()
        self.assertEqual(rc, 2, err)
        self.assertIn("INDEX.md differs", err)
        self.assertIn("[block: cannot tell which files caused it]", err)
        self.assertEqual(decisions, ["block"])

    def test_f_trb_code_ref_dirtied_by_someone_else_only_warns(self):
        write(self.path("tools", "b.py"), "B = 2\n")
        rc, err, decisions = self.stop()
        self.assertEqual(rc, 0, err)
        self.assertIn("troubleshooting: TRB-0001 references tools/b.py which changed", err)
        self.assertIn("[warn:", err)
        self.assertEqual(decisions, ["warn"])

    def test_f2_trb_code_ref_edited_by_this_session_blocks(self):
        write(self.path("tools", "b.py"), "B = 2\n")
        self.session_does("Write", {"file_path": "tools/b.py", "content": "B = 2\n"})
        rc, err, decisions = self.stop()
        self.assertEqual(rc, 2, err)
        self.assertIn("[block: this session edited tools/b.py]", err)

    def test_g_bash_sed_in_place_counts_as_touched(self):
        write(self.path("tools", "a.py"), "A = 2\n")
        self.session_does("Bash", {"command": "sed -i 's/1/2/' tools/a.py"})
        rc, err, decisions = self.stop()
        self.assertEqual(rc, 2, err)
        self.assertIn("[block: this session edited tools/a.py]", err)
        self.assertEqual(decisions, ["block"])

    def test_g2_bash_cd_then_relative_redirect_counts_as_touched(self):
        write(self.path("tools", "a.py"), "A = 2\n")
        self.session_does("Bash", {"command": "cd tools && echo 'A = 2' > a.py"})
        rc, err, decisions = self.stop()
        self.assertEqual(rc, 2, err)
        self.assertIn("[block: this session edited tools/a.py]", err)

    def test_g3_a_read_only_bash_command_does_not_count(self):
        write(self.path("tools", "a.py"), "A = 2\n")
        self.session_does("Bash", {"command": "cat tools/a.py | head -3 && grep -n A tools/a.py"})
        rc, err, decisions = self.stop()
        self.assertEqual(rc, 0, err)
        self.assertEqual(decisions, ["warn"])

    def test_subagent_edit_counts_as_touched(self):
        write(self.path("tools", "a.py"), "A = 2\n")
        sub = os.path.join(self.tmp, "session", "subagents")
        write(os.path.join(sub, "agent-1.jsonl"), transcript_line(self.project, "Edit", {"file_path": self.path("tools", "a.py")}) + "\n")
        rc, err, decisions = self.stop()
        self.assertEqual(rc, 2, err)
        self.assertIn("[block: this session edited tools/a.py]", err)

    def test_check_mode_lists_everything_and_marks_warnings(self):
        write(self.path("tools", "a.py"), "A = 2\n")
        write(self.transcript, "\n")
        launcher = os.path.join(PLUGIN, "claude", "hooks", "run_hook.py")
        env = child_env(CLAUDE_PROJECT_DIR=self.project, HOOK_METRICS_FILE=self.metrics)
        plain = subprocess.run([sys.executable, launcher, "bank_check.py"], capture_output=True, cwd=self.project, env=env, stdin=subprocess.DEVNULL, timeout=120)
        self.assertIn("out of date", plain.stdout.decode("utf-8", "replace") + plain.stderr.decode("utf-8", "replace"))
        env = child_env(CLAUDE_PROJECT_DIR=self.project, AGENT_PROJECT_DIR=self.project, AGENT_ENV_FILE=self.path("agent_env.json"), AGENT_STATE_DIR=self.path(".agent_state"))
        direct = [sys.executable, os.path.join(PLUGIN, "claude", "hooks", "bank_check.py"), "--check"]
        no_scope = subprocess.run(direct, capture_output=True, cwd=self.project, env=env, stdin=subprocess.DEVNULL, timeout=120)
        self.assertEqual(no_scope.returncode, 1)
        self.assertNotIn("[warn:", no_scope.stdout.decode("utf-8", "replace"))
        scoped = subprocess.run(direct + ["--transcript", self.transcript], capture_output=True, cwd=self.project, env=env, stdin=subprocess.DEVNULL, timeout=120)
        self.assertEqual(scoped.returncode, 0, scoped.stderr)
        self.assertIn("[warn:", scoped.stdout.decode("utf-8", "replace"))


class DocsScope(StopScope):
    REPORT = "FOO_20261120.md"

    def setUp(self):
        super().setUp()
        write(self.path("docs", "CURRENT_FOCUS.md"), "# focus\nFOO_20261120 is named here\n")
        for name in ("WAITING.md", "DECIDED.md", "PARKED.md"):
            write(self.path("docs", "focus", name), "")
        write(self.path("docs", "agentenv", "REPORT_INDEX.tsv"), "FOO_20261120.md\n")
        write(self.path("docs", "p2", ".keep"), "")
        self.commit_all("docs skeleton")
        write(self.path("docs", "p2", self.REPORT), "# FOO\n\nno result section here\n")

    test_control_clean_project_passes = None
    test_a_others_uncommitted_change_that_stales_the_graph_only_warns = None
    test_b_a_file_this_session_edited_still_blocks = None
    test_a4_session_edit_already_committed_then_someone_else_dirties_it_warns = None
    test_a5_session_edit_after_the_last_commit_blocks = None
    test_a2_old_session_edit_of_an_unchanged_source_does_not_hide_the_cause = None
    test_a3_one_committed_and_one_uncommitted_cause_blocks = None
    test_c_committed_lag_blocks = None
    test_d_unreadable_transcript_blocks = None
    test_e_unattributable_finding_blocks = None
    test_f_trb_code_ref_dirtied_by_someone_else_only_warns = None
    test_f2_trb_code_ref_edited_by_this_session_blocks = None
    test_g_bash_sed_in_place_counts_as_touched = None
    test_g2_bash_cd_then_relative_redirect_counts_as_touched = None
    test_g3_a_read_only_bash_command_does_not_count = None
    test_subagent_edit_counts_as_touched = None
    test_check_mode_lists_everything_and_marks_warnings = None

    def test_h_report_in_progress_by_someone_else_only_warns(self):
        rc, err, decisions = self.stop("docs_freshness.py")
        self.assertEqual(rc, 0, err)
        self.assertIn("no `## Result` section", err)
        self.assertIn("[warn:", err)
        self.assertEqual(decisions, ["warn"])

    def test_i_report_this_session_wrote_blocks(self):
        self.session_does("Write", {"file_path": self.path("docs", "p2", self.REPORT), "content": "x"})
        rc, err, decisions = self.stop("docs_freshness.py")
        self.assertEqual(rc, 2, err)
        self.assertIn("[block: this session edited docs/p2/%s]" % self.REPORT, err)
        self.assertEqual(decisions, ["block"])

    def test_j_committed_report_blocks(self):
        self.commit_all("report")
        rc, err, decisions = self.stop("docs_freshness.py")
        self.assertEqual(rc, 2, err)
        self.assertIn("[block: no uncommitted change explains it", err)

    def test_l_generated_columns_follow_the_latest_report_file(self):
        write(self.path("tools", "focus", "pm_build.py"), "def focus_cells(ag):\n    return {'L-07': ('S', 'FOO_20261120')}\n")
        write(self.path("docs", "CURRENT_FOCUS.md"), "# focus\nFOO_20261120 is named here\n| L-07 | title | old | next | who | OLD_20261119 |\n")
        rc, err, decisions = self.stop("docs_freshness.py")
        generated = [ln for ln in err.splitlines() if "generated columns" in ln]
        self.assertEqual(len(generated), 1, err)
        self.assertIn("[warn:", generated[0])
        self.assertEqual(rc, 0, err)
        self.commit_all("report")
        rc, err, decisions = self.stop("docs_freshness.py")
        self.assertEqual(rc, 2, err)
        self.assertIn("[block: no uncommitted change explains it", [ln for ln in err.splitlines() if "generated columns" in ln][0])

    def test_k_ledger_finding_is_never_scoped(self):
        write(self.path("docs", "focus", "WAITING.md"), "### W-01 question\n")
        rc, err, decisions = self.stop("docs_freshness.py")
        self.assertEqual(rc, 2, err)
        self.assertIn("[block: cannot tell which files caused it]", err)


if __name__ == "__main__":
    unittest.main()
