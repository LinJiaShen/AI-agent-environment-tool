import os
import shutil
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.join(ROOT, "tools"))
sys.path.insert(0, os.path.join(ROOT, "tools", "bank"))
os.environ.setdefault("AGENT_ENV_FILE", os.path.join(ROOT, "tests", "fixture", "agent_env.json"))
import agent_locate
import bank_lib
import sync_memory

BASE = "D:/Code" if os.name == "nt" else "/code"

def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def pat_text(pid, status, rule, scope_lines=""):
    return ("---\nid: %s\ntitle: t\nstatus: %s\ndate: 2026-12-01\n%strigger: session\naction: remind\nrule: %s\nsources:\n  - AGENTS.md\n---\n\n"
            "# %s\n\n## Intent\nx\n\n## Forces\nx\n\n## Solution\nx\n\n## Examples\nx\n\n## Anti-Patterns\nx\n\n## Related\nx\n" % (pid, status, scope_lines, rule, pid))


class PersonalRepoRouting(unittest.TestCase):
    def cfg(self, personal):
        return {"workspace_root": BASE + "/acme", "protected_repos": [BASE + "/acme/orchard"], "push_allowlist": personal}

    def edit(self, path):
        return {"tool_name": "Write", "tool_input": {"file_path": path, "content": "x"}}

    def test_listed_allowlisted_repo_file_is_outside_project_rules(self):
        cfg = self.cfg([BASE + "/my-portfolio"])
        self.assertTrue(agent_locate.file_target_in_allowlisted_repo(self.edit(BASE + "/my-portfolio/README.md"), cfg))
        self.assertFalse(agent_locate.file_target_in_allowlisted_repo(self.edit(BASE + "/my-portfolio-2/README.md"), cfg))
        self.assertFalse(agent_locate.file_target_in_allowlisted_repo(self.edit(BASE + "/acme/orchard_agent/x.md"), cfg))
        self.assertFalse(agent_locate.file_target_in_allowlisted_repo({"tool_name": "Bash", "tool_input": {"command": "echo"}}, cfg))

    def test_protected_or_workspace_paths_can_never_be_personal(self):
        for bad in [BASE + "/acme/orchard", BASE + "/acme", BASE, BASE + "/acme/orchard/sub"]:
            cfg = self.cfg([bad])
            self.assertEqual(agent_locate.personal_roots(cfg), [], bad)
            self.assertFalse(agent_locate.file_target_in_allowlisted_repo(self.edit(BASE + "/acme/orchard/a.c"), cfg), bad)


class LegacyKey(unittest.TestCase):
    legacy = bytes.fromhex("706572736f6e616c5f7265706f73").decode()

    def test_new_key_wins_and_old_key_is_fallback(self):
        self.assertEqual(list(agent_locate.push_allowlist({"push_allowlist": ["a"]})), ["a"])
        self.assertEqual(list(agent_locate.push_allowlist({self.legacy: ["b"]})), ["b"])
        self.assertEqual(list(agent_locate.push_allowlist({"push_allowlist": ["a"], self.legacy: ["b"]})), ["a"])
        self.assertEqual(list(agent_locate.push_allowlist({"push_allowlist": []})), [])
        self.assertEqual(list(agent_locate.push_allowlist({})), [])
        self.assertEqual(list(agent_locate.push_allowlist(None)), [])

    def test_old_key_still_routes_files(self):
        cfg = {"workspace_root": BASE + "/acme", "protected_repos": [BASE + "/acme/orchard"], self.legacy: [BASE + "/my-portfolio"]}
        payload = {"tool_name": "Write", "tool_input": {"file_path": BASE + "/my-portfolio/README.md", "content": "x"}}
        self.assertTrue(agent_locate.file_target_in_allowlisted_repo(payload, cfg))


