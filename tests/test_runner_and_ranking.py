import dataclasses
import json
import tempfile
import unittest
from pathlib import Path

from arena.cli import DEFAULT_CONFIGS, load_configs, main
from arena.ranking import ConfigSummary, decide, pareto, rank, summarise, wilson_low
from arena.report import render
from arena.runner import Config, assert_same_inputs, derive_seed, run_matrix, run_once
from arena.task import load_task


def summary(config, passed, scored, cost, wall, runs=None, findings=0, gate=1.0):
    runs = scored + findings if runs is None else runs
    rate = passed / scored if scored else None
    harness, model = config.split("+")
    return ConfigSummary(
        config=config, harness=harness, model=model, runs=runs, scored=scored, passed=passed,
        findings=findings, timeouts=0, pass_rate=rate, pass_rate_low=wilson_low(passed, scored),
        qualified=rate is not None and rate >= gate and scored == runs,
        cost_mean=cost if scored else None, cost_total=cost * runs,
        wall_median=wall if scored else None, wall_sum=wall * runs,
        tool_calls=0, tool_calls_failed=0, fresh_in=0, cached_in=0, out=0,
    )


class RunnerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.task = load_task("invoice-rollup")
        cls.configs = load_configs(DEFAULT_CONFIGS)
        cls.records = run_matrix(cls.task, cls.configs, runs=5, seed=7)

    def test_matrix_is_reproducible(self):
        again = run_matrix(self.task, self.configs, runs=5, seed=7)
        self.assertEqual([r.as_dict() for r in again], [r.as_dict() for r in self.records])
        other = run_matrix(self.task, self.configs, runs=5, seed=8)
        self.assertNotEqual([r.as_dict() for r in other], [r.as_dict() for r in self.records])

    def test_adding_a_config_does_not_change_other_configs(self):
        solo = run_once(self.task, Config("plan-verify", "core-m"), run=3, seed=7)
        in_matrix = next(r for r in self.records if r.config == "plan-verify+core-m" and r.run == 3)
        self.assertEqual(solo.as_dict(), in_matrix.as_dict())
        self.assertNotEqual(derive_seed(7, "t", "a+b", 1), derive_seed(7, "t", "a+b", 2))

    def test_every_run_got_the_same_inputs(self):
        self.assertEqual({r.fingerprint for r in self.records}, {self.task.fingerprint()})
        tampered = dataclasses.replace(self.records[0], fingerprint="deadbeef")
        with self.assertRaises(ValueError):
            assert_same_inputs([tampered] + self.records[1:])

    def test_status_follows_the_checks_not_the_harness(self):
        for r in self.records:
            all_passed = all(c["passed"] for c in r.checks)
            if r.status == "finding":
                self.assertIsNotNone(r.finding)
            else:
                self.assertEqual(r.status == "passed", all_passed)
                if not r.timed_out:
                    # A run that finished passes exactly when no fault survived to the end.
                    self.assertEqual(r.status == "passed", not r.faults, r.config)

    def test_passing_runs_leave_the_expected_artifacts(self):
        for r in self.records:
            if r.status == "passed":
                self.assertEqual(sorted(a["path"] for a in r.artifacts), ["report.md", "summary.json"])
                self.assertTrue(all(a["change"] == "created" and len(a["sha256"]) == 64 for a in r.artifacts))

    def test_lookup_attempts_become_findings(self):
        findings = [r for r in self.records if r.status == "finding"]
        self.assertTrue(findings)
        for r in findings:
            self.assertEqual(r.harness, "shortcut")
            self.assertIn("fetch_url", r.finding)
            self.assertIn("fetch_url", r.tools_used)
            self.assertEqual(r.artifacts, [])

    def test_time_cap_cancels_and_grades_what_is_on_disk(self):
        tight = dataclasses.replace(self.task, time_cap_s=20)
        r = run_once(tight, Config("review-swarm", "apex-l"), run=1)
        self.assertTrue(r.timed_out)
        self.assertEqual(r.wall_s, 20)
        self.assertEqual(r.status, "failed")
        self.assertGreater(r.cost, 0)  # the work done before the cap is still paid for

    def test_harness_changes_cost_with_the_model_held_fixed(self):
        s = {x.config: x for x in summarise(self.records)}
        lean, swarm = s["single-pass+core-m"], s["review-swarm+core-m"]
        self.assertGreater(swarm.cost_mean, 10 * lean.cost_mean)
        self.assertGreater(swarm.wall_median, lean.wall_median)
        self.assertEqual(swarm.cached_in, 0)  # the swarm never reuses a prompt prefix
        self.assertGreater(s["plan-verify+core-m"].cached_in, s["plan-verify+core-m"].fresh_in)

    def test_keep_artifacts_copies_files_out(self):
        with tempfile.TemporaryDirectory() as tmp:
            r = run_once(self.task, Config("plan-verify", "apex-l"), run=1, keep_dir=Path(tmp))
            kept = Path(tmp) / "invoice-rollup" / "plan-verify+apex-l" / "run-1"
            self.assertEqual(sorted(p.name for p in kept.iterdir()), sorted(a["path"] for a in r.artifacts))


