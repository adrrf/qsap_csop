"""Numbers quoted in the paper's text. Read-only: reads results.csv files under
benchmark_runs/ and the vendored qb results, prints tables to stdout, writes
nothing.

Usage (from the repo root):
    python3 analysis/paper_stats.py > analysis/paper_stats.out.txt

Part A  head-to-head at S=4096, K=5, scenarios 1-3, 21 circuits (the only
        configuration the vendored qb-linear / qb-nonlinear results cover).
        Every allocation -- ours and qb's -- is re-scored with ONE evaluator:
        the true float formulas of src/instance.Task (no fixed-point rounding)
        fed into src/qos_eval.evaluate, for the objective AND every scenario
        constraint. So "feasible" and "objective" mean the same thing for all
        sources.
Part B  scaling: all full STEP sweeps of model v2 (K=5: scenarios 1-5,
        K=10: scenarios 1-5, S = 1024..10240). Gaps here use each run's
        recorded qos_objective (what the solver optimised) against the best
        objective found for the same (K, S, circuit, scenario) across STEPs.
Part D  diagnostics (qb-L constraint violations, wins vs qb-NL, infeasibility proofs).
Part E  fixed-point rounding error of every recorded objective.
"""

import csv
import json
import math
import re
import statistics as st
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.instance import PROFILES, Task  # noqa: E402  (loads profiles/fake_profiles.json)
from src.qos import parse_spec  # noqa: E402
from src.qos_eval import evaluate  # noqa: E402

RUNS = ROOT / "benchmark_runs"
QB_DIR = ROOT / "reference" / "quantum_broker" / "results_qb"
STEPS = [1, 2, 4, 8, 16, 32, 64, 128, 256, 512]
SCEN123 = ["scenario1", "scenario2", "scenario3"]
TOL = 1e-6          # absolute tolerance for constraint checks
EQ_REL = 1e-6       # relative tolerance for "equal objective"
PROVEN = ("OPTIMAL", "INFEASIBLE")
HAS_SOL = ("OPTIMAL", "FEASIBLE (not proven optimal)")


def specs():
    out = {}
    for p in sorted((ROOT / "scenarios").glob("*.qos")):
        out[p.stem] = parse_spec(p.read_text())
    return out


SPECS = specs()
TASKS = {p.stem: Task.from_file(p) for p in sorted((ROOT / "circuits").glob("*.json"))}


def details_of(task, alloc):
    return {
        o: {
            "fidelity": task.fidelity(o, n),
            "cost": task.cost(o, n),
            "execution_time": task.execution_time(o, n),
            "waiting_time": float(PROFILES[o]["waiting_time"]),
            # src/qos_eval.py reads aggregate bodies from this dict but never
            # sets "used" (KeyError on scenario5's sum(used)); every offering
            # listed here received shots, so used = 1
            "used": 1.0,
        }
        for o, n in alloc.items() if n > 0
    }


def compare(a, op, b):
    return {"<": a < b + TOL, "<=": a <= b + TOL, ">": a > b - TOL, ">=": a >= b - TOL,
            "==": abs(a - b) <= TOL, "=": abs(a - b) <= TOL, "!=": abs(a - b) > TOL}[op]


def rescore(circuit, scenario, alloc, total_shots=4096):
    """True-float (objective, feasible) of an allocation."""
    task, spec = TASKS[circuit], SPECS[scenario]
    alloc = {o: n for o, n in alloc.items() if n > 0}
    det = details_of(task, alloc)
    ev = lambda node: evaluate(node, spec.weights, det, alloc, total_shots)  # noqa: E731
    feasible = sum(alloc.values()) == total_shots and all(
        compare(ev(c.left), c.comparator, ev(c.right)) for c in spec.constraints)
    return ev(spec.objective), feasible


def stats(xs):
    xs = [x for x in xs if x is not None]
    if not xs:
        return "n/a"
    return f"mean={st.mean(xs):.3f} median={st.median(xs):.3f} max={max(xs):.3f}"


