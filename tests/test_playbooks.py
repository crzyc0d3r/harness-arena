import tempfile
import unittest
from pathlib import Path

from arena.checks import evaluate, verdict
from arena.playbooks import PLAYBOOKS
from arena.task import load_task


def grade(task, playbook, faults):
    inputs = {rel: task.files[rel].decode() for rel in playbook.input_files}
    outputs = playbook.compute(inputs, frozenset(faults))
    with tempfile.TemporaryDirectory() as tmp:
        for rel, content in outputs.items():
            if content is not None:
                (Path(tmp) / rel).write_text(content, encoding="utf-8")
        return verdict(evaluate(Path(tmp), task.checks))


class PlaybookTests(unittest.TestCase):
    def test_fault_free_solution_passes_every_check(self):
        for task_id, playbook in PLAYBOOKS.items():
            passed, reward = grade(load_task(task_id), playbook, set())
            self.assertTrue(passed, task_id)
            self.assertEqual(reward, 1.0)

    def test_every_single_fault_is_caught_by_the_checks(self):
        # If a mistake could slip past the grader, a sloppy configuration would be scored as
        # a pass and the whole ranking would be meaningless.
        for task_id, playbook in PLAYBOOKS.items():
            task = load_task(task_id)
            for step in playbook.steps:
                passed, reward = grade(task, playbook, {step.name})
                self.assertFalse(passed, f"{task_id}: fault in {step.name} was not caught")
                self.assertLess(reward, 1.0)

    def test_playbook_inputs_and_outputs_match_the_task(self):
        for task_id, playbook in PLAYBOOKS.items():
            task = load_task(task_id)
            self.assertTrue(set(playbook.input_files) <= set(task.files))
            written = {rel for step in playbook.steps for rel in step.writes}
            checked = {c["path"] for c in task.checks}
            self.assertEqual(written, checked)

    def test_expected_values_agree_with_an_independent_recount(self):
        # Recount the log-triage answer with different code from the playbook's.
        task = load_task("log-triage")
        seen, counts = set(), {}
        for line in task.files["app.log"].decode().splitlines():
            stamp, level, service, req = line.split()[:4]
            if "T02:" in stamp and level == "ERROR" and req not in seen:
                seen.add(req)
                counts[service] = counts.get(service, 0) + 1
        expected = {
            c["pointer"].split(".")[1]: c["equals"]
            for c in task.checks
            if c.get("pointer", "").endswith(".errors")
        }
        self.assertEqual(counts, expected)


if __name__ == "__main__":
    unittest.main()
