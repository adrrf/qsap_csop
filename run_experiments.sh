#!/usr/bin/env bash
# Re-run every solver sweep reported in the paper (writes benchmark_runs/).
# 30 sweeps: S = 1024..10240 for (m=5, scenarios 1-3), (m=5, scenarios 4-5)
# and (m=10, scenarios 1-5); each sweep covers 21 circuits x b = 1..512,
# one thread and a 60 s limit per solve. Expect several days of CPU time;
# set SIZES to run a subset, e.g. SIZES=4096 ./run_experiments.sh
#
# Existing run directories are not overwritten: a new run gets a _2 suffix.
set -eu
cd "$(dirname "$0")"

SIZES=${SIZES:-$(seq 1024 1024 10240)}
STEPS="1 2 4 8 16 32 64 128 256 512"

sweep() {  # profiles, scenarios...
  local profiles=$1; shift
  for s in $SIZES; do
    uv run python benchmark.py --profiles "$profiles" --scenarios "$@" --shots "$s" \
      --timeout-ms 60000 --threads 1 --step $STEPS
  done
}

sweep profiles/fake_profiles.json  scenario1 scenario2 scenario3
sweep profiles/fake_profiles.json  scenario4 scenario5
sweep profiles/synthetic_k10.json  scenario1 scenario2 scenario3 scenario4 scenario5
