import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
GIT_HOOK = os.path.join(HERE, "block_protected_git.py")
WRITE_HOOK = os.path.join(HERE, "block_protected_write.py")
OLD_GIT_SHELL = os.path.join(HERE, "block_legacy_git.py")
OLD_WRITE_SHELL = os.path.join(HERE, "block_legacy_write.py")
NO_ALLOW_FILE = os.path.join(tempfile.gettempdir(), "no_such_allow_file_for_tests")


def write_config(directory, protected, **extra):
    cfg = {"workspace_root": directory.replace("\\", "/"), "protected_repos": protected, "bank_components": [], "bank_min_count": {},
           "funcmap_components": {"default": [], "extra": []}, "since": {}}
    cfg.update(extra)
    path = os.path.join(directory, "agent_env_test.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(cfg, f)
    return path


def run(hook, payload, config, extra_env=None):
    env = dict(os.environ, AGENT_ENV_FILE=config, PRODUCT_GIT_ALLOW_FILE=NO_ALLOW_FILE,
               HOOK_METRICS_FILE=os.path.join(tempfile.gettempdir(), "protected_hooks_metrics.jsonl"))
    env.update(extra_env or {})
    data = payload if isinstance(payload, str) else json.dumps(payload)
    r = subprocess.run([sys.executable, hook], input=data, capture_output=True, text=True, env=env)
    return r.returncode, r.stderr


def shell(cmd, cwd=None, tool="Bash"):
    payload = {"tool_name": tool, "tool_input": {"command": cmd}}
    if cwd:
        payload["cwd"] = cwd
    return payload


def file_tool(path, tool="Write"):
    return {"tool_name": tool, "tool_input": {"file_path": path}}


class ProtectedHooks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="protected_hooks_")
        cls.repo_a = os.path.join(cls.tmp, "alpha_repo").replace("\\", "/")
        cls.repo_b = os.path.join(cls.tmp, "beta_repo").replace("\\", "/")
        cls.other = os.path.join(cls.tmp, "free_dir").replace("\\", "/")
        for d in (cls.repo_a, cls.repo_b, cls.other):
            os.makedirs(d)
        cls.two = write_config(cls.tmp, [cls.repo_a, cls.repo_b], protected_build_output_dirs=["out"], protected_input_pattern=r"(^|/)keep\.dat[^/]*$")
        sub = os.path.join(cls.tmp, "empty")
        os.makedirs(sub)
        cls.empty = write_config(sub, [])

    def blocked(self, hook, payload, config):
        rc, err = run(hook, payload, config)
        self.assertEqual(rc, 2, "should BLOCK %r (stderr=%s)" % (payload, err))
        self.assertIn("BLOCKED", err)

    def allowed(self, hook, payload, config):
        rc, err = run(hook, payload, config)
        self.assertEqual(rc, 0, "should ALLOW %r (stderr=%s)" % (payload, err))


class GitHook(ProtectedHooks):
    def test_first_repo_blocked(self):
        self.blocked(GIT_HOOK, shell("git -C %s status" % self.repo_a), self.two)

    def test_second_repo_blocked(self):
        self.blocked(GIT_HOOK, shell("git -C %s log" % self.repo_b), self.two)

    def test_cwd_in_second_repo_blocked(self):
        self.blocked(GIT_HOOK, shell("git status", cwd=self.repo_b), self.two)

    def test_cd_then_git_blocked(self):
        self.blocked(GIT_HOOK, shell("cd %s && git diff" % self.repo_b), self.two)

    def test_short_and_long_names_of_one_repo_are_the_same_repo(self):
        if os.name != "nt":
            self.skipTest("8.3 short names exist only on Windows")
        import ctypes
        long_tmp = os.path.realpath(self.tmp)
        buf = ctypes.create_unicode_buffer(1024)
        ctypes.windll.kernel32.GetShortPathNameW(long_tmp, buf, 1024)
        short_tmp = buf.value
        if not short_tmp or "~" not in short_tmp:
            self.skipTest("8.3 names are disabled on this volume")
        long_repo = os.path.join(long_tmp, "alpha_repo").replace("\\", "/")
        short_repo = os.path.join(short_tmp, "alpha_repo").replace("\\", "/")
        long_cfg_dir = os.path.join(self.tmp, "long_cfg")
        short_cfg_dir = os.path.join(self.tmp, "short_cfg")
        os.makedirs(long_cfg_dir, exist_ok=True)
        os.makedirs(short_cfg_dir, exist_ok=True)
        listed_long = write_config(long_cfg_dir, [long_repo])
        listed_short = write_config(short_cfg_dir, [short_repo])
        self.blocked(GIT_HOOK, shell("git -C %s status" % short_repo), listed_long)
        self.blocked(GIT_HOOK, shell("git status", cwd=short_repo), listed_long)
        self.blocked(GIT_HOOK, shell("git -C %s status" % long_repo), listed_short)
        self.blocked(WRITE_HOOK, file_tool(short_repo + "/new.txt"), listed_long)

    def test_home_tilde_target_stays_unresolved(self):
        self.allowed(GIT_HOOK, shell("git -C ~/alpha_repo status"), self.two)

    def test_unlisted_dir_allowed(self):
        self.allowed(GIT_HOOK, shell("git -C %s status" % self.other), self.two)

    def test_sibling_prefix_not_matched(self):
        self.allowed(GIT_HOOK, shell("git -C %s_extra status" % self.repo_a), self.two)

    def test_empty_list_allows_everything(self):
        self.allowed(GIT_HOOK, shell("git -C %s status" % self.repo_a), self.empty)

    def test_allow_file_window(self):
        window = os.path.join(self.tmp, "git_window")
        open(window, "w").close()
        rc, err = run(GIT_HOOK, shell("git -C %s status" % self.repo_a), self.two, {"PRODUCT_GIT_ALLOW_FILE": window})
        self.assertEqual(rc, 0, err)

    def test_missing_config_fails_closed(self):
        rc, err = run(GIT_HOOK, shell("git status"), os.path.join(self.tmp, "does_not_exist.json"))
        self.assertEqual(rc, 2)
        self.assertIn("BLOCKED", err)

    def test_broken_config_fails_closed(self):
        bad = os.path.join(self.tmp, "broken.json")
        with open(bad, "w") as f:
            f.write("{not json")
        rc, err = run(GIT_HOOK, shell("git status"), bad)
        self.assertEqual(rc, 2)
        self.assertIn("BLOCKED", err)

    def test_config_missing_required_key_fails_closed(self):
        path = os.path.join(self.tmp, "nokeys.json")
        with open(path, "w") as f:
            json.dump({"workspace_root": "x"}, f)
        rc, err = run(GIT_HOOK, shell("git status"), path)
        self.assertEqual(rc, 2)