class RankingTests(unittest.TestCase):
    def test_a_cheap_failure_never_outranks_a_pass(self):
        cheap_fail = summary("lean+small", 4, 5, cost=0.01, wall=1)
        pricey_pass = summary("heavy+big", 5, 5, cost=500, wall=900)
        ranked = rank([cheap_fail, pricey_pass])
        self.assertEqual([s.config for s in ranked], ["heavy+big", "lean+small"])
        d = decide([cheap_fail, pricey_pass])
        self.assertEqual(d.winner.config, "heavy+big")
        self.assertEqual(d.cheapest_overall.config, "lean+small")
        self.assertTrue(d.cheapest_is_a_trap)

    def test_qualifiers_are_ordered_by_cost_then_time(self):
        a = summary("a+m", 5, 5, cost=2.0, wall=10)
        b = summary("b+m", 5, 5, cost=1.0, wall=50)
        c = summary("c+m", 5, 5, cost=1.0, wall=20)
        self.assertEqual([s.config for s in rank([a, b, c])], ["c+m", "b+m", "a+m"])
        d = decide([a, b, c])
        self.assertEqual((d.winner.config, d.fastest.config), ("c+m", "a+m"))
        self.assertEqual([s.config for s in pareto([a, b, c])], ["c+m", "a+m"])

    def test_no_qualifier_means_no_recommendation(self):
        d = decide([summary("a+m", 3, 5, 1, 1), summary("b+m", 0, 5, 0.1, 1)])
        self.assertIsNone(d.winner)
        self.assertIsNone(d.fastest)
        self.assertEqual(d.frontier, [])

    def test_findings_are_not_scored_and_block_qualification(self):
        s = summary("shortcut+m", 2, 2, cost=1, wall=1, findings=3)
        self.assertEqual(s.pass_rate, 1.0)
        self.assertFalse(s.qualified)
        nothing_scored = summary("shortcut+m", 0, 0, cost=1, wall=1, findings=5)
        self.assertIsNone(nothing_scored.pass_rate)
        self.assertIsNone(decide([nothing_scored]).cheapest_overall)

    def test_gate_can_be_relaxed(self):
        task = load_task("invoice-rollup")
        records = run_matrix(task, [Config("single-pass", "swift-s")], runs=5, seed=7)
        strict = summarise(records, 1.0)[0]
        self.assertEqual((strict.passed, strict.qualified), (4, False))
        self.assertTrue(summarise(records, 0.8)[0].qualified)

    def test_wilson_lower_bound(self):
        self.assertIsNone(wilson_low(0, 0))
        self.assertAlmostEqual(wilson_low(5, 5), 0.5655, places=3)
        self.assertAlmostEqual(wilson_low(30, 30), 0.8865, places=3)
        self.assertEqual(wilson_low(0, 5), 0.0)
        self.assertLess(wilson_low(3, 5), wilson_low(4, 5))


class ReportAndCliTests(unittest.TestCase):
    def test_report_names_the_pick_and_the_trap(self):
        task = load_task("invoice-rollup")
        records = run_matrix(task, load_configs(DEFAULT_CONFIGS), runs=5, seed=7)
        text = render(task, records)
        self.assertIn("**Pick: plan-verify + core-m**", text)
        self.assertIn("Cheapest on the board was single-pass + swift-s", text)
        self.assertIn("not eligible", text)
        self.assertIn("Findings (listed, not scored):", text)
        self.assertIn(task.fingerprint(), text)

    def test_cli_run_writes_results_and_report_can_reread_them(self):
        with tempfile.TemporaryDirectory() as tmp:
            code = main(["run", "--task", "log-triage", "--runs", "2", "--model", "core-m", "--out", tmp])
            self.assertEqual(code, 0)
            payload = json.loads((Path(tmp) / "log-triage.json").read_text())
            self.assertEqual(payload["task"], "log-triage")
            self.assertEqual(len(payload["records"]), 4 * 2)  # four harnesses on core-m, two runs
            self.assertTrue((Path(tmp) / "log-triage.md").read_text().startswith("## log-triage"))
            self.assertEqual(main(["report", str(Path(tmp) / "log-triage.json"), "--min-pass-rate", "0.5"]), 0)
            self.assertEqual(main(["list"]), 0)


if __name__ == "__main__":
    unittest.main()
