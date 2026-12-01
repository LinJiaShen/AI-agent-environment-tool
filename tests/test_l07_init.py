import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, ".."))
TOOLS = os.path.join(ROOT, "tools")
HOOKS = os.path.join(ROOT, "claude", "hooks")
HARNESS = os.path.join(TOOLS, "harness.py")
FIXTURE = os.path.join(HERE, "fixture", "agent_env.json")
REMOVED_ENV_NAME = "LEGACY_" + "AGENT_DIR"
DROP = ("AGENT_ENV_FILE", "CLAUDE_PROJECT_DIR", REMOVED_ENV_NAME, "AGENT_PROJECT_DIR", "AGENT_STATE_DIR", "HOOK_METRICS_FILE", "PRODUCT_GIT_ALLOW_FILE")
ALLOW_NAMES = ("ALLOW_PRODUCT_GIT", "ALLOW_PRODUCT_WRITE", "PRODUCT_GIT_ALLOW_FILE")
BIRTH_ALLOW_FILE = "ALLOW_SCRATCH" + "_BIRTH"
NO_ALLOW = os.path.join(tempfile.gettempdir(), "no_such_allow_file_for_l07_tests")


def base_config(**extra):
    with open(FIXTURE, encoding="utf-8") as f:
        cfg = json.load(f)
    cfg.pop("card_lint_rules", None)
    cfg.update(extra)
    return cfg


