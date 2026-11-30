import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, "runlog.py")


class OverwriteAck(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.addCleanup(self.d.cleanup)
        self.env = dict(os.environ, RUNLOG_FILE=os.path.join(self.d.name, "RUN_LOG.tsv"), PYTHONUTF8="1")

    def rl(self, *args):
        r = subprocess.run([sys.executable, TOOL] + list(args), capture_output=True, text=True, env=self.env, encoding="utf-8")
        return r.returncode, r.stdout, r.stderr

    def add(self, card, params, out):
        rc, _, err = self.rl("add", "--card", card, "--agent", "a", "--type", "replay", "--exe-sha", "ab12cd34", "--input-session", "s", "--params", params, "--output", out, "--status", "OK", "--integrity", "PASS")
        self.assertEqual(rc, 0, err)

    def test_overwrite_ack_covers_exactly_that_set_of_claimants(self):
        shared = os.path.join(self.d.name, "shared.json")
        open(shared, "w").close()
        self.add("C1", "p1", shared)
        self.add("C2", "p2", shared)
        self.assertIn("OVERWRITE RISK", self.rl("check")[1])
        self.assertEqual(self.rl("ack", "OVERWRITE", "R000001,R000002", "--reason", "cache hit re-registered")[0], 0)
        self.assertEqual(self.rl("check")[0], 0)
        self.add("C3", "p3", shared)
        rc, out, _ = self.rl("check")
        self.assertEqual(rc, 1)
        self.assertIn("R000001, R000002, R000003", out)


class DatalibIsTheProjectsOwn(OverwriteAck):
    def test_input_id_without_project_datalib_fails_loudly(self):
        rc, _, err = self.rl("add", "--card", "C1", "--agent", "a", "--type", "replay", "--exe-sha", "ab12cd34", "--input-id", "IN0001", "--params", "p", "--status", "OK", "--integrity", "PASS")
        self.assertNotEqual(rc, 0)
        self.assertIn("datalib module not found", err)
        self.assertNotIn(os.path.join("agent_harness", "tools", "datalib"), err)
        self.assertFalse(os.path.exists(self.env["RUNLOG_FILE"]))


if __name__ == "__main__":
    unittest.main()
