import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

os.environ["ST_PUSH_ALIAS_CONFIGS"] = ""
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from block_git_push import decide


def p(cmd, tool="Bash"):
    return {"tool_name": tool, "tool_input": {"command": cmd}}


class GitPush(unittest.TestCase):
    def test_blocks(self):
        for c in ["git push", "git push origin main", "cd x && git push -f",
                  "git -C D:/Code/x push", "git.exe push", "bash -c \"git push\"",
                  "git -c a=b push --tags", "GIT push", "git \"push\" origin", "git send-pack origin"]:
            self.assertTrue(decide(p(c)), c)
        self.assertTrue(decide(p("git push", "PowerShell")))

    def test_allows(self):
        for c in ["git status", "git commit -m \"push later\"", "git log --grep push",
                  "echo git; push", "git stash push", "python tools/push_index.py"]:
            self.assertFalse(decide(p(c)), c)
        self.assertFalse(decide({"tool_name": "Edit", "tool_input": {"file_path": "x"}}))


class GitPushAliases(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="push_alias_t_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.config = os.path.join(self.tmp, "gitconfig")
        with open(self.config, "w", encoding="utf-8") as f:
            f.write("[user]\n\tname = x\n[alias]\n\tst = status\n\tsend = push --tags\n\tup = !git push origin\n\tlg = log --oneline\n[core]\n\tpush = nothing\n")
        patcher = mock.patch.dict(os.environ, {"ST_PUSH_ALIAS_CONFIGS": self.config})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_blocks(self):
        for c in ["git -c alias.x=push x", "git -c alias.x='push --force' x", "git config alias.p push && git p",
                  "git config --global alias.p \"push\"", "git config alias.p '!git push origin'",
                  "alias g=git; g push", "alias gp='git push'", "g=git; $g push", "Set-Alias g git; g push",
                  "$g = 'git'; & $g push", "git send origin", "git up", "git -C D:/x send"]:
            self.assertTrue(decide(p(c)), c)
        self.assertTrue(decide(p("$g = 'git'; & $g push", "PowerShell")))

    def test_allows(self):
        for c in ["git st", "git lg -5", "git config alias.co checkout", "alias g=git; g status", "g=git; $g log",
                  "git -c alias.x=status x", "git config user.name x", "echo alias.p push", "git sendmail", "git stash push"]:
            self.assertFalse(decide(p(c)), c)

    def test_no_config_means_no_configured_alias(self):
        with mock.patch.dict(os.environ, {"ST_PUSH_ALIAS_CONFIGS": ""}):
            self.assertFalse(decide(p("git send origin")))
            self.assertTrue(decide(p("git push")))


class RuleReference(unittest.TestCase):
    def test_reference_comes_from_agent_env(self):
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "tools"))
        import agent_paths
        import block_git_push
        with mock.patch.dict(agent_paths.CFG, {"push_rule_ref": "PAT-0003"}):
            self.assertEqual(block_git_push.rule_reference(), " (PAT-0003)")
        with mock.patch.dict(agent_paths.CFG, {"push_rule_ref": ""}):
            self.assertEqual(block_git_push.rule_reference(), "")


if __name__ == "__main__":
    unittest.main()
