"""Numbers over the distinct problems (Sec. IV-B and IV-C). Read-only; prints to
stdout. Standard library only.

A circuit enters the QoS model only through its depth, so the 63 instances
shared with the Quantum Broker (S=4096, K=5, scenarios 1-3, 21 circuits)
correspond to one problem per (scenario, depth) pair.

Part A  distinct problems.
Part B  our plans vs qb-NL per problem, against the median and the best of the
        qb-NL runs on it: wins/ties/losses, median relative difference of the
        objective, exact two-sided Wilcoxon signed-rank test (ties dropped).
Part C  plan at b=8 vs the best plan that uses a single offering.

Usage (from the repo root):
    python3 analysis/distinct_problems.py > analysis/distinct_problems.out.txt
"""

import statistics as st
import sys
from collections import defaultdict
from itertools import product
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import paper_stats as R  # noqa: E402

SHOTS = 4096


def wilcoxon_exact(diffs):
    """Two-sided exact p-value of the Wilcoxon signed-rank test (zeros dropped)."""
    d = [x for x in diffs if x != 0]
    mags = sorted(abs(x) for x in d)
    ranks = [st.mean(i + 1 for i, m in enumerate(mags) if m == abs(x)) for x in d]
    centre = sum(ranks) / 2
    dev = abs(sum(r for r, x in zip(ranks, d) if x > 0) - centre)
    hits = sum(abs(sum(r for r, s in zip(ranks, signs) if s) - centre) >= dev - 1e-9
               for signs in product((0, 1), repeat=len(d)))
    return hits / 2 ** len(d)


def main():
    data = dict(R.load_ours("v2_s123_S4096_K5", "v2"))
    qb, _ = R.load_qb()
    data.update(qb)
    by_depth = defaultdict(list)
    for c in sorted(R.TASKS):
        by_depth[R.TASKS[c].circuit_depth].append(c)
    problems = [(s, d) for s in R.SCEN123 for d in sorted(by_depth)]

    print("== A. Distinct problems ==")
    for d, cs in sorted(by_depth.items()):
        print(f"depth {d}: {len(cs)} circuits ({', '.join(cs)})")
    print(f"{len(R.TASKS) * len(R.SCEN123)} instances -> {len(problems)} distinct problems")

    print("\n== B. Ours vs qb-NL, objective value (negative = ours better) ==")
    for b in (8, 16):
        for name, pick in (("median", st.median), ("best", min)):
            diffs = []
            for s, d in problems:
                ours = {round(data[(f"v2-STEP{b}", c, s)]["obj"], 6) for c in by_depth[d]}
                assert len(ours) == 1, "circuits of equal depth must give the same objective"
                o = data[(f"v2-STEP{b}", by_depth[d][0], s)]["obj"]
                q = pick([data[("qb-nonlinear", c, s)]["obj"] for c in by_depth[d]])
                rel = (o - q) / abs(q)
                diffs.append(0.0 if abs(rel) <= R.EQ_REL else 100 * rel)
            w, l = sum(x < 0 for x in diffs), sum(x > 0 for x in diffs)
            print(f"b={b:<2} vs {name:<6} qb-NL run: W/T/L {w}/{len(diffs) - w - l}/{l}, "
                  f"median {st.median(diffs):+.2f}%, Wilcoxon p={wilcoxon_exact(diffs):.4f}")

    print("\n== C. Ours (b=8) vs best single offering ==")
    for s, d in problems:
        c = by_depth[d][0]
        single = [(z, o) for o in R.PROFILES
                  for z, ok in [R.rescore(c, s, {o: SHOTS}, SHOTS)] if ok]
        if not single:
            print(f"{s} depth {d}: no feasible single offering")
            continue
        z, o = min(single)
        gain = 100 * (z - data[("v2-STEP8", c, s)]["obj"]) / abs(z)
        print(f"{s} depth {d}: {len(single)} feasible, best {o}, improvement {gain:.1f}%")


if __name__ == "__main__":
    main()