def env_of(**extra):
    env = {k: v for k, v in os.environ.items() if k not in DROP}
    env.update(PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1", PRODUCT_GIT_ALLOW_FILE=NO_ALLOW)
    env.update(extra)
    return env


class Tmp(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="l07_")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def config(self, name="agent_env.json", **extra):
        path = os.path.join(self.tmp, name)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(base_config(**extra), f)
        return path

    def raw_config(self, text, name="agent_env.json"):
        path = os.path.join(self.tmp, name)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return path

    def probe(self, code, config, **env):
        prefix = "import sys, json; sys.path[:0] = [%r, %r, %r]; " % (TOOLS, os.path.join(TOOLS, "bank"), HOOKS)
        r = subprocess.run([sys.executable, "-c", prefix + code], capture_output=True, env=env_of(AGENT_ENV_FILE=config, **env), stdin=subprocess.DEVNULL)
        return r.returncode, r.stdout.decode("utf-8", "replace").strip(), r.stderr.decode("utf-8", "replace")

    def hook(self, name, payload, config, **env):
        r = subprocess.run([sys.executable, os.path.join(HOOKS, name)], input=json.dumps(payload).encode("utf-8"), capture_output=True,
                           env=env_of(AGENT_ENV_FILE=config, HOOK_METRICS_FILE=os.path.join(self.tmp, "metrics.jsonl"), **env))
        return r.returncode, r.stderr.decode("utf-8", "replace")


class ProtectedRepos(Tmp):
    def repos(self, n):
        out = []
        for i in range(n):
            d = os.path.join(self.tmp, "repo%d" % i).replace("\\", "/")
            os.makedirs(d)
            out.append(d)
        return out

    def test_protected_norm_is_gone_and_norms_survive(self):
        cfg = self.config(protected_repos=[])
        rc, out, err = self.probe("import agent_paths as A; print(hasattr(A, 'protected_norm'), A.protected_norms())", cfg)
        self.assertEqual((rc, out), (0, "False ()"), err)

    def test_product_for_each_list_shape(self):
        a, b = self.repos(2)
        shapes = [({"protected_repos": []}, ""), ({"protected_repos": [a]}, a), ({"protected_repos": [a, b]}, ""), ({"protected_repos": [a, b], "product_repo": b}, b)]
        for extra, want in shapes:
            rc, out, err = self.probe("import agent_paths as A; print(A.PRODUCT)", self.config(**extra))
            self.assertEqual((rc, out), (0, want), "%r -> %r %s" % (extra, out, err))

    def test_product_repo_must_be_a_string(self):
        rc, _, err = self.probe("import agent_paths", self.config(product_repo=["x"]))
        self.assertEqual(rc, 2)
        self.assertIn("product_repo must be a string", err)

    def test_two_repos_both_blocked_outside_allowed_empty_allows(self):
        a, b = self.repos(2)
        free = os.path.join(self.tmp, "free").replace("\\", "/")
        two, empty = self.config("two.json", protected_repos=[a, b]), self.config("empty.json", protected_repos=[])
        for hook, cmd in (("block_protected_git.py", "git -C %s status"), ("block_protected_write.py", "echo x > %s/f.txt")):
            for repo in (a, b):
                rc, err = self.hook(hook, {"tool_name": "Bash", "tool_input": {"command": cmd % repo}}, two)
                self.assertEqual(rc, 2, "%s %s %s" % (hook, repo, err))
            for where in (free, a):
                rc, err = self.hook(hook, {"tool_name": "Bash", "tool_input": {"command": cmd % where}}, empty)
                self.assertEqual(rc, 0, "%s empty list must not block %s: %s" % (hook, where, err))
            rc, err = self.hook(hook, {"tool_name": "Bash", "tool_input": {"command": cmd % free}}, two)
            self.assertEqual(rc, 0, "%s %s" % (hook, err))

    def test_bad_config_blocks_both_hooks(self):
        cases = {"bad_json": "{not json", "not_a_list": json.dumps(base_config(protected_repos="D:/x")), "key_missing": json.dumps({k: v for k, v in base_config().items() if k != "since"})}
        for name, text in cases.items():
            path = self.raw_config(text, name + ".json")
            for hook in ("block_protected_git.py", "block_protected_write.py"):
                rc, err = self.hook(hook, {"tool_name": "Bash", "tool_input": {"command": "ls"}}, path)
                self.assertEqual(rc, 2, "%s %s: %s" % (name, hook, err))

    def test_real_path_uses_protected_repo_names(self):
        a = self.repos(1)[0]
        code = "import bank_lib as B; print(B.real_path('repo0/x.c').replace(chr(92), '/'))"
        rc, out, err = self.probe(code, self.config(protected_repos=[a]), BANK_STINS_BASE=self.tmp.replace("\\", "/"))
        self.assertEqual((rc, out), (0, self.tmp.replace("\\", "/") + "/repo0/x.c"), err)
        rc, out, err = self.probe(code, self.config(protected_repos=[a]))
        self.assertEqual((rc, out), (0, os.path.dirname(a) + "/repo0/x.c"), err)
        rc, out, err = self.probe(code, self.config(protected_repos=[]), AGENT_PROJECT_DIR=self.tmp)
        self.assertEqual(rc, 0, err)
        self.assertTrue(out.endswith("/repo0/x.c") and out.startswith(self.tmp.replace("\\", "/")), out)


class ProjectDirEnv(Tmp):
    def archive_case(self):
        project = os.path.join(self.tmp, "proj")
        os.makedirs(os.path.join(project, "docs", "p2"))
        target = os.path.join(project, "docs", "p2", "OLD_20201001.md")
        with open(target, "w", encoding="utf-8") as f:
            f.write("x")
        return project, {"tool_name": "Edit", "tool_input": {"file_path": target}}

    def test_boot_sets_only_the_current_name(self):
        project = os.path.join(self.tmp, "p")
        os.makedirs(project)
        shutil.copy(FIXTURE, os.path.join(project, "agent_env.json"))
        code = "import agent_locate as L, os; L.boot(); print(os.environ['AGENT_PROJECT_DIR'] == os.path.abspath(%r), %r in os.environ)" % (project, REMOVED_ENV_NAME)
        rc, out, err = self.probe(code, os.path.join(project, "agent_env.json"))
        self.assertEqual((rc, out), (0, "True False"), err)

    def test_current_name_finds_the_project(self):
        project, payload = self.archive_case()
        rc, err = self.hook("guard_archive.py", payload, self.config(), AGENT_PROJECT_DIR=project)
        self.assertEqual(rc, 2, err)

    def test_removed_name_alone_fails_closed_not_default_path(self):
        project, payload = self.archive_case()
        cfg = self.config()
        session_payload = {"hook_event_name": "SessionStart", "source": "startup", "cwd": project}
        for hook, body in (("guard_archive.py", payload), ("pat_router.py", payload), ("session_context.py", session_payload)):
            rc, err = self.hook(hook, body, cfg, **{REMOVED_ENV_NAME: project})
            self.assertEqual(rc, 2, "%s: %s" % (hook, err))
            self.assertIn("AGENT_PROJECT_DIR is not set", err, hook)

    def test_removed_name_is_ignored_by_config_located_readers(self):
        project = os.path.join(self.tmp, "p")
        other = os.path.join(self.tmp, "other")
        os.makedirs(project)
        os.makedirs(other)
        shutil.copy(FIXTURE, os.path.join(project, "agent_env.json"))
        rc, out, err = self.probe("import bank_lib as B, os; print(B.AG == os.path.abspath(%r))" % project, os.path.join(project, "agent_env.json"), **{REMOVED_ENV_NAME: other})
        self.assertEqual((rc, out), (0, "True"), err)


class ConfiguredRules(Tmp):
    FOCUS_LINE = "- Alex 11-13 decided: do it\n"

    def test_ref_topic_order_set_and_unset(self):
        items = "[{'_prefix': 'REF', 'id': 'REF-000%d' % i, 'topics': [t], 'title': 't', 'read_depth': 'd', 'sources': [], '_path': 'REF-000%d.md' % i} for i, t in ((1, 'alpha'), (2, 'zeta'))]"
        code = "import bank_lib as B; t = B.render_ref_index(%s); print(json.dumps([t.index('## zeta') < t.index('## alpha'), list(B.REF_TOPIC_ORDER)]))" % items
        rc, out, err = self.probe(code, self.config(ref_topic_order=["zeta", "alpha"]))
        self.assertEqual((rc, out), (0, '[true, ["zeta", "alpha"]]'), err)
        rc, out, err = self.probe(code, self.config())
        self.assertEqual((rc, out), (0, "[false, []]"), err)

    def test_decision_line_pattern_set_and_unset(self):
        root = os.path.join(self.tmp, "proj")
        os.makedirs(os.path.join(root, "docs"))
        with open(os.path.join(root, "docs", "CURRENT_FOCUS.md"), "w", encoding="utf-8") as f:
            f.write(self.FOCUS_LINE)
        code = "import bank_check as K; print(json.dumps([f for f in K.bank_findings(%r, None) if f.startswith('decisions:')]))" % root
        pattern = r"Alex\s*(?:decided|\d{1,2}-\d{1,2}(?!\d))"
        rc, out, err = self.probe(code, self.config(decision_line_pattern=pattern, owner_name="Boss"), AGENT_PROJECT_DIR=root)
        self.assertEqual(rc, 0, err)
        found = json.loads(out)
        self.assertEqual(len(found), 1, out)
        self.assertIn("states a Boss decision without an ADR", found[0])
        rc, out, err = self.probe(code, self.config(), AGENT_PROJECT_DIR=root)
        self.assertEqual((rc, out), (0, "[]"), err)

    def test_decision_line_pattern_must_compile(self):
        rc, _, err = self.probe("import agent_paths", self.config(decision_line_pattern="(unclosed"))
        self.assertEqual(rc, 2)
        self.assertIn("decision_line_pattern", err)

    def test_card_lint_rules_set_unset_and_label(self):
        seeds = "flag on: seeds 180, 210, 240 = 6 runs\n"
        population = "Required reading: `docs/p2/NOPE.md`\nE is the maximum over the mode-3 epochs of the success seeds"
        code = "import card_lint as C; print(json.dumps([sorted({r for _, r, _, _ in C.lint_text(%r)}), C.rules_label()]))"
        rc, out, err = self.probe(code % seeds, self.config(card_lint_rules=["R3"]))
        self.assertEqual((rc, json.loads(out)), (0, [["R1"], "R1, R3, R4, R5, R6"]), err)
        rc, out, err = self.probe(code % population, self.config(card_lint_rules=["R3"]))
        self.assertIn("R3", json.loads(out)[0], err)
        rc, out, err = self.probe(code % seeds, self.config())
        self.assertEqual((rc, json.loads(out)), (0, [["R1"], "R1, R4, R5, R6"]), err)
        rc, out, err = self.probe(code % population, self.config())
        self.assertNotIn("R3", json.loads(out)[0], err)
        rc, out, err = self.probe(code % population, self.config(card_lint_rules=["R3"]))
        self.assertEqual((rc, "R3" in json.loads(out)[0], json.loads(out)[1]), (0, True, "R1, R3, R4, R5, R6"), err)

    def test_unknown_card_lint_rule_rejected(self):
        rc, _, err = self.probe("import agent_paths", self.config(card_lint_rules=["R9"]))
        self.assertEqual(rc, 2)
        self.assertIn("card_lint_rules", err)


class OwnerWording(Tmp):
    def messages(self, **extra):
        repo = os.path.join(self.tmp, "prod").replace("\\", "/")
        project = os.path.join(self.tmp, "proj")
        os.makedirs(os.path.join(project, "docs", "p2"))
        os.makedirs(repo)
        archived = os.path.join(project, "docs", "p2", "OLD_20201001.md")
        with open(archived, "w", encoding="utf-8") as f:
            f.write("x")
        cfg = self.config(protected_repos=[repo], **extra)
        env = {"AGENT_PROJECT_DIR": project}
        out = {}
        out["git"] = self.hook("block_protected_git.py", {"tool_name": "Bash", "tool_input": {"command": "git -C %s status" % repo}}, cfg, **env)[1]
        out["write"] = self.hook("block_protected_write.py", {"tool_name": "Bash", "tool_input": {"command": "echo x > %s/f.txt" % repo}}, cfg, **env)[1]
        out["write_allow_file"] = self.hook("block_protected_write.py", {"tool_name": "Write", "tool_input": {"file_path": "x/ALLOW_PRODUCT_WRITE"}}, cfg, **env)[1]
        out["scratch"] = self.hook("guard_scratch_birth.py", {"tool_name": "Write", "tool_input": {"file_path": "x/" + BIRTH_ALLOW_FILE}}, cfg, **env)[1]
        out["archive"] = self.hook("guard_archive.py", {"tool_name": "Edit", "tool_input": {"file_path": archived}}, cfg, **env)[1]
        rc, text, err = self.probe("import pat_router as P; print(json.dumps([P.check_agent_model({'tool_input': {'model': 'opus'}}), P.check_delete_needs_quarantine({'tool_name': 'Bash', 'tool_input': {'command': 'rm -rf %s/scratchpad/x'}})]))" % project.replace("\\", "/"), cfg, **env)
        self.assertEqual(rc, 0, err)
        out["pat_router"] = " ".join(json.loads(text))
        rc, text, err = self.probe("import comment_budget as C; print(C.BYPASS_HINT % C.owner_name())", cfg, **env)
        self.assertEqual(rc, 0, err)
        out["comment_budget"] = text
        rc, text, err = self.probe("import bank_lib as B; print(B.render_memory_readme('x', []))", cfg, **env)
        self.assertEqual(rc, 0, err)
        out["memory_readme"] = text
        return out

    def test_configured_owner_appears_everywhere(self):
        for name, text in self.messages(owner_name="Alex").items():
            self.assertIn("Alex", text, name)
            self.assertNotIn("the project owner", text, name)

    def test_unset_owner_is_generic_and_names_no_project(self):
        for name, text in self.messages().items():
            cleaned = text
            for allowed in ALLOW_NAMES:
                cleaned = cleaned.replace(allowed, "")
            self.assertNotIn("Alex", cleaned, name)
            self.assertIn("the project owner", cleaned, name)

    def test_docs_freshness_pending_words_follow_the_owner(self):
        code = "import docs_freshness as D; print(bool(D.DECISION_WORDS_RE.search('waiting for Alex')))"
        self.assertEqual(self.probe(code, self.config(owner_name="Alex"))[1], "True")
        self.assertEqual(self.probe(code, self.config())[1], "False")


class HookMetrics(Tmp):
    PAYLOAD = {"tool_name": "Bash", "tool_input": {"command": "ls"}}

    def run_heredoc_hook(self, metrics_path):
        r = subprocess.run([sys.executable, os.path.join(HOOKS, "block_heredoc.py")], input=json.dumps(self.PAYLOAD).encode("utf-8"), capture_output=True,
                           env=env_of(HOOK_METRICS_FILE=metrics_path, AGENT_ENV_FILE=self.config()))
        return r.returncode, r.stderr.decode("utf-8", "replace")

    def test_unwritable_metrics_path_is_reported_and_exit_code_unchanged(self):
        blocked_path = os.path.join(self.tmp, "a_directory")
        os.makedirs(blocked_path)
        rc, err = self.run_heredoc_hook(blocked_path)
        self.assertEqual(rc, 0)
        self.assertIn("hook_metrics: cannot write", err)
        self.assertIn(blocked_path, err)

    def test_writable_path_records_one_line_silently(self):
        path = os.path.join(self.tmp, "m.jsonl")
        rc, err = self.run_heredoc_hook(path)
        self.assertEqual((rc, err), (0, ""))
        with open(path, encoding="utf-8") as f:
            self.assertEqual(len(f.read().splitlines()), 1)


class GenSettings(Tmp):
    def project(self, hooks):
        project = os.path.join(self.tmp, "proj")
        os.makedirs(os.path.join(project, ".claude"))
        with open(os.path.join(project, "agent_env.json"), "w", encoding="utf-8") as f:
            json.dump(base_config(project_hooks=hooks), f)
        return project

    def run_gen(self, project, *args):
        r = subprocess.run([sys.executable, HARNESS, "gen-settings", project] + list(args), capture_output=True, env=env_of(), stdin=subprocess.DEVNULL)
        return r.returncode, r.stdout.decode("utf-8", "replace"), r.stderr.decode("utf-8", "replace")

    def write_settings(self, project, entries):
        hooks = {}
        for event, matcher, command in entries:
            hooks.setdefault(event, []).append({"matcher": matcher, "hooks": [{"type": "command", "command": command}]})
        with open(os.path.join(project, ".claude", "settings.json"), "w", encoding="utf-8") as f:
            json.dump({"hooks": hooks}, f)

    def test_project_mode_matches_an_equivalent_existing_file_and_reports_differences(self):
        hooks = [{"event": "PreToolUse", "matcher": "Edit|Write", "script": "claude/hooks/a.py"}, {"event": "PreToolUse", "matcher": "Edit|Write", "script": "claude/hooks/b.py"}]
        project = self.project(hooks)

        def absolute(name):
            return 'python "%s"' % os.path.join(project, "claude", "hooks", name).replace("\\", "/")

        self.write_settings(project, [("PreToolUse", "Edit|Write", absolute("a.py")), ("PreToolUse", "Edit|Write", absolute("b.py"))])
        rc, out, err = self.run_gen(project)
        self.assertEqual(rc, 0, out + err)
        self.assertIn("hook sets are identical", out)
        self.write_settings(project, [("PreToolUse", "Edit|Write", absolute("a.py")), ("PreToolUse", "Bash", absolute("c.py"))])
        rc, out, err = self.run_gen(project)
        self.assertEqual(rc, 1, out + err)
        self.assertIn("only in generated", out)
        self.assertIn("only in existing", out)
        self.assertIn("b.py", out)
        self.assertIn("c.py", out)

    def project_with_runner(self, hooks, runner, project=None):
        project = project or self.project(hooks)
        with open(os.path.join(project, "agent_env.json"), "w", encoding="utf-8") as f:
            json.dump(base_config(project_hooks=hooks, project_hook_runner=runner), f)
        return project

    def test_project_hook_runner_routes_every_project_hook_through_it(self):
        hooks = [{"event": "PreToolUse", "matcher": "Edit|Write", "script": "claude/hooks/a.py"}, {"event": "PreToolUse", "matcher": "Bash", "script": "claude/hooks/b.py", "timeout": 5}]
        project = self.project_with_runner(hooks, "claude/hooks/run_project_hook.py")
        runner = os.path.join(project, "claude", "hooks", "run_project_hook.py").replace("\\", "/")
        rc, out, err = self.run_gen(project, "--print")
        self.assertEqual(rc, 0, out + err)
        settings = json.JSONDecoder().raw_decode(out[out.index("{"):])[0]
        commands = [(h["command"], h.get("timeout")) for groups in settings["hooks"].values() for g in groups for h in g["hooks"]]
        self.assertEqual(commands, [('python "%s" a.py' % runner, None), ('python "%s" b.py' % runner, 5)])

    def test_project_hook_runner_must_sit_beside_the_hooks_and_be_a_py_path(self):
        project = self.project_with_runner([{"event": "PreToolUse", "matcher": "Bash", "script": "claude/hooks/a.py"}], "tools/run_project_hook.py")
        rc, out, err = self.run_gen(project)
        self.assertEqual(rc, 2, out + err)
        self.assertIn("same folder", err)
        project = self.project_with_runner([], 5, project)
        rc, out, err = self.run_gen(project)
        self.assertEqual(rc, 2, out + err)
        self.assertIn("project_hook_runner", err)

    def test_without_a_runner_the_hook_script_is_called_directly(self):
        project = self.project([{"event": "PreToolUse", "matcher": "Bash", "script": "claude/hooks/a.py"}])
        rc, out, err = self.run_gen(project, "--print")
        settings = json.JSONDecoder().raw_decode(out[out.index("{"):])[0]
        command = settings["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
        self.assertEqual(command, 'python "%s"' % os.path.join(project, "claude", "hooks", "a.py").replace("\\", "/"))

    def test_standalone_lists_every_plugin_hook_with_absolute_paths(self):
        project = self.project([])
        rc, out, err = self.run_gen(project, "--standalone", "--print")
        self.assertEqual(rc, 0, out + err)
        text = out[out.index("{"):out.rindex("}") + 1]
        self.assertNotIn("${", text)
        self.assertNotIn("CLAUDE_PROJECT_DIR", text)
        with open(os.path.join(ROOT, "hooks", "hooks.json"), encoding="utf-8") as f:
            plugin = json.load(f)["hooks"]
        plugin_commands = [h["command"] for groups in plugin.values() for grp in groups for h in grp["hooks"]]
        names = sorted({c.split('run_hook.py" ')[1].strip() for c in plugin_commands})
        commands = [h["command"] for groups in json.loads(text)["hooks"].values() for grp in groups for h in grp["hooks"]]
        self.assertEqual(len(commands), len(plugin_commands))
        for name in names:
            self.assertTrue(any(c.endswith('run_hook.py" ' + name) for c in commands), name)
        prefix = 'python "' + ROOT.replace("\\", "/") + "/claude/hooks/run_hook.py"
        self.assertTrue(all(c.startswith(prefix) for c in commands), commands[:2])
        self.assertEqual(len(names), 11)

    def test_write_refuses_to_overwrite_and_creates_when_absent(self):
        project = self.project([{"event": "Stop", "script": "claude/hooks/s.py"}])
        settings = os.path.join(project, ".claude", "settings.json")
        rc, out, err = self.run_gen(project, "--write")
        self.assertEqual(rc, 0, out + err)
        with open(settings, "rb") as f:
            first = f.read()
        generated = json.loads(first)["hooks"]["Stop"][0]
        self.assertEqual(generated["hooks"][0]["command"], 'python "%s"' % os.path.join(project, "claude", "hooks", "s.py").replace("\\", "/"))
        self.assertNotIn("matcher", generated)
        with open(settings, "wb") as f:
            f.write(first + b" ")
        rc, out, err = self.run_gen(project, "--write")
        self.assertEqual(rc, 2, out + err)
        self.assertIn("refusing to overwrite", err)
        with open(settings, "rb") as f:
            self.assertEqual(f.read(), first + b" ")

    def test_bad_project_hooks_fail(self):
        project = self.project([])
        with open(os.path.join(project, "agent_env.json"), "w", encoding="utf-8") as f:
            json.dump(base_config(project_hooks={"event": "Stop"}), f)
        rc, out, err = self.run_gen(project)
        self.assertEqual(rc, 2)
        self.assertIn("project_hooks", err)


class AdoptUploadWarnings(Tmp):
    def git(self, project, *args):
        r = subprocess.run(["git", "-C", project, "-c", "user.name=t", "-c", "user.email=t@t.invalid"] + list(args), capture_output=True, stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, 0, r.stderr)

    def project(self, remote=False, bundle=False, tracked_claude=False):
        project = os.path.join(self.tmp, "proj")
        os.makedirs(os.path.join(project, "tools"))
        with open(os.path.join(project, "README.md"), "w", encoding="utf-8") as f:
            f.write("x\n")
        if bundle:
            with open(os.path.join(project, "tools", "sync_bundle.py"), "w", encoding="utf-8") as f:
                f.write("print('upload')\n")
        if tracked_claude:
            with open(os.path.join(project, "CLAUDE.md"), "w", encoding="utf-8") as f:
                f.write("# mine\n")
        subprocess.run(["git", "init", "-q", project], capture_output=True, stdin=subprocess.DEVNULL)
        if tracked_claude:
            self.git(project, "add", "CLAUDE.md")
            self.git(project, "commit", "-q", "-m", "x")
        if remote:
            self.git(project, "remote", "add", "origin", "https://example.invalid/x.git")
        return project

    def adopt(self, project, *args):
        r = subprocess.run([sys.executable, HARNESS, "adopt", project] + list(args), capture_output=True, env=env_of(), stdin=subprocess.DEVNULL)
        return r.returncode, r.stdout.decode("utf-8", "replace"), r.stderr.decode("utf-8", "replace")

    def exclude_text(self, project):
        with open(os.path.join(project, ".git", "info", "exclude"), encoding="utf-8") as f:
            return f.read()

    def test_remote_warns_and_offers_local_only(self):
        project = self.project(remote=True)
        rc, out, err = self.adopt(project)
        self.assertEqual(rc, 0, err)
        self.assertIn("[WARN ] git remote(s) origin", out)
        self.assertIn("--local-only", out)

    def test_sync_bundle_script_warns(self):
        project = self.project(bundle=True)
        rc, out, err = self.adopt(project)
        self.assertEqual(rc, 0, err)
        self.assertIn("upload mechanism tools/sync_bundle.py", out)

    def test_clean_repo_has_no_warning(self):
        project = self.project()
        rc, out, err = self.adopt(project)
        self.assertEqual(rc, 0, err)
        self.assertNotIn("[WARN ]", out)

    def test_local_only_dry_run_writes_nothing_and_apply_excludes_idempotently(self):
        project = self.project(remote=True, tracked_claude=True)
        before = self.exclude_text(project)
        rc, out, err = self.adopt(project, "--local-only")
        self.assertEqual(rc, 0, err)
        self.assertIn("[LOCAL]", out)
        self.assertEqual(self.exclude_text(project), before)
        self.assertFalse(os.path.exists(os.path.join(project, "agent_env.json")))
        rc, out, err = self.adopt(project, "--apply", "--local-only")
        self.assertEqual(rc, 0, out + err)
        after = self.exclude_text(project)
        for line in ("/agent_env.json", "/docs/CURRENT_FOCUS.md", "/docs/bank/decisions/", "/.agent_state/"):
            self.assertIn(line, after.splitlines())
        with open(os.path.join(project, "CLAUDE.md"), encoding="utf-8") as f:
            self.assertEqual(f.read(), "# mine\n")
        status = subprocess.run(["git", "-C", project, "status", "--porcelain"], capture_output=True, text=True).stdout
        self.assertNotIn("agent_env.json", status)
        self.assertNotIn("docs/", status)
        rc, out, err = self.adopt(project, "--apply", "--local-only")
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(self.exclude_text(project), after)


if __name__ == "__main__":
    unittest.main()
