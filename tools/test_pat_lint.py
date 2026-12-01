import os
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("AGENT_PROJECT_DIR", tempfile.gettempdir())
import pat_lint


class PatDir(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.addCleanup(self.d.cleanup)

    def pat(self, pat_id, trigger, action, rule, status="active", extra=""):
        text = "---\nid: %s\nstatus: %s\ntrigger: %s\naction: %s\nrule: %s\n%s---\nbody\n" % (pat_id, status, trigger, action, rule, extra)
        with open(os.path.join(self.d.name, pat_id + "-x.md"), "w", encoding="utf-8", newline="\n") as f:
            f.write(text)

    def lint(self, known=None):
        return pat_lint.lint(self.d.name, known)


class Conflicts(PatDir):
    def test_block_and_instruction_on_overlapping_paths_conflict(self):
        self.pat("PAT-0001", "Edit|Write :: path~docs/p2/", "block", "never write reports under docs/p2")
        self.pat("PAT-0002", "Write :: path~docs/p2/[^/]*\\.md$", "remind", "write reports under docs/p2 with a one line conclusion")
        lines, summary = self.lint()
        self.assertEqual(len(lines), 1, lines)
        self.assertIn("PAT-0001", lines[0])
        self.assertIn("PAT-0002", lines[0])
        self.assertIn("Fix:", lines[0])
        self.assertIn("1 new conflict", summary)

    def test_disjoint_paths_do_not_conflict(self):
        self.pat("PAT-0001", "Edit|Write :: path~docs/closed/", "block", "never write reports under docs/closed")
        self.pat("PAT-0002", "Write :: path~docs/p2/[^/]*\\.md$", "remind", "write reports under docs/p2 with a one line conclusion")
        self.assertEqual(self.lint()[0], [])

    def test_disjoint_tools_do_not_conflict(self):
        self.pat("PAT-0001", "Bash :: cmd~replay", "block", "never run replay without the flag")
        self.pat("PAT-0002", "Agent :: any~replay", "remind", "run replay without the flag first")
        self.assertEqual(self.lint()[0], [])

    def test_same_polarity_does_not_conflict(self):
        self.pat("PAT-0001", "Write :: path~docs/p2/", "block", "never write reports under docs/p2")
        self.pat("PAT-0002", "Write :: path~docs/p2/x", "remind", "never write reports under docs/p2 by hand")
        self.assertEqual(self.lint()[0], [])

    def test_any_field_overlaps_cmd_field(self):
        self.pat("PAT-0001", "Bash :: cmd~git push", "block", "never run git push from an agent")
        self.pat("PAT-0002", "Bash :: any~git", "remind", "run git push from an agent after review")
        self.assertEqual(len(self.lint()[0]), 1)

    def test_naming_the_other_pat_marks_an_exception(self):
        self.pat("PAT-0001", "Write :: path~docs/p2/", "block", "never write reports under docs/p2")
        self.pat("PAT-0002", "Write :: path~docs/p2/x", "remind", "write reports under docs/p2 (exception to PAT-0001)")
        self.assertEqual(self.lint()[0], [])

    def test_inactive_pat_is_ignored(self):
        self.pat("PAT-0001", "Write :: path~docs/p2/", "block", "never write reports under docs/p2", status="superseded")
        self.pat("PAT-0002", "Write :: path~docs/p2/x", "remind", "write reports under docs/p2")
        self.assertEqual(self.lint()[0], [])

    def test_trigger_b_is_checked_too(self):
        self.pat("PAT-0001", "Write :: path~docs/p2/", "block", "never write reports under docs/p2")
        self.pat("PAT-0002", "Bash :: cmd~zzz", "remind", "unrelated", extra="trigger_b: Write :: path~docs/p2/x\naction_b: remind\nrule_b: write reports under docs/p2\n")
        lines = self.lint()[0]
        self.assertEqual(len(lines), 1)
        self.assertIn("trigger_b", lines[0])


class BadAndKnown(PatDir):
    def test_unknown_action_and_bad_trigger_are_reported(self):
        self.pat("PAT-0001", "Write :: path~docs/p2/", "blokc", "never write reports under docs/p2")
        self.pat("PAT-0002", "Write :: pathh~docs", "remind", "x")
        lines = self.lint()[0]
        self.assertEqual(len(lines), 2)
        self.assertTrue(all(line.startswith("PAT-LINT BAD") for line in lines))

    def test_known_pair_is_acknowledged_and_stale_known_is_reported(self):
        self.pat("PAT-0001", "Write :: path~docs/p2/", "block", "never write reports under docs/p2")
        self.pat("PAT-0002", "Write :: path~docs/p2/x", "remind", "write reports under docs/p2")
        known = os.path.join(self.d.name, "known.json")
        with open(known, "w", encoding="utf-8") as f:
            f.write('{"pairs": {"PAT-0001|PAT-0002": "owner decides", "PAT-0009|PAT-0010": "gone"}}')
        lines, summary = self.lint(known)
        self.assertEqual(len(lines), 1)
        self.assertIn("STALE", lines[0])
        self.assertIn("1 known pair(s) acknowledged", summary)

    def test_known_pair_without_reason_is_refused(self):
        known = os.path.join(self.d.name, "known.json")
        with open(known, "w", encoding="utf-8") as f:
            f.write('{"pairs": {"PAT-0001|PAT-0002": ""}}')
        with self.assertRaises(ValueError):
            self.lint(known)


class RegexWitnesses(unittest.TestCase):
    def test_witnesses_satisfy_their_regex(self):
        for rx in (r"docs/(p2|closed)/", r"(PREREG|CARD_)[^/]*\.md$", r"\bgit\b.*\bpush\b", r"Edit|Write|MultiEdit", r"[a-z]+_\d{2}"):
            found = pat_lint.witnesses(rx)
            self.assertTrue(found, rx)
            self.assertTrue(all(__import__("re").search(rx, w) for w in found), (rx, found))


if __name__ == "__main__":
    unittest.main()
