"""Two-column figure (Fig. 2): which number of
blocks $Q_i = S/b$ works for each total shot count S. Rows: m = 5 and m = 10
offerings; columns: scenarios. One square per (b, S), placed at x = N
(log2 axis). Fill = mean gap to the best objective found across block sizes
at that S (binned); hollow = not all 21 runs proven within 60 s. Dotted
lines: reference N per m. Model v2, Gecode. Numbers are those of
paper_stats.py part B.

Usage (from the repo root):
    python3 analysis/plot_block_size.py   # -> fig_block_size.pdf/.png
"""

import statistics as st
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.lines import Line2D  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
import paper_stats as R  # noqa: E402

HERE = Path(__file__).resolve().parent
SHOTS = list(range(1024, 10241, 1024))
SCENARIOS = ["scenario1", "scenario2", "scenario3", "scenario4", "scenario5"]
TITLES = {"scenario1": "Scenario 1", "scenario2": "Scenario 2", "scenario3": "Scenario 3",
          "scenario4": "Scenario 4", "scenario5": "Scenario 5"}
# ordinal blue ramp, validated (dataviz validate_palette.js --ordinal): light = small gap
BINS = [(0.01, "#86b6ef", "$\\leq$ 0.01%"), (0.1, "#5598e7", "$\\leq$ 0.1%"),
        (1.0, "#2a78d6", "$\\leq$ 1%"), (10.0, "#1c5cab", "$\\leq$ 10%"),
        (float("inf"), "#0d366b", "> 10%")]
INK, INK_2, GRID, WHITE = "#0b0b0b", "#52514e", "#ebeae5", "#ffffff"
# dotted reference lines (number of blocks Q_i)
REF_N = {5: (256, 512), 10: (32, 64)}


def color(gap):
    return next(c for limit, c, _ in BINS if gap <= limit + 1e-12)


def cells(rows, K):
    out = {}
    for s in SCENARIOS:
        for S in SHOTS:
            for b in R.STEPS:
                g = [r for r in rows if r["K"] == K and r["scenario"] == s and r["S"] == S and r["step"] == b]
                gaps = [r["gap"] for r in g if r["gap"] is not None]
                if g and gaps:
                    out[(s, S, b)] = (st.mean(gaps), all(r["status"] in R.PROVEN for r in g))
    return out


def main():
    rows = R.v2_rows()
    data = {K: cells(rows, K) for K in (5, 10)}

    plt.rcParams.update({
        "font.family": "sans-serif", "font.sans-serif": ["Helvetica", "Arial", "Liberation Sans", "DejaVu Sans"],
        "font.size": 7, "pdf.fonttype": 42, "ps.fonttype": 42, "mathtext.fontset": "dejavusans",
    })
    fig, grid = plt.subplots(2, 5, figsize=(7.16, 3.08), sharex=True, sharey=True)
    ys = {S: i for i, S in enumerate(SHOTS)}
    for row, K in enumerate((5, 10)):
        for col, (ax, s) in enumerate(zip(grid[row], SCENARIOS)):
            for (sc, S, b), (gap, proven) in data[K].items():
                if sc != s:
                    continue
                c = color(gap)
                ax.scatter(S // b, ys[S], marker="s", s=15, zorder=3,
                           facecolor=c if proven else WHITE, edgecolor=c,
                           linewidths=0.4 if proven else 1.1)
            ax.set_xscale("log", base=2)
            ax.set_xticks([2, 8, 32, 128, 512, 2048, 8192])
            ax.set_xticklabels(["2", "8", "32", "128", "512", "2048", "8192"], rotation=90, fontsize=5.5)
            ax.minorticks_off()
            ax.set_yticks(range(len(SHOTS)))
            ax.set_yticklabels([str(S) for S in SHOTS], fontsize=5.5)
            ax.set_xlim(1.4, 14500)
            ax.set_ylim(-0.7, len(SHOTS) - 0.3)
            ax.tick_params(length=0, colors=INK_2, pad=1.5)
            for side in ax.spines.values():
                side.set_visible(False)
            ax.set_axisbelow(True)
            ax.grid(True, color=GRID, linewidth=0.4)
            lo, hi = REF_N[K]
            for n_ref, ha, nudge in ((lo, "right", 0.9), (hi, "left", 1.1)):
                ax.axvline(n_ref, color=INK_2, linewidth=0.6, linestyle=(0, (1, 1.5)), zorder=1)
                ax.text(n_ref * nudge, len(SHOTS) - 0.25, f"$Q_i$ = {n_ref}", fontsize=5.2, color=INK_2,
                        ha=ha, va="bottom")
            if row == 0:
                ax.set_title(TITLES[s], fontsize=7, fontweight="bold", color=INK, loc="left", pad=9)
            else:
                ax.set_xlabel("number of blocks $Q_i = S/b$", fontsize=6.5, color=INK_2, labelpad=2)
            if col == 0:
                ax.set_ylabel("total shots $S$", fontsize=6.5, color=INK_2)
        fig.text(0.006, 0.6603 - 0.3726 * row, f"$m$ = {K} offerings", rotation=90, ha="left",
                 va="center", fontsize=7, fontweight="bold", color=INK)

    handles = [Line2D([], [], marker="s", linestyle="", markersize=4.5, markerfacecolor=c,
                      markeredgecolor=c, label=label) for _, c, label in BINS]
    handles.append(Line2D([], [], marker="s", linestyle="", markersize=4.5, markerfacecolor=WHITE,
                          markeredgecolor=INK_2, markeredgewidth=1.1, label="not all runs proven"))
    fig.legend(handles=handles, loc="upper center", ncol=6, frameon=False, fontsize=6.5,
               bbox_to_anchor=(0.54, 1.0), title="mean gap", title_fontsize=6.5,
               columnspacing=1.3, handletextpad=0.3)
    fig.subplots_adjust(left=0.085, right=0.995, top=0.8182, bottom=0.1299, wspace=0.08, hspace=0.18)
    out = HERE / "fig_block_size"
    for ext in ("pdf", "png"):
        fig.savefig(out.with_suffix(f".{ext}"), dpi=300)
    print(f"wrote {out}.pdf / .png")


if __name__ == "__main__":
    main()
