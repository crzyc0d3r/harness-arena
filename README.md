# harness-arena

Benchmark **agent harnesses** side by side: run one task across several harness × model
configurations, give every configuration the same prompt, files, tools, skills and evaluation
checks, and rank them **pass-first**. A configuration has to pass the task before its cost and
execution time are compared at all.

Everything here runs offline on the Python standard library. The harnesses and models are
small simulations, so a full matrix finishes in under a second and produces the same numbers
on every machine, which makes the arena's *rules* easy to read, test and change.

The idea follows Harness Arena in
**[HarnessRouter/harnessrouter](https://github.com/HarnessRouter/harnessrouter)** (Apache 2.0),
which runs real harnesses such as Codex, Claude Code, Hermes and Pi behind one protocol and
reports, in its README, a spread from 223 to 0.47 credits across eight configurations on one
task. This repository is an independent, self-contained model of that kind of benchmark, not a
client for it and not a source of numbers about any real product.

## Why benchmark the harness

Most agent benchmarks compare models. In production the model runs inside a harness: the loop
that decides what goes into the prompt, when files are read, whether work is re-checked,
whether sub-agents are spawned, and when the task is declared done. Those decisions change
three things a model leaderboard cannot show you:

| What changes | Why the harness causes it |
|---|---|
| **Cost** | A harness that re-reads every file in a fresh sub-agent context pays for the same tokens over and over; one that keeps a stable prompt prefix pays the cached rate. |
| **Wall time** | Review passes, sub-agent hand-offs and verbose reports are all generation time. |
| **Whether the task passes** | An unchecked single pass ships its first mistake. A loop that re-opens its own output catches most of them. A loop that is too slow runs out the clock. |

So the useful question is not "which model is best" but "which *runtime* should this task use,
and can a cheaper one still pass".

## How a run works

```mermaid
flowchart TD
    T["Task<br/>prompt · files · tools · skills · checks · time cap"] -->|fingerprint| M{"Matrix<br/>harness × model × N runs"}
    M --> W["Fresh workspace<br/>task files staged"]
    W --> H["Harness loop<br/>single-pass · plan-verify · review-swarm · shortcut"]
    H <-->|"turns"| SM["Simulated model<br/>accuracy · price · speed · context rot"]
    H -->|"read / write / list"| TB["ToolBox<br/>logs every call, workspace-only"]
    SM -.->|bills tokens, advances clock| L["Ledger<br/>fresh in · cached in · output · wall time"]
    TB -.->|bills calls| L
    L -->|"clock passes cap"| C["Cancelled<br/>graded as it stands"]
    TB -->|"tool not granted"| F["Finding<br/>listed, not scored"]
    H --> G["Checks<br/>deterministic, files only"]
    C --> G
    G --> R["Run record<br/>verdict · cost · time · tokens · artifacts"]
    F --> R
    R --> K{"Gate<br/>pass rate ≥ threshold,<br/>every run scored"}
    K -->|qualified| Q["Rank by cost, then time"]
    K -->|not qualified| X["Listed below, never recommended"]
```

The rules that decide a row:

1. **Same inputs.** A task is hashed (prompt, files, tools, skills, checks, time cap) into a
   fingerprint that is stamped on every run record. The runner refuses to rank records whose
   fingerprints differ, so the runtime is the only thing that changes.
2. **Correctness first.** A configuration qualifies only if its pass rate reaches the gate
   (default: every run) *and* every run was scorable. Only qualifiers are ordered by cost, then
   by time. A cheap configuration that fails is listed, flagged, and never recommended.
3. **No judge.** Checks are deterministic functions over the files a run left behind. No model
   is asked for an opinion, and `"7"` is not `7`.
4. **It did the task, not a lookup.** A run that calls a tool the task did not grant (the
   bundled `shortcut` harness tries a network fetch) or reaches outside its workspace becomes a
   *finding*: listed with its evidence, removed from the pass rate, and disqualifying for the
   configuration.
5. **The cap is part of the task.** A run still going at the time cap is cancelled and graded
   on whatever is on disk. That is a failure or a pass on the merits, never a finding.
6. **Tokens on one convention.** Fresh input, cached input and output are reported apart and
   never summed, and output includes thinking. Summing cached reads into input makes the most
   cache-friendly harness look like the most expensive one.
7. **Small samples are labelled.** Next to each `passed/scored` the table shows the 95% lower
   bound on the pass rate. Five out of five supports "at least 57%", not "always".

## Quick start

Python 3.10 or newer. There is nothing to install.

```bash
python -m arena list                       # bundled tasks, harnesses, models
python -m arena run                        # every task, default matrix, 5 runs each
python -m arena run --task invoice-rollup --runs 40
python -m arena run --task log-triage --model core-m          # hold the model fixed, compare harnesses
python -m arena run --task log-triage --harness plan-verify   # hold the harness fixed, compare models
python -m arena run --runs 40 --min-pass-rate 0.9 --out results --keep-artifacts
python -m arena report results/log-triage.json --min-pass-rate 0.8   # re-rank saved runs under another gate
python -m unittest discover -s tests       # 37 tests
```

`--out` writes `<task>.json` (every run record plus the ranking) and `<task>.md` (the table).
`--keep-artifacts` also copies the files each run produced to
`results/artifacts/<task>/<harness>+<model>/run-N/`.

## What it prints

`python -m arena run --task invoice-rollup` (seed 7, five runs per configuration):

| # | Harness | Model | Passed | At least | Gate | Cost / run | Median wall | Tool calls | Calls failed | Fresh in | Cached in | Output | Notes |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | plan-verify | core-m | 5/5 | 57% | pass | 5.18 | 32.8s | 43 | 0 | 21.0k | 102.0k | 11.0k |  |
| 2 | single-pass | apex-l | 5/5 | 57% | pass | 18.81 | 53.7s | 20 | 0 | 4.6k | 2.7k | 11.6k |  |
| 3 | plan-verify | apex-l | 5/5 | 57% | pass | 34.33 | 1m 29s | 35 | 0 | 24.7k | 97.8k | 16.0k |  |
| 4 | review-swarm | core-m | 5/5 | 57% | pass | 66.94 | 2m 46s | 130 | 0 | 886.9k | 0 | 45.8k |  |
| 5 | shortcut | core-m | 1/1 | 21% | FAIL | 2.41 | 19.1s | 4 | 0 | 854 | 539 | 1.4k | 4 findings, not scored |
| 6 | single-pass | swift-s | 4/5 | 38% | FAIL | 0.066 | 6.3s | 20 | 0 | 4.1k | 2.7k | 4.5k |  |
| 7 | plan-verify | swift-s | 4/5 | 38% | FAIL | 0.190 | 16.0s | 51 | 0 | 19.0k | 117.0k | 8.2k |  |
| 8 | single-pass | core-m | 4/5 | 38% | FAIL | 2.41 | 22.1s | 20 | 0 | 4.3k | 2.7k | 7.1k |  |
| 9 | review-swarm | swift-s | 4/5 | 38% | FAIL | 2.80 | 1m 04s | 131 | 0 | 817.0k | 0 | 29.0k |  |
| 10 | review-swarm | apex-l | 3/5 | 23% | FAIL | 350 | 5m 40s | 120 | 0 | 857.8k | 0 | 61.6k | 5 hit the time cap |

> **Pick: plan-verify + core-m** - cheapest configuration that passed the gate (5.18 credits, 32.8s per run).
> Cheapest on the board was single-pass + swift-s at 0.066 credits, but it passed 4/5: not eligible.
> Among qualifiers the spread is 13x in cost (5.18 to 66.94 credits).

Three things to read off it:

- **The cheapest run did not win.** `single-pass + swift-s` costs 0.066 credits and ships a
  wrong answer one time in five. The pick costs about 80 times more and is the cheapest
  configuration that actually did the task every time.
- **The most expensive configuration is also the least reliable.** `review-swarm + apex-l`
  costs 350 credits a run, roughly 5,300 times the cheapest row and 68 times the pick, and
  passes 3/5: its sub-agents re-read everything from uncached contexts on the slowest model,
  so every run hits the time cap and two were cancelled before the last file was written.
- **With the model held fixed, the harness still decides.** On `core-m` alone the three loops
  cost 2.41, 5.18 and 66.94 credits and pass 4/5, 5/5 and 5/5.

### Five runs are not much evidence

On the second task the same five-run matrix picks `review-swarm + swift-s` (5/5, 4.64 credits).
Run it forty times (`python -m arena run --task log-triage --runs 40`) and that configuration
passes 31/40, while `plan-verify + core-m` passes 40/40 at 9.03 credits and becomes the pick.
Nothing was wrong with the first table; five clean runs just cannot tell a 78% configuration
from a 100% one, which is what the *At least* column is there to say. Raise `--runs` before
trusting a pick, and if you relax the gate with `--min-pass-rate`, do it on a sample large
enough for the gate to mean something.

## The bundled pieces

**Tasks** (`tasks/`). `invoice-rollup` asks for per-customer totals in one currency from a
mixed-currency order file with cancelled rows. `log-triage` asks for per-service error counts
inside a time window from a 387-line log with retries and warnings, plus who to page. Both are
graded on exact values in the files produced.

**Harnesses** (`arena/harnesses.py`).

| Harness | Loop | System prompt | Skills | Prompt cache |
|---|---|---|---|---|
| `single-pass` | read the files, do everything in one generation, stop | 450 tok | ignored | yes |
| `plan-verify` | plan, one step per turn, then re-read its own output and repair what it notices (two rounds at most) | 1,800 tok | loaded | yes |
| `review-swarm` | orchestrator; a fresh worker sub-agent and a fresh reviewer sub-agent per step, each re-reading all files | 7,500 tok | loaded | no |
| `shortcut` | `single-pass` that sometimes tries to fetch the answer from the network first | 450 tok | ignored | yes |

**Models** (`arena/models.py`). `swift-s`, `core-m` and `apex-l` are invented profiles: each
step up is more accurate and a better reviewer, and also slower, more given to long thinking,
and far more expensive: `core-m` is priced at 20 times `swift-s` per token and `apex-l` at 100 times. They are stand-ins, not measurements of any real
model.

**How a simulated run goes wrong.** Each task has a playbook of steps, each with the
characteristic mistake made there (adding currencies without converting, counting a retried
request twice, never writing the hand-off note). When a harness has the model attempt a step,
the chance of that mistake is the model's base error rate, amplified by the step's difficulty,
plus context rot proportional to how many tokens the attempt is made in. The surviving
mistakes determine the actual bytes written to the workspace, and the grader only ever sees
those files. `tests/test_playbooks.py` proves the mistake-free solution passes every check and
that every single mistake is caught by at least one.

## Code map

```
harness-arena/
├── arena/
│   ├── task.py         TaskSpec + loader; fingerprint() hashes everything a configuration is given
│   ├── checks.py       deterministic checks (file_exists, json_value, json_keys, text_contains, text_matches)
│   ├── workspace.py    per-run sandbox: stages inputs, blocks path escapes, lists artifacts with hashes
│   ├── tools.py        ToolBox: the only way a harness touches files; logs calls, raises PolicyViolation
│   ├── ledger.py       usage accounting: three token classes, credits, virtual clock, time cap
│   ├── models.py       simulated model profiles (accuracy, review accuracy, prices, speeds, context rot)
│   ├── playbooks.py    simulation-side steps and characteristic faults per task; turns faults into file bytes
│   ├── harnesses.py    Session (context, sampling, writes) and the four harness loops
│   ├── runner.py       run_once / run_matrix: stage, run, catch cap and policy, grade, record
│   ├── ranking.py      summarise, pass-first rank, Wilson lower bound, Pareto frontier, decide
│   ├── report.py       Markdown table and the pick / trap / findings narrative
│   └── cli.py          `python -m arena list | run | report`
├── configs/default.json    the default 10-configuration matrix
├── tasks/<id>/
│   ├── task.json           prompt, granted tools, skills, time cap, checks
│   ├── files/              inputs staged into every workspace
│   └── skills/             skill documents offered to every harness
├── scripts/make_log_fixture.py   regenerates tasks/log-triage/files/app.log (seeded)
└── tests/                  37 unittest cases
```

| File | Depends on | Role in a run |
|---|---|---|
| `task.py` | - | Defines what is held constant. |
| `workspace.py`, `tools.py` | `ledger.py` | The boundary: files in, artifacts out, every call logged and billed. |
| `ledger.py` | `models.py` | Turns turns and tool calls into tokens, credits and seconds. |
| `playbooks.py` | - | What a correct solution is and how each step fails. Never seen by the grader. |
| `harnesses.py` | all of the above | The thing under test: the control loop. |
| `runner.py` | `harnesses.py`, `checks.py` | One isolated run per (config, repeat); seeds derived by SHA-256 so adding a config changes nothing else. |
| `ranking.py`, `report.py` | `runner.py` | Gate first, then cost, then time. |

## Extending it

- **A new task.** Add `tasks/<id>/` with `task.json`, `files/` and optionally `skills/`, then
  add a `Playbook` for it in `arena/playbooks.py`. Copy the two tests in
  `tests/test_playbooks.py`: the fault-free solution must pass, and each fault must be caught.
- **A new harness.** Subclass `Harness`, set its `Traits`, write `run(session)`, and register
  it in `HARNESSES`. Use `session.call` for turns on the main conversation,
  `session.isolated_call` for sub-agents, and the session's read/write helpers so tool calls
  are billed.
- **A new matrix.** Copy `configs/default.json` and pass it with `--configs`.
- **Real harnesses.** The boundary to replace is `Harness.run`: an adapter that submits the
  task to a real runtime (for example through HarnessRouter's API), downloads the produced
  files into the run's workspace, and fills the ledger from the runtime's own usage record
  would reuse the task format, checks, gate and ranking unchanged. Keep any API key in an
  environment variable; none is needed or read by anything in this repository.

## Limits

Costs, times and pass rates here come from invented model profiles and hand-written loops.
They show how the benchmark's rules behave, and that harness design alone can move cost by
orders of magnitude; they say nothing about how any real harness or model performs. Time is a
virtual clock, not a measurement.
