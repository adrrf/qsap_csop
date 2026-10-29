"""Run every QoS scenario in scenarios/ against every circuit in circuits/,
solving each with MiniZinc/Gecode and recording the outcome.

Usage:
    uv run python benchmark.py --shots 4096 --scenarios scenario1 scenario2 scenario3 \
        --step 1 2 4 8 16 32 64 128 256 512 [--profiles profiles/synthetic_k10.json]

Prints one flushed progress line per (circuit, scenario) run as it completes,
so `python benchmark.py | tee benchmark_runs/live.log` (or just redirecting
stdout to a file and `tail -f` it) shows progress while it's running. Writes
a CSV with one row per run plus a JSON summary at the end, both under
benchmark_runs/<model>_s<scenarios>_S<shots>_K<offerings>/.
"""

import argparse
import csv
import json
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from src.instance import PROFILES, PROFILES_PATH, Task, load_profiles
from src.qos import parse_spec, QosCompileError, QosSyntaxError
from src.qos_eval import evaluate as evaluate_qos_objective
from src.qos_int import compile_spec_text as compile_spec_text_int

# model/model.mzn + a scenario compiled by src/qos_int.py. Runs are labelled
# "v2" (the model version used for every run in the paper).
MODEL_PATH = ROOT / "model" / "model.mzn"
MODEL_LABEL = "v2"
CIRCUITS_DIR = ROOT / "circuits"
SCENARIOS_DIR = ROOT / "scenarios"

FALLBACK_MINIZINC = "/Applications/MiniZincIDE.app/Contents/Resources/minizinc"

FULL_STEPS = [1, 2, 4, 8, 16, 32, 64, 128, 256, 512]  # the standard STEP sweep

STAT_RE = re.compile(r"%%%mzn-stat:\s*(\w+)=(.+)")
SHOTS_LINE_RE = re.compile(r"^\s{2}(\S+):\s+(\d+)$")
USED_RE = re.compile(r"^used:\s*(\d+)$")
DETAIL_RE = re.compile(
    r"^(\S+):\s*fidelity=([\d.eE+-]+)\s*cost=([\d.eE+-]+)\s*"
    r"execution_time=([\d.eE+-]+)\s*waiting_time=([\d.eE+-]+)$"
)


def find_minizinc():
    found = shutil.which("minizinc")
    if found:
        return found
    if Path(FALLBACK_MINIZINC).exists():
        return FALLBACK_MINIZINC
    raise RuntimeError("minizinc executable not found on PATH or at the known bundled location")


def parse_stats(stdout):
    stats = {}
    for line in stdout.splitlines():
        m = STAT_RE.match(line.strip())
        if m:
            key, value = m.groups()
            try:
                stats[key] = float(value)
            except ValueError:
                stats[key] = value
    return stats


def parse_solution(stdout):
    shots = {}
    used = None
    details = {}
    for line in stdout.splitlines():
        m = SHOTS_LINE_RE.match(line)
        if m:
            shots[m.group(1)] = int(m.group(2))
            continue
        m = USED_RE.match(line)
        if m:
            used = int(m.group(1))
            continue
        m = DETAIL_RE.match(line)
        if m:
            name, fidelity, cost, exec_time, waiting_time = m.groups()
            details[name] = {
                "fidelity": float(fidelity),
                "cost": float(cost),
                "execution_time": float(exec_time),
                "waiting_time": float(waiting_time),
            }
    return shots, used, details


def classify(returncode, stdout, stderr):
    if returncode != 0 or "Error:" in stderr or "Error:" in stdout:
        return "ERROR"
    if "=====UNSATISFIABLE=====" in stdout:
        return "INFEASIBLE"
    if "==========" in stdout:
        return "OPTIMAL"
    if "shots    :" in stdout:
        return "FEASIBLE (not proven optimal)"
    if "=====UNKNOWN=====" in stdout:
        return "UNKNOWN (no solution within time limit)"
    return "UNKNOWN"


