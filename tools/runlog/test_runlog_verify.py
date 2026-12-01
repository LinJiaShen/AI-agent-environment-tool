import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, "runlog.py")
PY_EXIT = '"%s" -c "import sys; sys.exit(%%d)"' % sys.executable


class VerifiableOutputs(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.addCleanup(self.d.cleanup)
        self.log = os.path.join(self.d.name, "RUN_LOG.tsv")
        self.env = dict(os.environ, RUNLOG_FILE=self.log, RUNLOG_AGENT_DIR=self.d.name, PYTHONUTF8="1")
        self.out_a = os.path.join(self.d.name, "a.kml")
        self.out_b = os.path.join(self.d.name, "b.csv")
        for p, t in ((self.out_a, "alpha\n"), (self.out_b, "1,2,3\n")):
            with open(p, "w", encoding="utf-8", newline="\n") as f:
                f.write(t)

    def rl(self, *args):
        r = subprocess.run([sys.executable, TOOL] + list(args), capture_output=True, text=True, env=self.env, encoding="utf-8", stdin=subprocess.DEVNULL)
        return r.returncode, r.stdout, r.stderr

    def add(self, *extra, card="C1", params="p"):
        return self.rl("add", "--card", card, "--agent", "a", "--type", "replay", "--exe-sha", "ab12cd34", "--input-session", "s",
                       "--params", params, "--status", "OK", "--integrity", "PASS", *extra)

    def test_match_then_mismatch_then_missing(self):
        rc, out, err = self.add("--output", self.out_a, "--outputs", self.out_a, self.out_b)
        self.assertEqual(rc, 0, err)
        rid = out.strip()
        rc, out, _ = self.rl("verify", rid)
        self.assertEqual(rc, 0)
        self.assertEqual(out.count("MATCH"), 2)
        self.assertEqual(self.rl("check")[0], 0)
        with open(self.out_a, "a", encoding="utf-8") as f:
            f.write("tampered\n")
        rc, out, _ = self.rl("verify", rid)
        self.assertNotEqual(rc, 0)
        self.assertIn("MISMATCH", out)
        rc, out, _ = self.rl("check")
        self.assertEqual(rc, 1)
        self.assertIn("HASH MISMATCH", out)
        os.remove(self.out_b)
        rc, out, _ = self.rl("verify", rid)
        self.assertNotEqual(rc, 0)
        self.assertIn("MISSING", out)
        self.assertIn("HASH MISSING", self.rl("check")[1])

    def test_hash_finding_can_be_acknowledged(self):
        rid = self.add("--outputs", self.out_a)[1].strip()
        with open(self.out_a, "a", encoding="utf-8") as f:
            f.write("changed\n")
        self.assertEqual(self.rl("check")[0], 1)
        self.assertEqual(self.rl("ack", "HASH", "%s|%s" % (rid, os.path.abspath(self.out_a).replace("\\", "/")), "--reason", "re-exported on purpose")[0], 0)
        self.assertEqual(self.rl("check")[0], 0)

    def test_verify_cmd_exit_code_decides(self):
        rid = self.add("--outputs", self.out_a, "--verify-cmd", PY_EXIT % 3)[1].strip()
        rc, out, _ = self.rl("verify", rid)
        self.assertNotEqual(rc, 0)
        self.assertIn("rc=3", out)
        rid = self.add("--verify-cmd", PY_EXIT % 0, card="C2", params="p2")[1].strip()
        rc, out, _ = self.rl("verify", rid)
        self.assertEqual(rc, 0)
        self.assertIn("rc=0", out)

    def test_register_columns_unchanged_and_plain_row_not_verifiable(self):
        self.assertEqual(self.add("--outputs", self.out_a)[0], 0)
        with open(self.log, encoding="utf-8") as f:
            self.assertEqual(f.readline().rstrip("\n").split("\t")[0:3], ["run_id", "ts", "card"])
            self.assertEqual(len(f.readline().split("\t")), 13)
        rid = self.add(card="C2", params="p2")[1].strip()
        rc, out, err = self.rl("verify", rid)
        self.assertEqual(rc, 2)
        self.assertIn("no recorded", err)
        self.assertEqual(self.rl("verify", "R999999")[0], 2)
        self.assertEqual(self.rl("check")[0], 0)

    def test_missing_output_at_add_records_nothing(self):
        rc, _, err = self.add("--outputs", os.path.join(self.d.name, "absent.bin"))
        self.assertEqual(rc, 2)
        self.assertIn("absent.bin", err)
        self.assertFalse(os.path.exists(self.log))

    def test_cmd_add_accepts_a_namespace_built_before_the_new_options_existed(self):
        import argparse
        import contextlib
        import importlib.util
        spec = importlib.util.spec_from_file_location("runlog_under_test", TOOL)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        old = dict(os.environ)
        os.environ["RUNLOG_FILE"] = self.log
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(old)))
        legacy = argparse.Namespace(type="replay", status="OK", card="C1", agent="a", exe_sha="ab12cd34", input_sha="", input_id="", input_session="s",
                                    ts="", params="p", output=[], integrity="PASS", notes="")
        with contextlib.redirect_stdout(open(os.devnull, "w")):
            self.assertEqual(module.cmd_add(legacy), 0)

    def test_malformed_sidecar_is_a_hard_error(self):
        self.add("--outputs", self.out_a)
        with open(self.log + ".outputs.jsonl", "a", encoding="utf-8") as f:
            f.write("{not json\n")
        self.assertEqual(self.rl("check")[0], 2)
        self.assertEqual(self.rl("add", "--card", "C3", "--agent", "a", "--type", "other")[0], 2)


if __name__ == "__main__":
    unittest.main()
