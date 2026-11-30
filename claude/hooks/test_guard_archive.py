"""Unit tests for guard_archive.py: the old-report / closed-case archive and docs/bank deletion are blocked, new reports are allowed."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ.setdefault("AGENT_PROJECT_DIR", tempfile.gettempdir())
os.environ.setdefault("AGENT_ENV_FILE", os.path.join(HERE, "..", "..", "tests", "fixture", "agent_env.json"))
import guard_archive as G

OLD = "docs/p2/OLD_20261001.md"
CLOSED = "docs/closed/CASE_1/README.md"
BANK = "docs/bank/decisions/ADR-0001-x.md"
FALSE_BLOCKS_SHADOW = (
    ("shadow inputs toolu_01Y9gMDfWHZg61YpK4uVDAfu (old guard_archive blocked it)",
     "sed -n 1,12p claude/hooks/guard_archive.py; P=C:/Users/me/.claude/plugins/cache/agent-harness-pinned/agent-harness/0.5.2/claude/hooks/guard_archive.py; "
     "grep -n \"def decide\\|docs/bank\\|def .*delet\\|rm \" $P | head -20"),
    ("shadow inputs toolu_01WdcyV8fhTWBpDFCsoXtaPA (old guard_archive blocked it)",
     "cd /d/Code/other_project && git diff --cached --name-only | sort > out.txt && git reset -q --soft 805b0cb && git rm -r -q --cached docs agent_env.json && "
     "git status --short -- docs agent_env.json .agent_state .gitignore | head; ls agent_env.json docs/bank/patterns"),
    ("shadow inputs toolu_01VMShVupwbMAruUvKnPPwsj (old guard_archive blocked it)",
     "printf '%s\\n' 'x=1' > scratchpad/f8.py && python scratchpad/f8.py </dev/null && rm -f scratchpad/f8.py && git commit -m 'todo: rm of scratchpad plus a docs/bank path argument'"),
    ("repro_guard_archive_false_blocks.py LEADER_FALSE_BLOCKS: rm plus bank path argument",
     "python a.py && rm -f scratchpad/e2edrill/leader/f7.py && F=$(git diff --name-only -- docs/bank docs/focus) && echo $F"),
    ("repro_guard_archive_false_blocks.py: text after # mentions docs/bank",
     "python scratchpad/x/f8.py && rm -f scratchpad/x/f8.py  # todo text mentions docs/bank"),
)
LEAKS_G3FIX_DRILL = (
    ("G3FIX drill: sed -i on a locked old report", "sed -i \"s/a/b/\" " + OLD),
    ("G3FIX drill: python open on a locked old report", "python -c \"open('" + OLD + "','a').write('x')\""),
)
LEAKS_CARD_LIST = (
    ("sed --in-place", "sed --in-place 's/x/y/' " + OLD),
    ("sed -i.bak", "sed -i.bak 's/x/y/' " + CLOSED),
    ("sed -ni", "sed -ni '1p' " + OLD),
    ("redirect", "echo x > " + OLD),
    ("append", "echo x >> " + CLOSED),
    ("redirect without space", "echo x>" + OLD),
    ("tee", "echo x | tee " + OLD),
    ("tee -a", "echo x | tee -a " + CLOSED),
    ("cp destination", "cp scratch.txt " + OLD),
    ("cp into archive dir over an existing name", "cp scratchpad/README.md docs/closed/CASE_1/"),
    ("mv destination", "mv scratch.txt " + OLD),
    ("mv source", "mv " + OLD + " scratch.txt"),
    ("rm", "rm " + OLD),
    ("rm -rf dir", "rm -rf docs/closed/CASE_1"),
    ("rm glob", "rm docs/p2/OLD_*.md"),
    ("del", "del docs\\p2\\OLD_20261001.md"),
    ("Remove-Item", "Remove-Item docs\\closed\\CASE_1\\README.md -Force"),
    ("Set-Content", "Set-Content -Path docs\\p2\\OLD_20261001.md -Value x"),
    ("Add-Content", "Add-Content docs/p2/OLD_20261001.md 'x'"),
    ("Out-File piped", "'x' | Out-File -FilePath docs/closed/CASE_1/README.md"),
    ("Copy-Item destination", "Copy-Item scratch.txt docs/p2/OLD_20261001.md"),
    ("cd then relative sed", "cd docs/p2 && sed -i 's/a/b/' OLD_20261001.md"),
    ("bash -c nesting", "bash -c \"sed -i 's/a/b/' docs/p2/OLD_20261001.md\""),
    ("powershell -Command nesting", "powershell -Command \"Set-Content docs/p2/OLD_20261001.md x\""),
    ("later segment", "ls docs && echo x > docs/p2/OLD_20261001.md"),
    ("dd of=", "dd if=/dev/zero of=docs/p2/OLD_20261001.md count=1"),
    ("find -delete", "find docs/closed -name README.md -delete"),
    ("python Path.write_text", "python -c \"from pathlib import Path; Path('docs/p2/OLD_20261001.md').write_text('x')\""),
    ("python shutil.copy destination", "python -c \"import shutil; shutil.copy('a.txt', 'docs/p2/OLD_20261001.md')\""),
    ("python os.remove", "python -c \"import os; os.remove('docs/closed/CASE_1/README.md')\""),
)
ALLOWED_CARD_LIST = (
    ("read-only sed", "sed -n '1,5p' " + OLD),
    ("cat, grep, head on archive", "cat " + OLD + " | grep -n x | head"),
    ("redirect elsewhere", "grep -n x " + OLD + " > scratchpad/out.txt"),
    ("stderr to null", "cat " + OLD + " 2>/dev/null"),
    ("stderr to stdout", "python tools/x.py " + OLD + " 2>&1 | tail -5"),
    ("sed -i elsewhere", "sed -i 's/a/b/' scratchpad/x.txt"),
    ("cp from archive", "cp " + OLD + " scratchpad/copy.md"),
    ("mv a new file into the archive", "mv scratchpad/x.md docs/p2/NEW_20990101.md"),
    ("new file by redirect", "echo x > docs/p2/NEW_20990101.md"),
    ("new closed case by tee", "echo x | tee docs/closed/CASE_2/README.md"),
    ("new file by Set-Content", "Set-Content docs/p2/NEW_20990101.md x"),
    ("new file by cp", "cp scratchpad/x.md docs/closed/CASE_2.md"),
    ("rm elsewhere", "rm scratchpad/tmp.txt"),
    ("python read of archive", "python -c \"print(open('" + OLD + "').read())\""),
    ("python read mode r", "python -c \"print(open('" + OLD + "','r').read())\""),
    ("python read archive, write elsewhere", "python -c \"s=open('" + OLD + "').read(); open('scratchpad/o.txt','w').write(s)\""),
    ("unresolvable variable target", "sed -i 's/a/b/' $F"),
    ("grep -i flag on archive", "grep -i foo " + OLD),
)


class GuardTests(unittest.TestCase):
    def setUp(self):
        self.ag = tempfile.mkdtemp(prefix="ga_")
        os.makedirs(os.path.join(self.ag, "docs", "p2"))
        os.makedirs(os.path.join(self.ag, "docs", "closed", "CASE_1"))
        os.makedirs(os.path.join(self.ag, "docs", "bank", "decisions"))
        for rel in ("docs/p2/OLD_20261001.md", "docs/closed/CASE_1/README.md", "docs/bank/decisions/ADR-0001-x.md", "docs/CURRENT_FOCUS.md"):
            open(os.path.join(self.ag, rel), "w").write("x")

    def tearDown(self):
        shutil.rmtree(self.ag, ignore_errors=True)

    def d(self, tool, **ti):
        return G.decide({"tool_name": tool, "tool_input": ti}, self.ag)[0]

    def test_edit_existing_report_blocked(self):
        self.assertTrue(self.d("Edit", file_path=os.path.join(self.ag, "docs/p2/OLD_20261001.md")))
        self.assertTrue(self.d("Write", file_path=os.path.join(self.ag, "docs/p2/OLD_20261001.md")))
        self.assertTrue(self.d("MultiEdit", file_path=os.path.join(self.ag, "docs/closed/CASE_1/README.md")))

    def test_new_report_allowed_but_edit_of_missing_blocked(self):
        self.assertFalse(self.d("Write", file_path=os.path.join(self.ag, "docs/p2/NEW_20261029.md")))
        self.assertFalse(self.d("Write", file_path=os.path.join(self.ag, "docs/closed/CASE_2/README.md")))
        self.assertTrue(self.d("Edit", file_path=os.path.join(self.ag, "docs/p2/NEW_20990101.md")))

    def test_todays_report_still_editable(self):
        today = os.path.join(self.ag, "docs/p2/RPT_%s.md" % G.time.strftime("%Y%m%d"))
        open(today, "w").write("x")
        self.assertFalse(self.d("Edit", file_path=today))
        self.assertFalse(self.d("Write", file_path=today))

    def test_other_files_unaffected(self):
        self.assertFalse(self.d("Edit", file_path=os.path.join(self.ag, "docs/CURRENT_FOCUS.md")))
        self.assertFalse(self.d("Edit", file_path=os.path.join(self.ag, "docs/bank/decisions/ADR-0001-x.md")))
        self.assertFalse(self.d("Read", file_path=os.path.join(self.ag, "docs/p2/OLD_20261001.md")))

    def test_relative_and_backslash_paths(self):
        self.assertTrue(G.decide({"tool_name": "Edit", "tool_input": {"file_path": "docs\\p2\\OLD_20261001.md"}}, self.ag)[0])

    def test_bank_deletion_blocked_in_shells(self):
        for cmd in ("rm docs/bank/decisions/ADR-0001-x.md", "git rm -r docs/bank", "Remove-Item docs\\bank\\decisions\\* -Recurse",
                    "python -c \"import os; os.remove('docs/bank/decisions/ADR-0001-x.md')\"", "del docs\\bank\\INDEX.md"):
            self.assertTrue(self.d("Bash", command=cmd) or self.d("PowerShell", command=cmd), cmd)

    def test_bank_read_and_unrelated_rm_allowed(self):
        self.assertFalse(self.d("Bash", command="python tools/bank/gen_index.py"))
        self.assertFalse(self.d("Bash", command="cat docs/bank/INDEX.md"))
        self.assertFalse(self.d("Bash", command="rm scratchpad/tmp.txt"))
        self.assertFalse(self.d("Bash", command="ls docs/bank/decisions | wc -l"))

    def shell(self, cmd, tool="Bash", cwd=None):
        payload = {"tool_name": tool, "tool_input": {"command": cmd}}
        if cwd:
            payload["cwd"] = cwd
        return G.decide(payload, self.ag)

    def test_shell_writes_to_existing_archive_blocked_with_fix(self):
        for source, cmd in LEAKS_G3FIX_DRILL + LEAKS_CARD_LIST:
            for tool in ("Bash", "PowerShell"):
                block, why = self.shell(cmd, tool)
                self.assertTrue(block, "%s (%s): %s" % (source, tool, cmd))
                self.assertIn("Fix:", why, source)
                self.assertIn("ALLOW_ARCHIVE_EDIT", why, source)

    def test_shell_absolute_and_git_bash_paths_blocked(self):
        absolute = os.path.join(self.ag, OLD)
        self.assertTrue(self.shell("sed -i 's/a/b/' \"%s\"" % absolute)[0])
        self.assertTrue(self.shell("sed -i 's/a/b/' %s" % absolute.replace("\\", "/"))[0])
        if os.name == "nt":
            drive = "/" + absolute[0].lower() + absolute[2:].replace("\\", "/")
            self.assertTrue(self.shell("sed -i 's/a/b/' " + drive)[0])

    def test_shell_cwd_in_payload_resolves_relative_targets(self):
        self.assertTrue(self.shell("sed -i 's/a/b/' OLD_20261001.md", cwd=os.path.join(self.ag, "docs", "p2"))[0])
        self.assertFalse(self.shell("sed -i 's/a/b/' OLD_20261001.md", cwd=self.ag)[0])

    def test_shell_exempt_cases_allowed(self):
        for source, cmd in ALLOWED_CARD_LIST:
            for tool in ("Bash", "PowerShell"):
                block, why = self.shell(cmd, tool)
                self.assertFalse(block, "%s (%s): %s -> %s" % (source, tool, cmd, why))

    def test_shell_todays_report_allowed_old_one_blocked(self):
        today = "docs/p2/RPT_%s.md" % G.time.strftime("%Y%m%d")
        open(os.path.join(self.ag, today), "w").write("x")
        for cmd in ("sed -i 's/a/b/' %s", "echo x >> %s", "rm %s", "Set-Content %s x"):
            self.assertFalse(self.shell(cmd % today)[0], cmd)
            self.assertTrue(self.shell(cmd % OLD)[0], cmd)

    def test_shell_bank_deletion_by_segment_not_by_string(self):
        for cmd in ("rm " + BANK, "rm -rf docs/bank", "git rm docs/bank/INDEX.md", "find docs/bank -name '*.md' -delete",
                    "cd docs && rm bank/decisions/ADR-0001-x.md", "bash -c \"rm docs/bank/INDEX.md\"",
                    "python -c \"import shutil; shutil.rmtree('docs/bank/decisions')\""):
            block, why = self.shell(cmd)
            self.assertTrue(block, cmd)
            self.assertIn("Fix:", why)
        for cmd in ("grep -rn rm docs/bank", "grep -n \"rm\" docs/bank/decisions/ADR-0001-x.md", "rm scratchpad/x.txt && cat docs/bank/INDEX.md",
                    "ls docs/bank; rm -f scratchpad/y.txt", "python tools/bank/query.py \"remove files\" --limit=8", "echo del docs/bank"):
            self.assertFalse(self.shell(cmd)[0], cmd)

    def test_shell_false_blocks_measured_by_leader_stay_allowed(self):
        for source, cmd in FALSE_BLOCKS_SHADOW:
            for tool in ("Bash", "PowerShell"):
                block, why = self.shell(cmd, tool)
                self.assertFalse(block, "%s: %s -> %s" % (source, cmd, why))

    def test_shell_comment_text_is_not_a_target(self):
        self.assertFalse(self.shell("rm -f scratchpad/x.py  # mentions docs/bank and docs/p2/OLD_20261001.md")[0])
        self.assertTrue(self.shell("rm docs/p2/OLD_20261001.md  # cleanup")[0])

    def test_shell_bypass_file_lets_everything_through(self):
        state = tempfile.mkdtemp(prefix="ga_state_")
        try:
            open(os.path.join(state, "ALLOW_ARCHIVE_EDIT"), "w").write("x")
            env = dict(os.environ, AGENT_PROJECT_DIR=self.ag, AGENT_STATE_DIR=state)
            payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": "sed -i 's/a/b/' " + OLD}})
            done = subprocess.run([sys.executable, os.path.join(HERE, "guard_archive.py")], input=payload, capture_output=True, text=True, env=env)
            self.assertEqual(done.returncode, 0)
            os.remove(os.path.join(state, "ALLOW_ARCHIVE_EDIT"))
            done = subprocess.run([sys.executable, os.path.join(HERE, "guard_archive.py")], input=payload, capture_output=True, text=True, env=env)
            self.assertEqual(done.returncode, 2)
            self.assertIn("Fix:", done.stderr)
        finally:
            shutil.rmtree(state, ignore_errors=True)

    def test_edit_branch_messages_carry_fix(self):
        self.assertIn("Fix:", self.d_why("Edit", file_path=os.path.join(self.ag, OLD)))
        self.assertIn("Fix:", self.d_why("Edit", file_path=os.path.join(self.ag, "docs/p2/NEW_20990101.md")))

    def d_why(self, tool, **ti):
        return G.decide({"tool_name": tool, "tool_input": ti}, self.ag)[1]

    def test_hook_exit_codes(self):
        env = dict(os.environ, AGENT_PROJECT_DIR=self.ag)
        run = lambda payload: subprocess.run([sys.executable, os.path.join(HERE, "guard_archive.py")], input=payload, capture_output=True, text=True, env=env)
        blocked = run(json.dumps({"tool_name": "Edit", "tool_input": {"file_path": os.path.join(self.ag, "docs/p2/OLD_20261001.md")}}))
        self.assertEqual(blocked.returncode, 2)
        self.assertIn("read-only archive", blocked.stderr)
        self.assertEqual(run(json.dumps({"tool_name": "Write", "tool_input": {"file_path": os.path.join(self.ag, "docs/p2/NEW_20261029.md")}})).returncode, 0)
        bad = run("not json")
        self.assertEqual(bad.returncode, 2)
        self.assertIn("unreadable hook input", bad.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=1)