def f(x, nd=3):
    return "n/a" if x is None else f"{x:.{nd}f}"


# ---------------------------------------------------------------------------
# Part A
# ---------------------------------------------------------------------------

def load_ours(run, model):
    out = {}
    for r in csv.DictReader(open(RUNS / run / "results.csv")):
        step = int(r.get("step") or 32)
        alloc = json.loads(r["shots"]) if r["shots"] else {}
        obj = feas = None
        if r["status"] in HAS_SOL and alloc:
            obj, feas = rescore(r["circuit"], r["scenario"], alloc)
        out[(f"{model}-STEP{step}", r["circuit"], r["scenario"])] = {
            "status": r["status"], "time": float(r["wall_time_s"]), "obj": obj, "feas": feas,
            "recorded_obj": float(r["qos_objective"]) if r.get("qos_objective") not in (None, "", "None") else None,
        }
    return out


def load_qb():
    out, check = {}, []
    rx = re.compile(r"^(scenario\d)_(.+)_(linear|nonlinear_10_40)\.json$")
    for p in sorted(QB_DIR.glob("*.json")):
        m = rx.match(p.name)
        scenario, circuit, variant = m.groups()
        cfg = json.loads(p.read_text())
        rr = cfg["reasoner_results"]
        src = "qb-linear" if variant == "linear" else "qb-nonlinear"
        alloc = {}
        for backends in rr.get("dispatch", {}).values():
            for b, items in backends.items():
                alloc[b] = alloc.get(b, 0) + sum(e["shots"] for e in items)
        obj = feas = None
        if rr["status"] == "solution_found":
            obj, feas = rescore(circuit, scenario, alloc, cfg["configuration"]["shots"])
            if rr.get("evaluation") is not None:
                check.append((src, abs(obj - rr["evaluation"]), abs(obj - rr["evaluation"]) / abs(rr["evaluation"])))
        out[(src, circuit, scenario)] = {"status": rr["status"], "time": rr.get("solver_exec_time"),
                                         "obj": obj, "feas": feas, "score": rr.get("score"),
                                         "evaluation": rr.get("evaluation")}
    return out, check


