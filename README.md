# Quantum Shot Allocation as a CSOP — Artifact

This artifact accompanies the paper _QoS-Aware Quantum Shot Allocation as a
Constraint Satisfaction Optimisation Problem_. It contains the MiniZinc model,
the QoS scenarios, the instance data, every solver run reported in the paper,
the Quantum Broker allocations used as baselines, and the scripts that produce
every table and figure.

## Contents

| Path                           | What it is                                                                                                                                                                                 |
| ------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `model/model.mzn`              | MiniZinc model of block-based shot allocation (all-integer, fixed-point QoS values)                                                                                                        |
| `scenarios/scenario{1..5}.qos` | QoS scenarios 1–5, written in the QoS specification language                                                                                                                               |
| `src/`                         | QoS language parser (`qos.py`), its compiler to MiniZinc (`qos_int.py`), an exact float evaluator (`qos_eval.py`), and the task/offering QoS formulas and `.dzn` generator (`instance.py`) |
| `circuits/*.json`              | the 21 circuits (dj, qaoa, qft, qnn, realamprandom, twolocalrandom, vqe at 6, 8 and 10 qubits); the solver uses `shots` and `circuit_depth`                                                |
| `profiles/fake_profiles.json`  | the five offerings (m = 5)                                                                                                                                                                 |
| `profiles/synthetic_k10.json`  | the five offerings plus five synthetic ones (m = 10), produced by `generate_profiles.py` (seed 2026)                                                                                       |
| `reference/quantum_broker/`    | published qb-L and qb-NL allocations and times (S = 4096, m = 5, scenarios 1–3); see its README                                                                                            |
| `benchmark_runs/`              | the 30 recorded sweeps (see below)                                                                                                                                                         |
| `benchmark.py`                 | runs the solver over circuits × scenarios × block sizes and records the results                                                                                                            |
| `run_experiments.sh`           | re-runs every sweep of the paper                                                                                                                                                           |
| `analysis/`                    | scripts that produce the paper's tables, figures and numbers, with their outputs                                                                                                           |
| `reproduce_paper.sh`           | regenerates everything in `analysis/` from the recorded runs                                                                                                                               |

### Recorded runs

`benchmark_runs/v2_s<scenarios>_S<S>_K<m>/` holds one sweep: 21 circuits ×
the listed scenarios × block sizes b ∈ {1, 2, 4, …, 512}, one thread, 60 s
time limit per solve. `v2` is the version label of the model in `model/`.

| Runs               | m   | Scenarios | S                    |
| ------------------ | --- | --------- | -------------------- |
| `v2_s123_S*_K5`    | 5   | 1–3       | 1024, 2048, …, 10240 |
| `v2_s45_S*_K5`     | 5   | 4–5       | 1024, 2048, …, 10240 |
| `v2_s12345_S*_K10` | 10  | 1–5       | 1024, 2048, …, 10240 |

Each run directory contains:

- `results.csv`: one row per solve. `step` is the block size b, `status` is
  `OPTIMAL`, `INFEASIBLE`, `FEASIBLE (not proven optimal)` or `UNKNOWN…`,
  `wall_time_s` is the solving time, `qos_objective` the plan's objective
  (minimised; maximised objectives are negated), and `shots` the allocation
  per offering.
- `summary.json`: status counts and times per scenario and block size.
- `scenarios/*.mzn`, `data/step<b>/*.dzn`: the exact compiled scenarios and
  instance data passed to MiniZinc.

## Paper ↔ artifact

| Paper                                                                                  | Produced by                       | Output                                 |
| -------------------------------------------------------------------------------------- | --------------------------------- | -------------------------------------- |
| Table II                                                                               | `analysis/make_baseline_table.py` | `analysis/table_baselines.tex`         |
| Fig. 1                                                                                 | `analysis/plot_allocations.py`    | `analysis/fig_allocations.pdf`         |
| Fig. 2                                                                                 | `analysis/plot_block_size.py`     | `analysis/fig_block_size.pdf`          |
| Shot shares and shots moved (Sec. IV-C)                                                | `analysis/compare_allocations.py` | `analysis/compare_allocations.out.txt` |
| 12 distinct problems, statistical test, single-offering comparison (Sec. IV-B, IV-C) | `analysis/distinct_problems.py` | `analysis/distinct_problems.out.txt` |
| Other numbers in Sec. IV (proven runs, gaps, times, search-space bins, rounding error) | `analysis/paper_stats.py`         | `analysis/paper_stats.out.txt`         |

Notation: m = number of offerings (`K` in run names and scripts),
b = block size (`step`/`STEP`), Q<sub>i</sub> = S/b number of blocks (`N`).

## Requirements

- [MiniZinc](https://www.minizinc.org/) with Gecode, only to re-run the solver.
  The paper used MiniZinc 2.10.1 and Gecode 6.4.0. `benchmark.py` uses
  `minizinc` on the `PATH`, or the binary bundled with the MiniZinc IDE on macOS.
- Python ≥ 3.10 and [uv](https://docs.astral.sh/uv/) (or install the
  dependencies in `pyproject.toml`, matplotlib and numpy, with pip and use
  `python` instead of `uv run python`).

## Reproducing the results

**Tables and figures from the recorded runs** (about a minute, no solver needed):

```sh
./reproduce_paper.sh
```

**A quick solver check** (42 solves, a few seconds): re-solve scenario 3 at
S = 1024 with b ∈ {256, 512}; statuses, objectives and allocations match
`benchmark_runs/v2_s123_S1024_K5/results.csv`.

```sh
uv run python benchmark.py --shots 1024 --scenarios scenario3 --step 256 512
```

**All solver runs**: 21 000 solves of up to 60 s each, so several days
sequentially. Use `SIZES` to re-run some shot counts only:

```sh
./run_experiments.sh                 # everything
SIZES=4096 ./run_experiments.sh      # the S = 4096 sweeps only
```

New runs are written next to the recorded ones, with a `_2` suffix when the
name is taken. To analyse them instead of the recorded ones, replace the
recorded directories. Solving times depend on the machine (the paper's runs
used an Intel Core i7-6700K with 16 GB of RAM), so runs near the 60 s limit
may change status on other hardware.

**The m = 10 offerings** can be regenerated with
`uv run python generate_profiles.py --k 10`, which rewrites
`profiles/synthetic_k10.json` identically.

## Third-party material

The circuits, the five base offering profiles, and the files in
`reference/quantum_broker/` come from the public experiments of the Quantum
Broker (reference [4] of the paper),
https://github.com/di-unipi-socc/TheQuantumBroker-experiments.

## License

This artifact is released under the GNU Affero General Public License v3.0
(AGPL-3.0); see `LICENSE`. It includes material from the public experiments of
the Quantum Broker, which are also licensed under AGPL-3.0: the circuits, the
five base offering profiles, the unmodified files in
`reference/quantum_broker/`, and parts of `src/instance.py`, adapted from their
evaluator.
