import dataclasses
import json
import tempfile
import unittest
from pathlib import Path

from arena.checks import evaluate, verdict
from arena.task import list_tasks, load_task


class TaskSpecTests(unittest.TestCase):
    def test_bundled_tasks_load(self):
        self.assertEqual(list_tasks(), ["invoice-rollup", "log-triage"])
        for task_id in list_tasks():
            task = load_task(task_id)
            self.assertTrue(task.files and task.checks and task.skills and task.tools)
            self.assertNotIn("fetch_url", task.tools)

    def test_fingerprint_is_stable_and_sensitive(self):
        task = load_task("invoice-rollup")
        self.assertEqual(task.fingerprint(), load_task("invoice-rollup").fingerprint())
        variants = [
            dataclasses.replace(task, prompt=task.prompt + " "),
            dataclasses.replace(task, tools=task.tools + ("fetch_url",)),
            dataclasses.replace(task, time_cap_s=task.time_cap_s + 1),
            dataclasses.replace(task, files={**task.files, "rates.json": b"{}"}),
            dataclasses.replace(task, skills={**task.skills, "extra": "x"}),
            dataclasses.replace(task, checks=task.checks[:-1]),
        ]
        prints = {v.fingerprint() for v in variants}
        self.assertEqual(len(prints), len(variants))
        self.assertNotIn(task.fingerprint(), prints)


class CheckTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        (self.root / "a.json").write_text(json.dumps({"n": 3, "s": "3", "t": {"x": 1.234, "ok": True}}))
        (self.root / "a.md").write_text("Top customer: Globex\nsecond line\n")

    def tearDown(self):
        self._tmp.cleanup()

    def one(self, spec):
        return evaluate(self.root, [spec])[0]

    def test_file_exists(self):
        self.assertTrue(self.one({"type": "file_exists", "path": "a.json"}).passed)
        self.assertFalse(self.one({"type": "file_exists", "path": "nope.json"}).passed)

    def test_json_value_is_type_strict(self):
        self.assertTrue(self.one({"type": "json_value", "path": "a.json", "pointer": "n", "equals": 3}).passed)
        # "3" is not 3: a count written as a string is a wrong answer.
        self.assertFalse(self.one({"type": "json_value", "path": "a.json", "pointer": "s", "equals": 3}).passed)
        self.assertFalse(self.one({"type": "json_value", "path": "a.json", "pointer": "zz", "equals": 3}).passed)

    def test_json_value_tolerance(self):
        spec = {"type": "json_value", "path": "a.json", "pointer": "t.x", "equals": 1.23, "tolerance": 0.005}
        self.assertTrue(self.one(spec).passed)
        self.assertFalse(self.one({**spec, "equals": 1.25}).passed)
        # Neither a string nor a boolean is a number near anything.
        self.assertFalse(self.one({**spec, "pointer": "s", "equals": 3}).passed)
        self.assertFalse(self.one({**spec, "pointer": "t.ok", "equals": 1}).passed)

    def test_json_keys_and_text(self):
        self.assertTrue(self.one({"type": "json_keys", "path": "a.json", "pointer": "t", "equals": ["ok", "x"]}).passed)
        self.assertFalse(self.one({"type": "json_keys", "path": "a.json", "pointer": "t", "equals": ["x"]}).passed)
        self.assertTrue(self.one({"type": "text_contains", "path": "a.md", "text": "Globex"}).passed)
        self.assertFalse(self.one({"type": "text_contains", "path": "a.md", "text": "Acme"}).passed)
        self.assertTrue(self.one({"type": "text_matches", "path": "a.md", "pattern": r"^second"}).passed)

    def test_broken_or_missing_json_fails_instead_of_raising(self):
        (self.root / "bad.json").write_text("{not json")
        for path in ("bad.json", "missing.json"):
            self.assertFalse(self.one({"type": "json_value", "path": path, "pointer": "n", "equals": 3}).passed)

    def test_unknown_check_type_is_an_error(self):
        with self.assertRaises(ValueError):
            self.one({"type": "llm_judge", "path": "a.md"})

    def test_verdict_needs_every_check(self):
        results = evaluate(
            self.root,
            [{"type": "file_exists", "path": "a.json"}, {"type": "file_exists", "path": "nope"}],
        )
        self.assertEqual(verdict(results), (False, 0.5))
        self.assertEqual(verdict([]), (False, 0.0))


if __name__ == "__main__":
    unittest.main()
