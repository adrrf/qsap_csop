"""Generate synthetic offering profiles for the "more offerings" study.

The Quantum Broker's experiments use 5 hand-written static profiles
(cache/simulator_profiles.json there, profiles/fake_profiles.json here);
there is no generator to reuse. This script extends them in the same style:
every new offering has the same 5 parameters, each drawn uniformly (fixed
seed) from the range spanned by the 5 original offerings, and rounded like
the originals.

Every new offering must be a genuine trade-off, as the originals are (they
were chosen "to be credible and to give different solutions for the
scenarios"): a candidate is rejected if it Pareto-dominates, or is dominated
by, any offering already in the set (all 5 parameters are lower-is-better),
or duplicates one.

The sets are nested -- the first 5 offerings of every set are the original
ones (so scenario3's shots['fake_torino'] keeps working) and each larger set
only adds offerings to the previous one -- so a change between K values comes
from having more offerings, not from different ones.

Usage:
    python3 generate_profiles.py            # K = 5 10 15 20, seed 2026
    python3 generate_profiles.py --k 5 10 20 40 --seed 7
writes profiles/synthetic_k<K>.json for each K.
"""

import argparse
import json
import random
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BASE = ROOT / "profiles" / "fake_profiles.json"

# parameter -> decimals to round to (time_per_shot_per_depth gets one more
# than the originals so there are enough distinct values; any value with
# <= 3 decimals keeps execution time exactly affine in ms, see model/model.mzn)
DECIMALS = {
    "base_time": 2,
    "time_per_shot_per_depth": 3,
    "waiting_time": 0,
    "price_per_time": 2,
    "error_per_depth": 3,
}


def dominates(a, b):
    """a is at least as good as b on every parameter and better on one
    (every parameter is lower-is-better)."""
    return all(a[p] <= b[p] for p in DECIMALS) and any(a[p] < b[p] for p in DECIMALS)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--k", type=int, nargs="+", default=[5, 10, 15, 20])
    parser.add_argument("--seed", type=int, default=2026)
    parser.add_argument("--out-dir", type=Path, default=ROOT / "profiles")
    args = parser.parse_args()

    base = json.load(open(BASE))
    ranges = {p: (min(o[p] for o in base.values()), max(o[p] for o in base.values()))
              for p in DECIMALS}
    rng = random.Random(args.seed)

    offerings = dict(base)
    seen = {tuple(o[p] for p in DECIMALS) for o in base.values()}
    while len(offerings) < max(args.k):
        new = {}
        for p, d in DECIMALS.items():
            lo, hi = ranges[p]
            value = round(rng.uniform(lo, hi), d)
            new[p] = int(value) if d == 0 else value
        key = tuple(new[p] for p in DECIMALS)
        if key in seen:
            continue
        if any(dominates(new, o) or dominates(o, new) for o in offerings.values()):
            continue
        seen.add(key)
        offerings[f"synth_{len(offerings) + 1:02d}"] = new

    names = list(offerings)
    for k in sorted(args.k):
        if k < len(base):
            raise SystemExit(f"K={k} is smaller than the {len(base)} original offerings")
        out = args.out_dir / f"synthetic_k{k}.json"
        args.out_dir.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps({n: offerings[n] for n in names[:k]}, indent=2) + "\n")
        print(f"wrote {out} ({k} offerings)")

    print("\nranges (from the original 5):")
    for p, (lo, hi) in ranges.items():
        print(f"  {p:<24} {lo} .. {hi}")


if __name__ == "__main__":
    main()