def part_a():
    print("=" * 78)
    print("PART A  head-to-head, S=4096, K=5 (fake_profiles), scenarios 1-3, 21 circuits = 63 instances")
    print("=" * 78)
    data = {}
    data.update(load_ours("v2_s123_S4096_K5", "v2"))
    qb, check = load_qb()
    data.update(qb)

    print("\nA0. Same-model check: |our float re-evaluation - qb's own 'evaluation'| per qb solution")
    for src in ("qb-linear", "qb-nonlinear"):
        c = [x for x in check if x[0] == src]
        print(f"  {src:<13} n={len(c):>2}  max abs diff={max(x[1] for x in c):.3e}  max rel diff={max(x[2] for x in c):.3e}")
    lin_score_diff = [abs(v["score"] - v["evaluation"]) for k, v in qb.items()
                      if k[0] == "qb-linear" and v["score"] is not None and v["evaluation"] is not None]
    print(f"  qb-linear own 'score' vs 'evaluation': n={len(lin_score_diff)}, "
          f"n differing (>1e-6)={sum(d > 1e-6 for d in lin_score_diff)}, max diff={max(lin_score_diff):.3f}")
    rec = [abs(v["obj"] - v["recorded_obj"]) / max(abs(v["obj"]), 1e-12) for k, v in data.items()
           if k[0].startswith("v2") and v["obj"] is not None and v["recorded_obj"] is not None]
    print(f"  v2 recorded (fixed-point) qos_objective vs float re-evaluation: n={len(rec)}, max rel diff={max(rec):.3e}")
    v_inf = [k for k, v in data.items() if v["feas"] is False and not k[0].startswith("qb")]
    print(f"  our solutions that are infeasible under the float re-evaluation: {len(v_inf)} {v_inf[:5]}")

    instances = [(c, s) for s in SCEN123 for c in sorted(TASKS)]
    sources = [f"v2-STEP{s}" for s in STEPS] + ["qb-linear", "qb-nonlinear"]
    # best truly-feasible objective per instance over every source
    best = {}
    for (src, c, s), v in data.items():
        if v["feas"]:
            best[(c, s)] = min(best.get((c, s), v["obj"]), v["obj"])

    def gap(v, inst):
        b = best[inst]
        return 0.0 if b == 0 else 100 * (v["obj"] - b) / abs(b)

    print(f"\n  instances with >=1 truly-feasible solution from any source: {len(best)}/63")
    print("\nA1. Per source over the 63 instances (time = wall_time_s for ours, solver_exec_time for qb)")
    print(f"  {'source':<16}{'sol':>4}{'feas':>5}{'infeas':>7}{'proven':>7}{'%proven':>8}{'timeout':>8}"
          f"  {'gap% mean/median/max (feasible only)':<38} time s mean/median/max")
    per_src = {}
    for src in sources:
        vs = [data.get((src, c, s)) for c, s in instances]
        vs = [v for v in vs if v]
        sol = sum(v["obj"] is not None for v in vs)
        feas = sum(bool(v["feas"]) for v in vs)
        infeas_sol = sum(v["feas"] is False for v in vs)
        proven = sum(v["status"] in PROVEN for v in vs) if not src.startswith("qb") else None
        timeouts = sum(v["status"].startswith(("FEASIBLE", "UNKNOWN", "TIMEOUT")) for v in vs) if not src.startswith("qb") else None
        gaps = [gap(v, (c, s)) for (c, s) in instances for v in [data.get((src, c, s))] if v and v["feas"]]
        times = [v["time"] for v in vs if v["time"] is not None]
        per_src[src] = gaps
        print(f"  {src:<16}{sol:>4}{feas:>5}{infeas_sol:>7}{('-' if proven is None else proven):>7}"
              f"{('-' if proven is None else f'{100*proven/len(vs):.1f}'):>8}{('-' if timeouts is None else timeouts):>8}"
              f"  {(f'{st.mean(gaps):.3f}/{st.median(gaps):.3f}/{max(gaps):.3f}' if gaps else 'n/a'):<38}"
              f" {st.mean(times):.3f}/{st.median(times):.3f}/{max(times):.3f}")

    print("\nA2. Per scenario, selected sources: feasible count, %proven, mean gap%, mean/median/max time")
    for s in SCEN123:
        print(f"  {s}")
        for src in ["v2-STEP1", "v2-STEP8", "v2-STEP32", "qb-linear", "qb-nonlinear"]:
            vs = [data[(src, c, s)] for c in sorted(TASKS)]
            feas = [v for v in vs if v["feas"]]
            gaps = [gap(v, (c, s)) for c, v in zip(sorted(TASKS), vs) if v["feas"]]
            pr = "-" if src.startswith("qb") else f"{100*sum(v['status'] in PROVEN for v in vs)/21:.1f}"
            times = [v["time"] for v in vs]
            print(f"    {src:<16} feas={len(feas):>2}/21 %proven={pr:>5}  mean gap={f(st.mean(gaps)) if gaps else 'n/a':>7}%"
                  f"  time {st.mean(times):.3f}/{st.median(times):.3f}/{max(times):.3f}")

    print("\nA3. Pairwise: ours vs each qb baseline, per instance (minimisation; diff% = (ours-qb)/|qb|*100,")
    print("    negative = ours better). 'equal' = |diff| <= 1e-6 relative. Counts only truly-feasible solutions.")
    for ours in ["v2-STEP1", "v2-STEP2", "v2-STEP4", "v2-STEP8", "v2-STEP16", "v2-STEP32", "v2-STEP64", "v2-STEP128"]:
        for base in ("qb-nonlinear", "qb-linear"):
            better = equal = worse = only_ours = only_base = neither = 0
            diffs = []
            for c, s in instances:
                a, b = data[(ours, c, s)], data[(base, c, s)]
                fa, fb = bool(a["feas"]), bool(b["feas"])
                if fa and fb:
                    d = 100 * (a["obj"] - b["obj"]) / abs(b["obj"])
                    diffs.append(d)
                    if abs(d) <= 100 * EQ_REL:
                        equal += 1
                    elif d < 0:
                        better += 1
                    else:
                        worse += 1
                elif fa:
                    only_ours += 1
                elif fb:
                    only_base += 1
                else:
                    neither += 1
            print(f"  {ours:<16} vs {base:<13} both={len(diffs):>2} better={better:>2} equal={equal:>2} worse={worse:>2} "
                  f"only_ours={only_ours:>2} only_qb={only_base:>2} neither={neither:>2}  "
                  f"diff% {stats(diffs)} min={f(min(diffs)) if diffs else 'n/a'}")

    print("\nA4. Instances with no truly-feasible solution from qb-linear (status / feasibility of returned dispatch):")
    for s in SCEN123:
        nf = [c for c in sorted(TASKS) if data[("qb-linear", c, s)]["status"] != "solution_found"]
        bad = [c for c in sorted(TASKS) if data[("qb-linear", c, s)]["feas"] is False]
        print(f"  {s}: no_solution_found={len(nf)}  solution_found-but-violates-constraints={len(bad)} {bad}")
    print("  v2-STEP1 statuses per scenario:")
    for s in SCEN123:
        cnt = defaultdict(int)
        for c in sorted(TASKS):
            cnt[data[("v2-STEP1", c, s)]["status"]] += 1
        print(f"    {s}: {dict(cnt)}")


