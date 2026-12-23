"""Two-column figure: mean share of shots per offering, per scenario, for
qb-L, qb-NL and model v2 at seven block sizes b (S=4096, K=5, 21 circuits).
Right of each bar: mean % of shots that differ from qb-NL's plan (total
variation distance, as in compare_allocations.py).

Usage (from the repo root):
    python3 analysis/plot_allocations.py
writes analysis/fig_allocations.pdf (vector, for LaTeX) and .png (preview).
"""

import statistics as st
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import Patch  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
import compare_allocations as C  # noqa: E402

OUT = Path(__file__).resolve().parent / "fig_allocations"
STEPS = [1, 4, 8, 16, 32, 128, 512]
TITLES = {"scenario1": "Scenario 1 (time/cost blend)",
          "scenario2": "Scenario 2 (maximise spend)",
          "scenario3": "Scenario 3 (minimise makespan)"}

# validated categorical slots 1-5 (dataviz reference palette), fixed order
COLORS = dict(zip(C.BACKENDS, ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4"]))
INK, INK_2, MUTED, SURFACE = "#0b0b0b", "#52514e", "#898781", "#ffffff"
LABEL_MIN = 10.0  # % -- segments at least this wide get a value label


def load():
    import csv
    import json
    ours = {}
    for r in csv.DictReader(open(C.RUN)):
        ours[(int(r["step"]), r["scenario"], r["circuit"])] = json.loads(r["shots"])
    circuits = sorted({k[2] for k in ours})
    rows = {}  # (method, scenario) -> (mean shares %, mean moved % vs qb-NL or None, n plans)
    for s in C.SCENARIOS:
        nl = {c: C.shares(C.qb_alloc(s, c, "nonlinear_10_40")) for c in circuits}
        plans = {"qb-L": {c: C.qb_alloc(s, c, "linear") for c in circuits},
                 "qb-NL": {c: C.qb_alloc(s, c, "nonlinear_10_40") for c in circuits}}
        plans.update({f"b={b}": {c: ours[(b, s, c)] for c in circuits} for b in STEPS})
        for m, by_c in plans.items():
            got = {c: C.shares(a) for c, a in by_c.items() if a}
            mean = {b: 100 * st.mean(p[b] for p in got.values()) for b in C.BACKENDS}
            moved = None
            if m != "qb-NL":
                moved = st.mean(100 * 0.5 * sum(abs(p[b] - nl[c][b]) for b in C.BACKENDS)
                                for c, p in got.items())
            rows[(m, s)] = (mean, moved, len(got))
    return rows


def main():
    rows = load()
    methods = ["qb-L", "qb-NL"] + [f"b={b}" for b in STEPS]
    labels = {"qb-L": "qb-L", "qb-NL": "qb-NL"}
    labels.update({f"b={b}": f"Ours ($b$={b})" for b in STEPS})
    # y positions top->bottom, with a gap between the qb group and ours
    ypos, y = {}, 0.0
    for m in methods:
        ypos[m] = y
        y -= 1.0
        if m == "qb-NL":
            y -= 0.6

    plt.rcParams.update({
        "font.family": "sans-serif",
        "font.sans-serif": ["Helvetica", "Arial", "Liberation Sans", "DejaVu Sans"],
        "font.size": 7, "axes.linewidth": 0.5, "pdf.fonttype": 42, "ps.fonttype": 42,
        "mathtext.fontset": "dejavusans",
    })
    fig, axes = plt.subplots(1, 3, figsize=(7.16, 2.06), sharey=True)
    for ax, s in zip(axes, C.SCENARIOS):
        for m in methods:
            mean, moved, _ = rows[(m, s)]
            left = 0.0
            for b in C.BACKENDS:
                w = mean[b]
                if w <= 0:
                    continue
                ax.barh(ypos[m], w, left=left, height=0.72, color=COLORS[b],
                        edgecolor=SURFACE, linewidth=0.7, zorder=2)
                if w >= LABEL_MIN:
                    ax.text(left + w / 2, ypos[m], f"{w:.0f}", ha="center", va="center",
                            fontsize=5.6, color=INK, zorder=3)
                left += w
            ax.text(103, ypos[m], "--" if moved is None else f"{moved:.1f}",
                    ha="left", va="center", fontsize=6, color=INK_2)
        ax.text(103, ypos["qb-L"] + 0.95, "moved", ha="left", va="center",
                fontsize=6, color=MUTED, style="italic")
        ax.set_xlim(0, 100)
        ax.set_xticks([0, 25, 50, 75, 100])
        ax.tick_params(axis="x", length=2, width=0.5, colors=INK_2, labelsize=6)
        ax.tick_params(axis="y", length=0)
        for side in ("top", "right", "left"):
            ax.spines[side].set_visible(False)
        ax.spines["bottom"].set_color("#c3c2b7")
        ax.set_title(TITLES[s], fontsize=7.5, fontweight="bold", color=INK, loc="left", pad=8)
        ax.set_xlabel("mean share of shots (%)", fontsize=6.5, color=INK_2, labelpad=2)
    axes[0].set_yticks([ypos[m] for m in methods])
    axes[0].set_yticklabels([labels[m] for m in methods], color=INK)
    axes[0].set_ylim(min(ypos.values()) - 0.6, ypos["qb-L"] + 0.6)

    handles = [Patch(facecolor=COLORS[b], edgecolor="none", label=b) for b in C.BACKENDS]
    fig.legend(handles=handles, loc="upper center", ncol=5, frameon=False, fontsize=6.5,
               bbox_to_anchor=(0.5, 1.01), handlelength=1.0, handleheight=0.8,
               columnspacing=1.6, handletextpad=0.4)
    fig.subplots_adjust(left=0.098, right=0.94, top=0.7913, bottom=0.1602, wspace=0.27)
    for ext in ("pdf", "png"):
        fig.savefig(OUT.with_suffix(f".{ext}"), dpi=300)
    print(f"wrote {OUT}.pdf / .png")
    for s in C.SCENARIOS:
        print(s, "qb-L plans:", rows[("qb-L", s)][2])


if __name__ == "__main__":
    main()
