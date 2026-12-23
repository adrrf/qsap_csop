#!/usr/bin/env bash
# Regenerate every table, figure and number of the paper from the recorded
# runs in benchmark_runs/ and the baseline results in reference/ (no solver
# needed; takes about a minute).
set -eu
cd "$(dirname "$0")"

uv run python analysis/make_baseline_table.py > analysis/table_baselines.tex   # Table II
uv run python analysis/plot_allocations.py                                       # Fig. 1
uv run python analysis/plot_block_size.py                                        # Fig. 2
uv run python analysis/compare_allocations.py > analysis/compare_allocations.out.txt
uv run python analysis/paper_stats.py > analysis/paper_stats.out.txt
uv run python analysis/distinct_problems.py > analysis/distinct_problems.out.txt
echo "outputs written to analysis/"