class BankScope(unittest.TestCase):
    def validate(self, scope_lines, status="active"):
        meta = {"id": "PAT-0999", "title": "t", "status": status, "date": "2026-12-01", "sources": ["AGENTS.md"],
                "_rel": "docs/bank/patterns/PAT-0999-x.md", "_prefix": "PAT",
                "_body": "## Intent\n\n## Forces\n\n## Solution\n\n## Examples\n\n## Anti-Patterns\n\n## Related\n"}
        meta.update(scope_lines)
        return bank_lib.validate_item(meta)

    def test_session_instruction_cannot_enter_the_bank(self):
        self.assertTrue(any("scope 'session'" in p for p in self.validate({"scope": "session"})))

    def test_task_scope_needs_a_task_name(self):
        self.assertTrue(any("needs a 'task:'" in p for p in self.validate({"scope": "task"})))
        self.assertEqual(self.validate({"scope": "task", "task": "portfolio-site"}), [])

    def test_unknown_scope_rejected_and_default_is_valid(self):
        self.assertTrue(self.validate({"scope": "forever"}))
        self.assertEqual(self.validate({}), [])


class ClosedRulesNotInjected(unittest.TestCase):
    def setUp(self):
        self.base = tempfile.mkdtemp(prefix="lifecycle_t_")
        self.addCleanup(shutil.rmtree, self.base, True)
        self.proj = os.path.join(self.base, "proj")
        shutil.copytree(os.path.join(ROOT, "tests", "fixture"), self.proj)
        pdir = os.path.join(self.proj, "docs", "bank", "patterns")
        os.makedirs(pdir, exist_ok=True)
        write(os.path.join(pdir, "PAT-0901-live.md"), pat_text("PAT-0901", "active", "LIVE_RULE"))
        write(os.path.join(pdir, "PAT-0902-done.md"), pat_text("PAT-0902", "withdrawn", "CLOSED_TASK_RULE", "scope: task\ntask: portfolio-site\n"))
        write(os.path.join(pdir, "PAT-0903-old.md"), pat_text("PAT-0903", "superseded-by: PAT-0901", "SUPERSEDED_RULE"))

    def test_only_active_rules_reach_the_session(self):
        sys.path.insert(0, os.path.join(ROOT, "claude", "hooks"))
        os.environ["AGENT_PROJECT_DIR"] = self.proj
        try:
            import session_context
            text = session_context.reply_rules_part(self.proj)
        finally:
            os.environ.pop("AGENT_PROJECT_DIR", None)
        self.assertIn("LIVE_RULE", text)
        self.assertNotIn("CLOSED_TASK_RULE", text)
        self.assertNotIn("SUPERSEDED_RULE", text)


class MemoryRemovalStaysRemoved(unittest.TestCase):
    def test_deleted_memory_is_removed_from_snapshot_and_not_restored(self):
        base = tempfile.mkdtemp(prefix="memsync_t_")
        self.addCleanup(shutil.rmtree, base, True)
        claude_dir = os.path.join(base, "claude_memory")
        root = os.path.join(base, "proj")
        keep = "---\nname: keep\ndescription: d\nmetadata:\n  type: project\n---\n\nbody\n"
        retired = keep.replace("name: keep", "name: retired-task-rule")
        write(os.path.join(claude_dir, "keep.md"), keep)
        write(os.path.join(claude_dir, "MEMORY.md"), "- [Keep](keep.md) — k\n")
        snap = bank_lib.memory_snapshot_dir(root)
        write(os.path.join(snap, "keep.md"), keep)
        write(os.path.join(snap, "retired-task-rule.md"), retired)
        added, changed, removed, _ = sync_memory.sync(claude_dir, root)
        self.assertEqual(removed, ["retired-task-rule"])
        self.assertFalse(os.path.exists(os.path.join(snap, "retired-task-rule.md")))
        self.assertTrue(os.path.exists(os.path.join(snap, "keep.md")))
        self.assertFalse(os.path.exists(os.path.join(claude_dir, "retired-task-rule.md")))
        again = sync_memory.sync(claude_dir, root)
        self.assertEqual((again[0], again[2]), ([], []))


if __name__ == "__main__":
    unittest.main()
