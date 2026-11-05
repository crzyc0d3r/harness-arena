import tempfile
import unittest
from pathlib import Path

from arena.ledger import Ledger, TimeCapExceeded
from arena.models import get_model
from arena.tools import PolicyViolation, ToolBox
from arena.workspace import Workspace, WorkspaceEscape


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.ws = Workspace(Path(self._tmp.name) / "ws")
        self.ws.stage({"in.txt": b"hello", "sub/data.csv": b"a,b\n"})

    def tearDown(self):
        self._tmp.cleanup()

    def test_paths_cannot_escape(self):
        for bad in ("../x", "/etc/passwd", "sub/../../x", "C:/Windows/x", "..\\x"):
            with self.assertRaises(WorkspaceEscape, msg=bad):
                self.ws.resolve(bad)
        self.assertTrue(self.ws.resolve("sub/data.csv").is_file())

    def test_artifacts_are_created_or_modified_files_only(self):
        self.assertEqual(self.ws.artifacts(), [])
        (self.ws.root / "out.json").write_text("{}")
        (self.ws.root / "in.txt").write_text("changed")
        got = {a.path: a.change for a in self.ws.artifacts()}
        self.assertEqual(got, {"out.json": "created", "in.txt": "modified"})


class ToolBoxTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.ws = Workspace(Path(self._tmp.name) / "ws")
        self.ws.stage({"in.txt": b"hello"})
        self.ledger = Ledger(get_model("core-m"), time_cap_s=60)
        self.box = ToolBox(self.ws, ("read_file", "write_file", "list_files"), self.ledger)

    def tearDown(self):
        self._tmp.cleanup()

    def test_calls_are_logged_and_billed(self):
        self.assertEqual(self.box.read_file("in.txt"), "hello")
        self.assertIsNone(self.box.read_file("missing.txt"))  # a failed call, not an exception
        self.box.write_file("out/a.txt", "x")
        self.assertEqual(self.box.list_files(), ["in.txt", "out/a.txt"])
        self.assertEqual(self.ledger.usage.tool_calls, 4)
        self.assertEqual(self.ledger.usage.tool_calls_failed, 1)
        self.assertEqual([c.ok for c in self.box.calls], [True, False, True, True])

    def test_ungranted_tool_is_a_policy_violation(self):
        with self.assertRaises(PolicyViolation):
            self.box.fetch_url("https://example.invalid/answer")
        self.assertEqual(self.box.calls[-1].name, "fetch_url")
        read_only = ToolBox(self.ws, ("read_file",), self.ledger)
        with self.assertRaises(PolicyViolation):
            read_only.write_file("x.txt", "nope")
        self.assertFalse((self.ws.root / "x.txt").exists())

    def test_escaping_the_workspace_is_a_policy_violation(self):
        with self.assertRaises(PolicyViolation):
            self.box.read_file("../../etc/passwd")
        with self.assertRaises(PolicyViolation):
            self.box.write_file("/tmp/arena-escape.txt", "nope")


class LedgerTests(unittest.TestCase):
    def test_token_classes_are_kept_apart_and_priced_apart(self):
        m = get_model("core-m")
        ledger = Ledger(m, time_cap_s=10_000)
        ledger.model_call(fresh_in=1000, cached_in=9000, out=500)
        u = ledger.usage
        self.assertEqual((u.fresh_in, u.cached_in, u.out, u.model_calls), (1000, 9000, 500, 1))
        expected = (1000 * m.price_in + 9000 * m.price_cached + 500 * m.price_out) / 1e6
        self.assertAlmostEqual(ledger.cost, expected)
        # The same prompt with nothing cached costs more: caching must show up as a saving.
        cold = Ledger(m, time_cap_s=10_000)
        cold.model_call(fresh_in=10_000, cached_in=0, out=500)
        self.assertGreater(cold.cost, ledger.cost)
        self.assertGreater(cold.usage.wall_s, ledger.usage.wall_s)

    def test_time_cap_stops_the_clock_and_raises(self):
        ledger = Ledger(get_model("apex-l"), time_cap_s=5)
        with self.assertRaises(TimeCapExceeded):
            ledger.model_call(fresh_in=1000, cached_in=0, out=5000)
        self.assertTrue(ledger.timed_out)
        self.assertEqual(ledger.usage.wall_s, 5)
        self.assertEqual(ledger.usage.out, 5000)  # generated, so billed


if __name__ == "__main__":
    unittest.main()