# ---------------------------------------------------------------------------
# Part B
# ---------------------------------------------------------------------------

def v2_rows():
    rows = []
    pat = re.compile(r"^v2_s(\d+)_S(\d+)_K(\d+)$")
    for d in sorted(RUNS.iterdir()):
        m = pat.match(d.name)
        if not m:
            continue
        K = int(m.group(3))
        for r in csv.DictReader(open(d / "results.csv")):
            S, step = int(r["total_shots"]), int(r["step"])
            obj = r["qos_objective"]
            rows.append({"run": d.name, "K": K, "S": S, "step": step, "N": S // step,
                         "C": math.comb(S // step + K - 1, K - 1), "circuit": r["circuit"],
                         "scenario": r["scenario"], "status": r["status"],
                         "time": float(r["wall_time_s"]),
                         "obj": float(obj) if obj not in ("", "None") else None})
    best = {}
    for r in rows:
        if r["obj"] is not None:
            k = (r["K"], r["S"], r["circuit"], r["scenario"])
            best[k] = min(best.get(k, r["obj"]), r["obj"])
    for r in rows:
        k = (r["K"], r["S"], r["circuit"], r["scenario"])
        r["has_best"] = k in best
        r["gap"] = None
        if r["obj"] is not None:
            b = best[k]
            r["gap"] = 0.0 if b == 0 else 100 * (r["obj"] - b) / abs(b)
    return rows


def summary_line(g):
    n = len(g)
    proven = sum(r["status"] in PROVEN for r in g)
    nosol = sum(r["obj"] is None and r["status"] not in ("INFEASIBLE",) for r in g)
    gaps = [r["gap"] for r in g if r["gap"] is not None]
    t = [r["time"] for r in g]
    return (f"n={n:>5} %proven={100*proven/n:6.1f} %no-sol(unproven)={100*nosol/n:5.1f} "
            f"gap% mean={f(st.mean(gaps)) if gaps else 'n/a':>7} max={f(max(gaps)) if gaps else 'n/a':>8} "
            f"time s mean={st.mean(t):6.2f} median={st.median(t):6.2f} max={max(t):6.2f}")


def part_b():
    rows = v2_rows()
    print("\n" + "=" * 78)
    print("PART B  scaling, model v2, Gecode, 1 thread, 60 s limit")
    print("=" * 78)
    runs = sorted({(r["K"], r["run"]) for r in rows})
    print(f"  runs used ({len(runs)}): " + ", ".join(r for _, r in runs))
    for K in (5, 10):
        g = [r for r in rows if r["K"] == K]
        print(f"  K={K}: {len(g)} solver runs, {len({(r['S'], r['circuit'], r['scenario']) for r in g})} (S,circuit,scenario) instances, "
              f"statuses {dict(sorted(defaultdict(int, {s: sum(r['status'] == s for r in g) for s in {r['status'] for r in g}}).items()))}")

    print("\nB1. Block size (STEP) trade-off, pooled over S=1024..10240 and scenarios 1-5")
    for K in (5, 10):
        print(f"  K={K}")
        for step in STEPS:
            g = [r for r in rows if r["K"] == K and r["step"] == step]
            print(f"    STEP={step:<4} {summary_line(g)}")

    print("\nB2. Growth with S at fixed STEP (pooled over scenarios 1-5, 21 circuits)")
    for K in (5, 10):
        for step in (1, 8, 32, 128):
            print(f"  K={K} STEP={step}")
            for S in sorted({r["S"] for r in rows}):
                g = [r for r in rows if r["K"] == K and r["step"] == step and r["S"] == S]
                print(f"    S={S:<6} N={S//step:<6} |C|={math.comb(S//step+K-1, K-1):.3e}  {summary_line(g)}")

    print("\nB3. By search-space size |C| = C(S/STEP + K - 1, K - 1), binned by floor(log10|C|)")
    for K in (5, 10):
        print(f"  K={K}")
        bins = defaultdict(list)
        for r in rows:
            if r["K"] == K:
                bins[int(math.floor(math.log10(r["C"])))].append(r)
        for b in sorted(bins):
            print(f"    1e{b:<3} {summary_line(bins[b])}")

    print("\nB4. %proven per scenario and STEP (pooled over S)")
    for K in (5, 10):
        print(f"  K={K}  " + " ".join(f"{s:>6}" for s in STEPS))
        for sc in sorted({r["scenario"] for r in rows}):
            cells = []
            for step in STEPS:
                g = [r for r in rows if r["K"] == K and r["step"] == step and r["scenario"] == sc]
                cells.append(f"{100*sum(r['status'] in PROVEN for r in g)/len(g):6.1f}")
            print(f"    {sc:<10}" + " ".join(cells))

    print("\nB5. Largest N (= S/STEP) at which 100% of runs were proven, per K and S (pooled over scenarios)")
    for K in (5, 10):
        cells = []
        for S in sorted({r["S"] for r in rows}):
            ok = [step for step in STEPS
                  if all(r["status"] in PROVEN for r in rows if r["K"] == K and r["S"] == S and r["step"] == step)]
            cells.append(f"S={S}:N={S//min(ok)}" if ok else f"S={S}:none")
        print(f"  K={K}: " + "  ".join(cells))


# ---------------------------------------------------------------------------
# Part D  diagnostics
# ---------------------------------------------------------------------------

def part_d():
    print("\n" + "=" * 78)
    print("PART D  diagnostics")
    print("=" * 78)
    qb, _ = load_qb()
    print("D1. qb-linear dispatches that violate a scenario constraint (float re-evaluation): which constraint")
    viol = defaultdict(int)
    for (src, c, s), v in qb.items():
        if src != "qb-linear" or v["feas"] is not False:
            continue
        cfg = json.loads((QB_DIR / f"{s}_{c}_linear.json").read_text())
        alloc = {}
        for backends in cfg["reasoner_results"]["dispatch"].values():
            for b, items in backends.items():
                alloc[b] = alloc.get(b, 0) + sum(e["shots"] for e in items)
        task, spec = TASKS[c], SPECS[s]
        det = details_of(task, alloc)
        for con in spec.constraints:
            lv = evaluate(con.left, spec.weights, det, alloc, 4096)
            rv = evaluate(con.right, spec.weights, det, alloc, 4096)
            if not compare(lv, con.comparator, rv):
                viol[(s, repr(con)[:90])] += 1
    for k, n in viol.items():
        print(f"  {k[0]}: {n} dispatches violate {k[1]}")

    print("\nD2. v2 (S=4096) vs qb-nonlinear per scenario: better/equal/worse, diff% median")
    ours = load_ours("v2_s123_S4096_K5", "v2")
    for step in (1, 8, 32):
        for s in SCEN123:
            b = e = w = 0
            d = []
            for c in sorted(TASKS):
                a, q = ours[(f"v2-STEP{step}", c, s)], qb[("qb-nonlinear", c, s)]
                x = 100 * (a["obj"] - q["obj"]) / abs(q["obj"])
                d.append(x)
                if abs(x) <= 100 * EQ_REL:
                    e += 1
                elif x < 0:
                    b += 1
                else:
                    w += 1
            print(f"  STEP={step:<3} {s}: better={b:>2} equal={e:>2} worse={w:>2} diff% median={st.median(d):.3f} "
                  f"min={min(d):.3f} max={max(d):.3f}")

    print("\nD3. INFEASIBLE proofs in Part B, by K and scenario (all S, all STEP)")
    rows = v2_rows()
    cnt = defaultdict(int)
    for r in rows:
        if r["status"] == "INFEASIBLE":
            cnt[(r["K"], r["scenario"])] += 1
    for k in sorted(cnt):
        print(f"  K={k[0]} {k[1]}: {cnt[k]}")
    inst_inf = defaultdict(set)
    for r in rows:
        if not r["has_best"]:
            inst_inf[r["K"]].add((r["S"], r["circuit"], r["scenario"]))
    for K in (5, 10):
        print(f"  K={K}: (S,circuit,scenario) instances with no solution at ANY STEP: {len(inst_inf[K])}")


# ---------------------------------------------------------------------------
# Part E  fixed-point rounding error over every v2 solution
# ---------------------------------------------------------------------------

def part_e():
    from src.instance import load_profiles
    print("\n" + "=" * 78)
    print("PART E  recorded (fixed-point) qos_objective vs float re-evaluation, every v2 run with a solution")
    print("=" * 78)
    pat = re.compile(r"^v2_s(\d+)_S(\d+)_K(\d+)$")
    agg = defaultdict(lambda: {"n": 0, "rel": 0.0, "abs": 0.0, "infeas": 0, "flip": 0})
    for d in sorted(RUNS.iterdir()):
        m = pat.match(d.name)
        if not m:
            continue
        K = int(m.group(3))
        load_profiles(ROOT / "profiles" / ("fake_profiles.json" if K == 5 else f"synthetic_k{K}.json"))
        for r in csv.DictReader(open(d / "results.csv")):
            if r["status"] not in HAS_SOL or r["qos_objective"] in ("", "None"):
                continue
            alloc = json.loads(r["shots"])
            obj, feas = rescore(r["circuit"], r["scenario"], alloc, int(r["total_shots"]))
            rec = float(r["qos_objective"])
            a = agg[(K, r["scenario"])]
            a["n"] += 1
            a["abs"] = max(a["abs"], abs(rec - obj))
            a["rel"] = max(a["rel"], abs(rec - obj) / abs(obj) if obj else 0.0)
            a["infeas"] += not feas
    load_profiles(ROOT / "profiles" / "fake_profiles.json")
    for k in sorted(agg):
        a = agg[k]
        print(f"  K={k[0]:<2} {k[1]}: n={a['n']:>5}  max rel diff={a['rel']:.3e}  max abs diff={a['abs']:.3e}  "
              f"infeasible under float formulas={a['infeas']}")
    allv = list(agg.values())
    print(f"  ALL: n={sum(a['n'] for a in allv)}  max rel diff={max(a['rel'] for a in allv):.3e}  "
          f"max abs diff={max(a['abs'] for a in allv):.3e}  infeasible={sum(a['infeas'] for a in allv)}")


if __name__ == "__main__":
    part_a()
    part_b()
    part_d()
    part_e()