def run_one(minizinc_bin, solver, timeout_ms, threads, model_path, scenario_mzn_path, dzn_path):
    start = time.perf_counter()
    try:
        result = subprocess.run(
            [
                minizinc_bin,
                "--solver", solver,
                "--statistics",
                "--time-limit", str(timeout_ms),
                "-p", str(threads),
                str(model_path),
                str(scenario_mzn_path),
                str(dzn_path),
            ],
            capture_output=True,
            text=True,
            timeout=(timeout_ms / 1000) + 15,
        )
        wall_time = time.perf_counter() - start
        status = classify(result.returncode, result.stdout, result.stderr)
        stats = parse_stats(result.stdout)
        shots, used, details = parse_solution(result.stdout)
        error_message = result.stderr.strip().splitlines()[-1] if status == "ERROR" and result.stderr.strip() else ""
        return {
            "status": status,
            "wall_time_s": wall_time,
            "solve_time_s": stats.get("solveTime"),
            "flat_time_s": stats.get("flatTime"),
            "nodes": stats.get("nodes"),
            "failures": stats.get("failures"),
            "shots": shots,
            "used": used,
            "details": details,
            "error_message": error_message,
        }
    except subprocess.TimeoutExpired:
        wall_time = time.perf_counter() - start
        return {
            "status": "TIMEOUT (process killed)",
            "wall_time_s": wall_time,
            "solve_time_s": None,
            "flat_time_s": None,
            "nodes": None,
            "failures": None,
            "shots": {},
            "used": None,
            "details": {},
            "error_message": "",
        }