class WriteHook(ProtectedHooks):
    def test_redirect_into_first_repo_blocked(self):
        self.blocked(WRITE_HOOK, shell("echo x > %s/a.txt" % self.repo_a), self.two)

    def test_write_tool_into_second_repo_blocked(self):
        self.blocked(WRITE_HOOK, file_tool(self.repo_b + "/src/new.c"), self.two)

    def test_edit_tool_into_second_repo_blocked(self):
        self.blocked(WRITE_HOOK, file_tool(self.repo_b + "/x.c", tool="Edit"), self.two)

    def test_cp_into_second_repo_blocked(self):
        self.blocked(WRITE_HOOK, shell("cp a.txt %s/b.txt" % self.repo_b), self.two)

    def test_write_outside_allowed(self):
        self.allowed(WRITE_HOOK, file_tool(self.other + "/x.txt"), self.two)

    def test_read_of_protected_allowed(self):
        self.allowed(WRITE_HOOK, shell("cat %s/a.txt" % self.repo_a), self.two)

    def test_build_output_dir_exempt(self):
        self.allowed(WRITE_HOOK, file_tool(self.repo_a + "/out/result.bin"), self.two)

    def test_protected_input_inside_build_output_still_blocked(self):
        self.blocked(WRITE_HOOK, file_tool(self.repo_a + "/out/keep.dat"), self.two)

    def test_empty_list_allows_writes(self):
        self.allowed(WRITE_HOOK, file_tool(self.repo_a + "/x.txt"), self.empty)

    def test_empty_list_allows_unreadable_input(self):
        self.allowed(WRITE_HOOK, "{not json", self.empty)

    def test_unreadable_input_blocks_when_listed(self):
        self.blocked(WRITE_HOOK, "{not json", self.two)

    def test_missing_config_fails_closed(self):
        rc, err = run(WRITE_HOOK, file_tool("x"), os.path.join(self.tmp, "does_not_exist.json"))
        self.assertEqual(rc, 2)


@unittest.skipUnless(os.path.isfile(OLD_GIT_SHELL) and os.path.isfile(OLD_WRITE_SHELL), "legacy shells are not part of the core copy")
class LegacyShells(ProtectedHooks):
    def test_old_git_name_still_blocks(self):
        self.blocked(OLD_GIT_SHELL, shell("git -C %s status" % self.repo_b), self.two)

    def test_old_git_name_allows_unlisted(self):
        self.allowed(OLD_GIT_SHELL, shell("git -C %s status" % self.other), self.two)

    def test_old_write_name_still_blocks(self):
        self.blocked(OLD_WRITE_SHELL, file_tool(self.repo_b + "/x.txt"), self.two)

    def test_old_write_name_empty_list_allows(self):
        self.allowed(OLD_WRITE_SHELL, file_tool(self.repo_b + "/x.txt"), self.empty)


if __name__ == "__main__":
    unittest.main()
