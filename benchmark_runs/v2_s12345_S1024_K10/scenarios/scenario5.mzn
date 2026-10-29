array[OFFERING] of set of int: ALLOWED =
  [ { k | k in 0..N where (k = 0 \/ (fid_i[o, k] >= (22 * 40000) /\ (exec_i[o, k] + waiting_time_i[o]) <= (((1 * total_shots) + (300 * 4)) * 250))) }
  | o in OFFERING ];
constraint forall(o in OFFERING)( s_units[o] in ALLOWED[o] );
array[OFFERING] of var 0..COST_UB: cost_int;
constraint forall(o in OFFERING)( cost_int[o] = cost_i[o, s_units[o]] );
constraint sum(o in OFFERING)( bool2int(used[o]) ) >= 2;
% qos_objective = objective * 1000
var int: qos_objective = sum(o2 in OFFERING)( cost_int[o2] );
solve minimize qos_objective;