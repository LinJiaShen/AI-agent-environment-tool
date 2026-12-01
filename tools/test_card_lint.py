import os
import shutil
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import card_lint


def rules(text):
    return {(lv, r) for lv, r, _, _ in card_lint.lint_text(text)}


class CountScope(unittest.TestCase):
    def test_count_mismatch_flagged(self):
        self.assertIn(("FAIL", "R1"), rules("N is fixed at 4 (covering A1–A2+B)"))

    def test_count_match_clean(self):
        self.assertEqual(rules("N is fixed at 4 (covering A1–A3+B)"), set())

    def test_prefix_with_named_ids_needs_check(self):
        text = "first N updates\nN is fixed at 4 (covering position 78590+V1–V3)"
        self.assertIn(("CHECK", "R1"), rules(text))

    def test_prefix_without_ids_clean(self):
        text = "first N updates\nN is fixed at 4 (covering position+V1–V3)"
        self.assertEqual(rules(text), set())

    def test_seed_sum_mismatch(self):
        self.assertIn(("FAIL", "R1"), rules("flag on: seeds 180, 210, 240 = 6 runs"))

    def test_seed_sum_match(self):
        self.assertEqual(rules("flag on: seeds 180, 210, 240 = 3 runs"), set())

    def test_quoted_negative_example_ignored(self):
        self.assertEqual(rules("for example (P12: N = 4 (covering A1+B))"), set())


class Population(unittest.TestCase):
    base = "Required reading: `docs/p2/POP_REPORT.md`\nE is the maximum over the mode-3 epochs of the success seeds"

    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="cl_")
        self.addCleanup(shutil.rmtree, self.root, True)
        os.makedirs(os.path.join(self.root, "docs", "p2"))
        with open(os.path.join(self.root, "docs", "p2", "POP_REPORT.md"), "w", encoding="utf-8") as f:
            f.write("| seed | result |\n|---|---|\n| 240 | degraded |\n")
        saved = card_lint.ROOT
        card_lint.ROOT = self.root
        self.addCleanup(setattr, card_lint, "ROOT", saved)

    def test_degraded_not_excluded_flagged(self):
        self.assertIn(("FAIL", "R3"), rules(self.base))

    def test_degraded_mentioned_clean(self):
        self.assertEqual(rules(self.base + "; exclude degraded seeds"), set())

    def test_no_aggregate_clean(self):
        self.assertEqual(rules("Required reading: `docs/p2/POP_REPORT.md`\nlist every seed"), set())

    def test_missing_report_is_reported_not_skipped(self):
        self.assertIn(("CHECK", "R3"), rules("Required reading: `docs/p2/NOPE.md`\nE is the maximum over the mode-3 epochs of the success seeds"))


class LengthAndPointerRules(unittest.TestCase):
    def test_threshold_boundary(self):
        at = "\n".join("line %d" % i for i in range(card_lint.CARD_LINES_P90))
        over = at + "\none more line"
        self.assertNotIn(("WARN", "R4"), rules(at))
        self.assertIn(("WARN", "R4"), rules(over))

    def test_blank_lines_not_counted(self):
        text = "\n\n".join("line %d" % i for i in range(card_lint.CARD_LINES_P90))
        self.assertNotIn(("WARN", "R4"), rules(text))

    def test_r5_pointer_forms(self):
        self.assertIn(("CHECK", "R5"), rules("Please modify the code so the output is more accurate"))
        self.assertNotIn(("CHECK", "R5"), rules("Please modify the code: core.c:120"))
        self.assertNotIn(("CHECK", "R5"), rules("Please modify the code, entry point update_state()"))
        self.assertNotIn(("CHECK", "R5"), rules("This card changes no code and only reads data"))


class WritesDeclaration(unittest.TestCase):
    def levels(self, text, name):
        return {(lv, r) for lv, r, _, _ in card_lint.lint_text(text, "docs/cards/" + name)}

    def test_new_card_without_writes_fails(self):
        self.assertIn(("FAIL", "R6"), self.levels("limit 5 minutes\n", "CARD_X_20261201.md"))

    def test_new_card_with_writes_is_clean(self):
        self.assertNotIn(("FAIL", "R6"), self.levels("WRITES: docs/p2/X.md, tools/x/**\n", "CARD_X_20261202.md"))

    def test_old_card_and_unnamed_text_are_not_chased(self):
        self.assertNotIn(("FAIL", "R6"), self.levels("limit 5 minutes\n", "CARD_X_20261130.md"))
        self.assertNotIn(("FAIL", "R6"), {(lv, r) for lv, r, _, _ in card_lint.lint_text("limit 5 minutes\n")})

    def test_empty_and_overbroad_writes_fail(self):
        self.assertIn(("FAIL", "R6"), self.levels("WRITES:\n", "CARD_X_20261201.md"))
        self.assertIn(("FAIL", "R6"), self.levels("WRITES: **\n", "CARD_X_20261201.md"))
        self.assertIn(("FAIL", "R6"), self.levels("WRITES: ../outside/**\n", "CARD_X_20261201.md"))

    def test_writes_line_parsing_and_glob_semantics(self):
        globs = card_lint.card_writes("# t\nWRITES: `docs/p2/R.md`, tools/x/**, D:/other/**, tools/card_lint*\n")
        self.assertEqual(globs, ["docs/p2/R.md", "tools/x/**", "D:/other/**", "tools/card_lint*"])
        self.assertIsNone(card_lint.card_writes("no declaration\n"))
        self.assertTrue(card_lint.writes_allow(globs, "docs/p2/R.md"))
        self.assertTrue(card_lint.writes_allow(globs, "tools/x/a/b.py"))
        self.assertTrue(card_lint.writes_allow(globs, "tools/card_lint.py"))
        self.assertTrue(card_lint.writes_allow(globs, "tools/y.py", "D:/other/z/w.txt"))
        self.assertFalse(card_lint.writes_allow(globs, "tools/y/a.py"))
        self.assertFalse(card_lint.writes_allow(globs, "docs/p2/R.md.bak"))
        self.assertFalse(card_lint.writes_allow(["tools/*.py"], "tools/a/b.py"))


if __name__ == "__main__":
    unittest.main()
