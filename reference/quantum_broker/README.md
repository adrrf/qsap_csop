# Baseline results (Quantum Broker)

Copied unmodified from the public experiment repository of the Quantum Broker
(reference [4] of the paper), for comparison only:
https://github.com/di-unipi-socc/TheQuantumBroker-experiments

- `results_qb/scenario{1,2,3}_{circuit}_{linear|nonlinear_10_40}.json`: the
  allocations and solving times of the two Quantum Broker solvers, qb-L
  (`linear`, MILP over a linearised surrogate) and qb-NL (`nonlinear_10_40`,
  dual annealing on the exact QoS model), for S = 4096 and five offerings.
- `scenario{1,2,3}.json`: the constraint/objective specifications those
  results were solved against.

`scenario1.json` bounds `max(execution_time + waiting_time)` by 1000, so
`scenarios/scenario1.qos` uses the same bound for a like-for-like comparison.
