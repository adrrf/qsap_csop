"""How similar are our allocations to qb-nonlinear's (and qb-linear's)?
S=4096, K=5, scenarios 1-3, 21 circuits. Read-only; prints to stdout.

Usage (from the repo root):
    python3 analysis/compare_allocations.py

Per instance, with p and q the per-offering shot shares of two plans:
  moved = 0.5 * sum_o |p_o - q_o|   fraction of the S shots that would have
                                    to be reassigned to turn one plan into
                                    the other (total variation distance)
  same set = both plans use exactly the same offerings
Also prints the mean share each method gives each offering.
"""

import csv
import json
import statistics as st
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RUN = ROOT / "benchmark_runs" / "v2_s123_S4096_K5" / "results.csv"
QB = ROOT / "reference" / "quantum_broker" / "results_qb"
BACKENDS = ["fake_torino", "fake_kyiv", "fake_sherbrooke", "fake_fez", "fake_marrakesh"]
SCENARIOS = ["scenario1", "scenario2", "scenario3"]
STEPS = [1, 8, 32]


def shares(alloc):
    total = sum(alloc.values())
    return {b: alloc.get(b, 0) / total for b in BACKENDS}


def qb_alloc(scenario, circuit, variant):
    rr = json.loads((QB / f"{scenario}_{circuit}_{variant}.json").read_text())["reasoner_results"]
    if rr["status"] != "solution_found":
        return None
    return {b: sum(e["shots"] for e in items)
            for be in rr["dispatch"].values() for b, items in be.items()}


def main():
    ours = {}
    for r in csv.DictReader(open(RUN)):
        ours[(int(r["step"]), r["scenario"], r["circuit"])] = json.loads(r["shots"])
    circuits = sorted({k[2] for k in ours})

    for variant, name in (("nonlinear_10_40", "qb-NL"), ("linear", "qb-L")):
        print(f"=== ours vs {name}")
        for step in STEPS:
            for s in SCENARIOS:
                moved, same, n = [], 0, 0
                for c in circuits:
                    q = qb_alloc(s, c, variant)
                    if q is None:
                        continue
                    a = ours[(step, s, c)]
                    pa, pq = shares(a), shares(q)
                    moved.append(100 * 0.5 * sum(abs(pa[b] - pq[b]) for b in BACKENDS))
                    same += {b for b in a if a[b] > 0} == {b for b in q if q[b] > 0}
                    n += 1
                print(f"  b={step:<3} {s}: n={n:>2}  shots moved % mean={st.mean(moved):5.1f} "
                      f"median={st.median(moved):5.1f} min={min(moved):5.1f} max={max(moved):5.1f}  "
                      f"same offerings used={same}/{n}")
        print()

    print("=== mean share of shots per offering (%)")
    print(f"  {'scenario':<10} {'method':<8} " + " ".join(f"{b.removeprefix('fake_'):>11}" for b in BACKENDS))
    for s in SCENARIOS:
        rows = {f"b={b}": [shares(ours[(b, s, c)]) for c in circuits] for b in (1, 8)}
        rows["qb-NL"] = [shares(qb_alloc(s, c, "nonlinear_10_40")) for c in circuits]
        for m, ps in rows.items():
            print(f"  {s:<10} {m:<8} " + " ".join(f"{100 * st.mean(p[b] for p in ps):>11.1f}" for b in BACKENDS))


if __name__ == "__main__":
    main()
