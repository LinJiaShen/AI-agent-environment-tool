import os
import sys
import unittest

sys.dont_write_bytecode = True
HOOKS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "claude", "hooks")
sys.path.insert(0, HOOKS)
import comment_budget as CB

C_BODY = "int f(void)\n{\n  return 1;\n}\n"
PY_BODY = "def f():\n    return 1\n"


def counted(text, family):
    return CB.counted_comments(CB.scan(text, family))


def insert_c(comment):
    return counted("int f(void)\n{\n  %s\n  return 1;\n}\n" % comment, "c")


def insert_py(comment):
    return counted("def f():\n    %s\n    return 1\n" % comment, "py")


class WhitelistTests(unittest.TestCase):
    def test_tagged_lines_are_exempt_in_both_families(self):
        for tag in ("UNIT", "ICD", "REF", "CONST"):
            self.assertEqual(insert_c("// %s: text" % tag), [], tag)
            self.assertEqual(insert_c("/* %s: text */" % tag), [], tag)
            self.assertEqual(insert_py("# %s: text" % tag), [], tag)

    def test_trailing_tagged_comment_is_exempt(self):
        self.assertEqual(counted("double v = 1.0;  // UNIT: m/s\n", "c"), [])
        self.assertEqual(counted("v = 1.0  # UNIT: m/s\n", "py"), [])

    def test_untagged_lines_still_counted(self):
        self.assertEqual(len(insert_c("// sum of both")), 1)
        self.assertEqual(len(insert_py("# sum of both")), 1)
        self.assertEqual(len(insert_c("// [CAMINT v1.2] changed")), 1)

    def test_fake_prefixes_still_counted(self):
        for fake in ("UNITS: m", "UNIT m", "unit: m", "XUNIT: m", "UNIT:m", "CONSTANT: 1", "REFS: a", "ICD : a", "TODO UNIT: m"):
            self.assertEqual(len(insert_c("// " + fake)), 1, fake)
            self.assertEqual(len(insert_py("# " + fake)), 1, fake)

    def test_empty_tag_body_still_counted(self):
        self.assertEqual(len(insert_c("// UNIT:")), 1)
        self.assertEqual(len(insert_c("// UNIT: ")), 1)

    def test_overlong_tagged_line_still_counted(self):
        ok = "// UNIT: " + "x" * (CB.WHITELIST_MAX_WIDTH - len("// UNIT: "))
        too_long = ok + "x"
        self.assertEqual(len(ok), CB.WHITELIST_MAX_WIDTH)
        self.assertEqual(insert_c(ok), [])
        self.assertEqual(len(insert_c(too_long)), 1)
        self.assertEqual(len(insert_py("# UNIT: " + "x" * (CB.WHITELIST_MAX_WIDTH - len("# UNIT: ") + 1))), 1)

    def test_tag_must_start_the_comment(self):
        self.assertEqual(len(insert_c("// see UNIT: m")), 1)
        self.assertEqual(len(counted("int a;  // note UNIT: m\n", "c")), 1)

    def test_second_line_of_block_comment_is_not_exempt(self):
        self.assertEqual(len(counted("/* UNIT: m\n   more words */\nint a;\n", "c")), 1)


class DecideTests(unittest.TestCase):
    def decide(self, name, existing, old, new):
        import tempfile
        directory = tempfile.mkdtemp(prefix="cw_")
        path = os.path.join(directory, name)
        with open(path, "w", encoding="utf-8", newline="") as handle:
            handle.write(existing)
        try:
            return CB.decide({"tool_name": "Edit", "tool_input": {"file_path": path, "old_string": old, "new_string": new}})
        finally:
            os.remove(path)
            os.rmdir(directory)

    def test_adding_tagged_comment_allowed_untagged_blocked(self):
        self.assertFalse(self.decide("a.c", C_BODY, "  return 1;", "  // UNIT: m\n  return 1;")[0])
        self.assertTrue(self.decide("a.c", C_BODY, "  return 1;", "  // meters\n  return 1;")[0])
        self.assertFalse(self.decide("a.py", PY_BODY, "    return 1", "    # REF: eq 4.5\n    return 1")[0])
        self.assertTrue(self.decide("a.py", PY_BODY, "    return 1", "    # UNITS: m\n    return 1")[0])

    def test_changing_code_next_to_tagged_comment_not_stale(self):
        for tag in ("UNIT", "ICD", "REF"):
            text = "int f(void)\n{\n  // %s: m\n  return 1;\n}\n" % tag
            self.assertFalse(self.decide("a.c", text, "return 1;", "return 2;")[0], tag)
        self.assertFalse(self.decide("a.py", "v = 3.0  # UNIT: m/s\n", "v = 3.0", "v = 4.0")[0])

    def test_const_comment_must_follow_code(self):
        above = "int f(void)\n{\n  // CONST: 9.80665 from ISO 80000-3\n  return 9.80665;\n}\n"
        block, reason = self.decide("a.c", above, "return 9.80665;", "return 9.81;")
        self.assertTrue(block)
        self.assertIn("CONST: 9.80665", reason)
        self.assertTrue(self.decide("b.py", "g = 9.80665  # CONST: ISO 80000-3\n", "g = 9.80665", "g = 9.81")[0])
        self.assertFalse(self.decide("c.c", above, "  // CONST: 9.80665 from ISO 80000-3\n  return 9.80665;",
                                     "  // CONST: 9.81 rounded for display\n  return 9.81;")[0])
        self.assertFalse(self.decide("d.c", above, "  // CONST: 9.80665 from ISO 80000-3\n  return 9.80665;", "  return 9.81;")[0])

    def test_const_comment_is_still_exempt_from_the_count(self):
        self.assertFalse(self.decide("a.c", C_BODY, "  return 1;", "  // CONST: 1 by spec 4.2\n  return 1;")[0])


if __name__ == "__main__":
    unittest.main()