def summarize_run(run):
    details = run["details"]
    total_cost = sum(d["cost"] for d in details.values())
    min_fidelity = min((d["fidelity"] for d in details.values()), default=None)
    max_exec_plus_wait = max(
        (d["execution_time"] + d["waiting_time"] for d in details.values()), default=None
    )
    return total_cost, min_fidelity, max_exec_plus_wait


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--timeout-ms", type=int, default=60000)
    parser.add_argument("--solver", default="Gecode")
    parser.add_argument("--circuits-dir", type=Path, default=CIRCUITS_DIR)
    parser.add_argument("--scenarios-dir", type=Path, default=SCENARIOS_DIR)
    parser.add_argument(
        "--step", type=int, nargs="+", default=FULL_STEPS,
        help="restrict each offering's shots to a multiple of this many shots "
             "(must evenly divide each circuit's shot count) -- shrinks the "
             "solver's search space so it can actually prove optimality; "
             "use 1 for full single-shot precision. Pass multiple values "
             "(e.g. --step 1 16 32 64 128) to sweep block sizes in one run.",
    )
    parser.add_argument(
        "--shots", type=int, default=None,
        help="override every circuit's total shot count (default: each "
             "circuit JSON's own `shots`)",
    )
    parser.add_argument(
        "--threads", type=int, default=1,
        help="solver threads per run (MiniZinc -p). Parallel Gecode search is "
             "nondeterministic, so only compare runs with the same thread count",
    )
    parser.add_argument(
        "--scenarios", nargs="+", default=None,
        help="only run these scenarios (file stems in --scenarios-dir, "
             "e.g. scenario1 scenario2 scenario3); default: all",
    )
    parser.add_argument(
        "--profiles", type=Path, default=PROFILES_PATH,
        help="offering profiles JSON (default: profiles/fake_profiles.json; "
             "e.g. profiles/synthetic_k10.json for the more-offerings study)",
    )
    args = parser.parse_args()
    model_path, compile_scenario = MODEL_PATH, compile_spec_text_int
    load_profiles(args.profiles)
    profiles_name = args.profiles.stem
    num_offerings = len(PROFILES)

    minizinc_bin = find_minizinc()

    circuit_paths = sorted(args.circuits_dir.glob("*.json"))
    scenario_paths = sorted(args.scenarios_dir.glob("*.qos"))
    if args.scenarios:
        scenario_paths = [p for p in scenario_paths if p.stem in args.scenarios]
    if not circuit_paths:
        raise SystemExit(f"no circuits found under {args.circuits_dir}")
    if not scenario_paths:
        raise SystemExit(f"no scenarios found under {args.scenarios_dir}")

    # Named after what the run is, e.g. v2_s123_S4096_K5 (model, scenarios,
    # total shots, number of offerings; a non-default STEP set is appended),
    # with _2, _3... if that name is taken.
    started = time.strftime("%Y-%m-%d %H:%M:%S")
    scen = "".join(p.stem.replace("scenario", "") for p in scenario_paths)
    shots = args.shots or "-".join(
        str(s) for s in sorted({Task.from_file(p).shots for p in circuit_paths}))
    step_part = "" if args.step == FULL_STEPS else "_step" + "-".join(map(str, args.step))
    base_name = f"{MODEL_LABEL}_s{scen}_S{shots}_K{num_offerings}{step_part}"
    run_dir = ROOT / "benchmark_runs" / base_name
    suffix = 2
    while run_dir.exists():
        run_dir = ROOT / "benchmark_runs" / f"{base_name}_{suffix}"
        suffix += 1
    (run_dir / "data").mkdir(parents=True)
    (run_dir / "scenarios").mkdir(parents=True)
    csv_path = run_dir / "results.csv"
    summary_path = run_dir / "summary.json"

    steps = args.step
    print(f"Run directory: {run_dir}")
    print(f"Started: {started}")
    print(f"minizinc: {minizinc_bin}  solver: {args.solver}  timeout: {args.timeout_ms}ms  "
          f"steps: {steps}  shots: {args.shots or 'per-circuit'}  threads: {args.threads}  "
          f"model: {MODEL_LABEL}  profiles: {profiles_name} ({num_offerings} offerings)")
    print(f"{len(circuit_paths)} circuits x {len(scenario_paths)} scenarios x {len(steps)} steps = "
          f"{len(circuit_paths) * len(scenario_paths) * len(steps)} runs\n", flush=True)

    # Compile each scenario once (it doesn't depend on the circuit or step).
    # Also keep the parsed Spec around so each run's actual QoS objective
    # value (the thing the scenario is minimizing) can be recovered from the
    # solver's per-offering output -- a solution-quality metric independent
    # of how long the solve took.
    compiled_scenarios = {}
    scenario_specs = {}
    for scenario_path in scenario_paths:
        name = scenario_path.stem
        text = scenario_path.read_text()
        try:
            compiled = compile_scenario(text)
            scenario_specs[name] = parse_spec(text)
        except (QosSyntaxError, QosCompileError) as exc:
            print(f"SKIPPING scenario {name}: failed to compile ({exc})", flush=True)
            continue
        out_path = run_dir / "scenarios" / f"{name}.mzn"
        out_path.write_text(compiled)
        compiled_scenarios[name] = out_path

    # Generate each circuit's .dzn once per step (it doesn't depend on the scenario).
    dzn_paths = {}
    for step in steps:
        step_dir = run_dir / "data" / f"step{step}"
        step_dir.mkdir(parents=True)
        for circuit_path in circuit_paths:
            task = Task.from_file(circuit_path)
            if args.shots is not None:
                task.shots = args.shots
            dzn_path = step_dir / f"{circuit_path.stem}.dzn"
            dzn_path.write_text(task.to_dzn(step=step))
            dzn_paths[(step, circuit_path.stem)] = (task, dzn_path)

    fieldnames = [
        "circuit", "algorithm", "size", "total_shots", "scenario", "step", "model", "profiles", "num_offerings", "threads", "status",
        "wall_time_s", "solve_time_s", "flat_time_s", "nodes", "failures",
        "num_used", "total_cost", "min_fidelity", "max_exec_plus_wait",
        "qos_objective", "shots", "error_message",
    ]
    rows = []
    total_runs = len(circuit_paths) * len(compiled_scenarios) * len(steps)
    run_index = 0

    with open(csv_path, "w", newline="") as csv_file:
        writer = csv.DictWriter(csv_file, fieldnames=fieldnames)
        writer.writeheader()
        csv_file.flush()

        for step in steps:
            for circuit_path in circuit_paths:
                stem = circuit_path.stem
                task, dzn_path = dzn_paths[(step, stem)]

                for scenario_name, scenario_mzn_path in compiled_scenarios.items():
                    run_index += 1
                    result = run_one(
                        minizinc_bin, args.solver, args.timeout_ms, args.threads,
                        model_path, scenario_mzn_path, dzn_path,
                    )
                    total_cost, min_fidelity, max_exec_plus_wait = summarize_run(result)

                    qos_objective = None
                    spec = scenario_specs.get(scenario_name)
                    if spec is not None and spec.objective is not None and result["details"]:
                        try:
                            qos_objective = evaluate_qos_objective(
                                spec.objective, spec.weights,
                                result["details"], result["shots"], task.shots,
                            )
                        except QosCompileError:
                            qos_objective = None

                    row = {
                        "circuit": stem,
                        "algorithm": task.algorithm,
                        "size": task.size,
                        "total_shots": task.shots,
                        "scenario": scenario_name,
                        "step": step,
                        "model": MODEL_LABEL,
                        "profiles": profiles_name,
                        "num_offerings": num_offerings,
                        "threads": args.threads,
                        "status": result["status"],
                        "wall_time_s": round(result["wall_time_s"], 4),
                        "solve_time_s": result["solve_time_s"],
                        "flat_time_s": result["flat_time_s"],
                        "nodes": result["nodes"],
                        "failures": result["failures"],
                        "num_used": result["used"],
                        "total_cost": round(total_cost, 4) if total_cost else total_cost,
                        "min_fidelity": round(min_fidelity, 6) if min_fidelity else min_fidelity,
                        "max_exec_plus_wait": (
                            round(max_exec_plus_wait, 4) if max_exec_plus_wait else max_exec_plus_wait
                        ),
                        "qos_objective": (
                            round(qos_objective, 6) if qos_objective is not None else None
                        ),
                        "shots": json.dumps(result["shots"]),
                        "error_message": result["error_message"],
                    }
                    writer.writerow(row)
                    csv_file.flush()
                    rows.append(row)

                    extra = ""
                    if row["status"] in ("OPTIMAL", "FEASIBLE (not proven optimal)"):
                        extra = (f"used={row['num_used']} cost={row['total_cost']} "
                                 f"min_fid={row['min_fidelity']} obj={row['qos_objective']}")
                    elif row["status"] == "ERROR":
                        extra = result["error_message"]
                    print(
                        f"[{run_index:>3}/{total_runs}] step={step:<5} {stem:<20} x {scenario_name:<10} "
                        f"-> {row['status']:<28} ({row['wall_time_s']}s) {extra}",
                        flush=True,
                    )

    # -- summary ----------------------------------------------------------
    by_bucket = {}
    for row in rows:
        key = (row["scenario"], row["step"])
        bucket = by_bucket.setdefault(key, {"counts": {}, "wall_times": []})
        bucket["counts"][row["status"]] = bucket["counts"].get(row["status"], 0) + 1
        bucket["wall_times"].append(row["wall_time_s"])

    summary = {"started": started, "finished": time.strftime("%Y-%m-%d %H:%M:%S"),
               "total_runs": len(rows), "model": MODEL_LABEL, "profiles": profiles_name,
               "num_offerings": num_offerings, "threads": args.threads,
               "by_scenario_and_step": {}}
    print("\n===== SUMMARY =====")
    for (scenario_name, step), bucket in sorted(by_bucket.items(), key=lambda kv: (kv[0][0], kv[0][1])):
        avg_time = sum(bucket["wall_times"]) / len(bucket["wall_times"])
        max_time = max(bucket["wall_times"])
        summary["by_scenario_and_step"][f"{scenario_name}/step{step}"] = {
            "counts": bucket["counts"],
            "avg_wall_time_s": round(avg_time, 4),
            "max_wall_time_s": round(max_time, 4),
        }
        print(f"{scenario_name:<10} step={step:<5} {bucket['counts']}  "
              f"avg={avg_time:.3f}s max={max_time:.3f}s")

    infeasible = [r for r in rows if r["status"] == "INFEASIBLE"]
    errors = [r for r in rows if r["status"] == "ERROR"]
    if infeasible:
        print(f"\nInfeasible ({len(infeasible)}):")
        for r in infeasible:
            print(f"  step={r['step']} {r['circuit']} x {r['scenario']}")
    if errors:
        print(f"\nErrors ({len(errors)}):")
        for r in errors:
            print(f"  step={r['step']} {r['circuit']} x {r['scenario']}: {r['error_message']}")

    summary_path.write_text(json.dumps(summary, indent=2))
    print(f"\nCSV:     {csv_path}")
    print(f"Summary: {summary_path}")


if __name__ == "__main__":
    main()
