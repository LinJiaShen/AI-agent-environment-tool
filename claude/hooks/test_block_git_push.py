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


class PushTargets(unittest.TestCase):
    def setUp(self):
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "tools"))
        import agent_paths
        import block_protected_git as bg
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="push_target_t_")).replace("\\", "/")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.personal = self.make_repo("personal")
        self.unlisted = self.make_repo("unlisted")
        self.protected_repo = self.make_repo("protected")
        self.agent = self.make_repo("agent")
        self.worktree = os.path.join(self.tmp, "wt").replace("\\", "/")
        os.makedirs(self.worktree)
        with open(os.path.join(self.worktree, ".git"), "w") as f:
            f.write("gitdir: %s/.git/worktrees/wt\n" % self.personal)
        self.plain = os.path.join(self.tmp, "plain").replace("\\", "/")
        os.makedirs(self.plain)
        for patcher in (mock.patch.dict(agent_paths.CFG, {"push_allowlist": [self.personal, self.protected_repo, self.agent]}),
                        mock.patch.object(agent_paths, "AG", self.agent),
                        mock.patch.object(bg, "COMPANIES", (bg.norm(self.protected_repo),))):
            patcher.start()
            self.addCleanup(patcher.stop)

    def make_repo(self, name):
        path = os.path.join(self.tmp, name).replace("\\", "/")
        os.makedirs(os.path.join(path, ".git", "worktrees", "wt"))
        os.makedirs(os.path.join(path, "docs"))
        return path

    def at(self, cmd, cwd):
        return {"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": cwd}

    def test_listed_allowlisted_repo_push_allowed(self):
        for payload in [self.at("git push origin main", self.personal), self.at("git push", self.personal + "/docs"),
                        self.at("git -C %s push" % self.personal, self.plain), self.at("cd %s && git push" % self.personal, self.plain),
                        self.at("git push", self.worktree), self.at("bash -c \"git -C %s push\"" % self.personal, self.plain)]:
            self.assertFalse(decide(payload), payload)

    def test_protected_agent_unlisted_and_unknown_blocked(self):
        for payload in [self.at("git push", self.protected_repo), self.at("git -C %s push" % self.protected_repo, self.personal),
                        self.at("git push", self.agent), self.at("git push", self.unlisted), self.at("git push", self.plain),
                        self.at("git push", None), self.at("cd $X && git push", self.personal),
                        self.at("git -C %s push && git -C %s push" % (self.personal, self.protected_repo), self.plain),
                        self.at("alias gp='git push'; gp", self.personal)]:
            self.assertTrue(decide(payload), payload)

    def test_personal_entry_above_protected_and_agent_repos_does_not_open_them(self):
        import agent_paths
        with mock.patch.dict(agent_paths.CFG, {"push_allowlist": [self.tmp]}):
            for repo in (self.protected_repo, self.agent):
                self.assertTrue(decide(self.at("git push", repo)), repo)
            self.assertFalse(decide(self.at("git push", self.unlisted)))

    def test_block_message_names_reason_and_repair(self):
        import subprocess
        hook = os.path.join(os.path.dirname(os.path.abspath(__file__)), "block_git_push.py")
        r = subprocess.run([sys.executable, hook], input='{"tool_name": "Bash", "tool_input": {"command": "cd $X && git push"}}',
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 2)
        self.assertIn("could not be resolved", r.stderr)
        self.assertIn("Repair:", r.stderr)

    def test_git_init_and_local_commands_never_blocked(self):
        for cmd in ["git init", "git add README.md", "git commit -m \"docs\"", "git status"]:
            self.assertFalse(decide(self.at(cmd, self.plain)), cmd)
            self.assertFalse(decide(self.at(cmd, self.unlisted)), cmd)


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
