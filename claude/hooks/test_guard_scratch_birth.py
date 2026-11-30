import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
HOOK = os.path.join(HERE, "guard_scratch_birth.py")
GOOD = json.dumps({"card": "CARD_T_20261112", "purpose": "probe", "created": "2026-11-12", "expires": ""})


class Env(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="birth_t_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.ag = os.path.join(self.tmp, "ag").replace("\\", "/")
        os.makedirs(self.ag + "/scratchpad/known")
        with open(self.ag + "/scratchpad/known/_MANIFEST.json", "w") as f:
            f.write(GOOD)
        os.makedirs(self.ag + "/scratchpad/legacy")
        os.makedirs(self.ag + "/scratchpad/_quarantine/20261112")
        self.env = dict(os.environ, AGENT_PROJECT_DIR=self.ag, HOOK_METRICS_FILE=os.path.join(self.tmp, "m.jsonl"))

    def run_hook(self, tool, tool_input, cwd=None, raw=None):
        payload = raw if raw is not None else json.dumps({"tool_name": tool, "tool_input": tool_input, "cwd": cwd or self.ag}).encode("utf-8")
        p = subprocess.run([sys.executable, HOOK], input=payload, capture_output=True, env=self.env)
        return p.returncode, p.stderr.decode("utf-8", "replace")

    def bash(self, cmd, cwd=None):
        return self.run_hook("Bash", {"command": cmd}, cwd)

    def blocked(self, tool, tool_input, cwd=None):
        rc, err = self.run_hook(tool, tool_input, cwd)
        self.assertEqual(rc, 2, "should block %r\n%s" % (tool_input, err))
        self.assertIn("_MANIFEST.json", err)
        return err

    def allowed(self, tool, tool_input, cwd=None):
        rc, err = self.run_hook(tool, tool_input, cwd)
        self.assertEqual(rc, 0, "should allow %r\n%s" % (tool_input, err))


class FileTools(Env):
    def test_new_top_level_directory_without_manifest_is_blocked_with_the_template(self):
        err = self.blocked("Write", {"file_path": self.ag + "/scratchpad/expA/base0/runs/x.csv", "content": "a\n"})
        self.assertIn('"card"', err)
        self.assertIn("scratchpad/expA", err)

    def test_manifest_first_then_files(self):
        self.allowed("Write", {"file_path": self.ag + "/scratchpad/newrun/_MANIFEST.json", "content": GOOD})
        os.makedirs(self.ag + "/scratchpad/newrun")
        with open(self.ag + "/scratchpad/newrun/_MANIFEST.json", "w") as f:
            f.write(GOOD)
        self.allowed("Write", {"file_path": self.ag + "/scratchpad/newrun/sub/out.csv", "content": "a\n"})
        self.allowed("Edit", {"file_path": self.ag + "/scratchpad/known/notes.txt", "old_string": "a", "new_string": "b"})

    def test_agent_cannot_create_the_allow_file(self):
        name = "ALLOW_SCRATCH" + "_BIRTH"
        for tool, ti in (("Write", {"file_path": "D:/x/claude/hooks/" + name, "content": ""}),
                         ("Bash", {"command": "touch claude/hooks/" + name}),
                         ("PowerShell", {"command": "New-Item claude\\hooks\\" + name})):
            rc, err = self.run_hook(tool, ti)
            self.assertEqual(rc, 2, err)
            self.assertIn("only the project owner", err)

    def test_invalid_manifest_content_is_blocked(self):
        for content in ("{not json", json.dumps({"card": "C", "purpose": "p"}), json.dumps({"card": "C", "purpose": "p", "created": "2026-11-12", "expires": "", "baseline": True}),
                        json.dumps({"card": "C", "purpose": "", "created": "2026-11-12", "expires": ""})):
            self.blocked("Write", {"file_path": self.ag + "/scratchpad/newrun/_MANIFEST.json", "content": content})

    def test_existing_directory_without_manifest_is_blocked_too(self):
        self.blocked("Write", {"file_path": self.ag + "/scratchpad/legacy/a.txt", "content": "a\n"})

    def test_exempt_and_unrelated_paths(self):
        self.allowed("Write", {"file_path": self.ag + "/scratchpad/_quarantine/20261112/manifest.json", "content": "{}"})
        self.allowed("Write", {"file_path": self.ag + "/scratchpad/top_level_file.py", "content": "x=1\n"})
        self.allowed("Write", {"file_path": self.ag + "/docs/p2/REPORT_20261112.md", "content": "x\n"})
        self.allowed("Write", {"file_path": "D:/elsewhere/scratchpad/new/a.txt", "content": "x\n"})
        self.allowed("Read", {"file_path": self.ag + "/scratchpad/expA/a.txt"})

    def test_relative_path_follows_cwd(self):
        self.blocked("Write", {"file_path": "scratchpad/fresh/a.txt", "content": "x"}, cwd=self.ag)
        self.allowed("Write", {"file_path": "scratchpad/fresh/a.txt", "content": "x"}, cwd=self.tmp)


class ShellTools(Env):
    def test_creating_a_new_top_directory_is_blocked(self):
        for cmd in ("mkdir -p scratchpad/newdir", "mkdir scratchpad/newdir/sub", "cp a.csv scratchpad/newdir/a.csv", "python tools/x.py --out scratchpad/newrun/",
                    "echo x > scratchpad/newdir/log.txt", "mv scratchpad/known/a scratchpad/elsewhere/a", "cd " + self.ag + " && python t.py > " + self.ag + "/scratchpad/abs_new/o.txt"):
            rc, err = self.bash(cmd)
            self.assertEqual(rc, 2, cmd)
            self.assertIn("_MANIFEST.json", err)
        rc, err = self.run_hook("PowerShell", {"command": "New-Item -ItemType Directory scratchpad\\newps"})
        self.assertEqual(rc, 2, err)
        rc, err = self.run_hook("PowerShell", {"command": "Set-Content -Path scratchpad\\newps\\a.txt -Value x"})
        self.assertEqual(rc, 2, err)

    def test_manifest_in_the_same_command_or_existing_manifest_passes(self):
        for cmd in ("mkdir -p scratchpad/newdir && echo '{}' > scratchpad/newdir/_MANIFEST.json", "cp a.csv scratchpad/known/a.csv", "python x.py --out scratchpad/known/runs/",
                    "python x.py --out " + self.ag + "/scratchpad/known/runs/"):
            rc, err = self.bash(cmd)
            self.assertEqual(rc, 0, "%s\n%s" % (cmd, err))

    def test_reads_other_trees_and_non_directories_pass(self):
        for cmd in ("ls scratchpad/nothing/", "grep -r foo scratchpad/nothing/", "cat scratchpad/nothing/a.txt", "cd scratchpad/nothing/ && ls", "python x.py --exe scratchpad/tool.exe",
                    "rm -rf scratchpad/gone/", "ssh host1 'ls /root/work/scratchpad/new/'", "echo done", "python x.py --out /home/u/scratchpad/new/"):
            rc, err = self.bash(cmd)
            self.assertEqual(rc, 0, "%s\n%s" % (cmd, err))
        rc, err = self.bash("python x.py --out scratchpad/new/", cwd=self.tmp)
        self.assertEqual(rc, 0, err)

    def test_redirect_after_a_read_head_is_a_write(self):
        rc, err = self.bash("cat a.txt > scratchpad/viacat/a.txt")
        self.assertEqual(rc, 2, err)


class FailClosed(Env):
    def test_unreadable_or_wrong_shaped_input_blocks(self):
        for raw in (b"not json", b"[1, 2]", b"\xff\xfe"):
            rc, err = self.run_hook(None, None, raw=raw)
            self.assertEqual(rc, 2, raw)
            self.assertIn("unreadable hook input", err)

    def test_internal_error_blocks_loudly(self):
        code = "import sys; sys.path.insert(0, %r); import guard_scratch_birth as g; g.shell_verdict = lambda *a: 1 / 0; sys.exit(g.main())" % HERE
        p = subprocess.run([sys.executable, "-c", code], input=json.dumps({"tool_name": "Bash", "tool_input": {"command": "mkdir scratchpad/a"}, "cwd": self.ag}).encode(),
                           capture_output=True, env=self.env)
        self.assertEqual(p.returncode, 2)
        self.assertIn("could not run (ZeroDivisionError", p.stderr.decode("utf-8", "replace"))

    def test_other_tools_are_ignored(self):
        self.allowed("Read", {"file_path": self.ag + "/scratchpad/zzz/a.txt"})
        self.allowed("Glob", {"pattern": "scratchpad/zzz/*"})


if __name__ == "__main__":
    unittest.main()
