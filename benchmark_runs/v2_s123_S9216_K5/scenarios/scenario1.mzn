array[OFFERING] of set of int: ALLOWED =
  [ { k | k in 0..N where (k = 0 \/ ((k * STEP) >= 300 /\ fid_i[o, k] >= (9 * 100000) /\ (exec_i[o, k] + waiting_time_i[o]) <= (1000 * 1000))) }
  | o in OFFERING ];
constraint forall(o in OFFERING)( s_units[o] in ALLOWED[o] );
array[OFFERING] of var 0..COST_UB: cost_int;
constraint forall(o in OFFERING)( cost_int[o] = cost_i[o, s_units[o]] );
array[OFFERING] of var 0..EXEC_TIME_UB: exec_time_int;
constraint forall(o in OFFERING)( exec_time_int[o] =
  if EXEC_AFFINE[o] then EXEC_A[o] * s_units[o] + EXEC_B[o] * bool2int(used[o])
  else exec_i[o, s_units[o]] endif );
constraint sum(o in OFFERING)( cost_int[o] ) <= (800 * 1000);
% qos_objective = objective * 2000
var int: qos_objective = ((1 * max(o2 in OFFERING)( (exec_time_int[o2] + (waiting_time_i[o2] * bool2int(used[o2]))) + (min(o3 in OFFERING)((0 + waiting_time_i[o3]))) * (1 - bool2int(used[o2])) )) + (1 * sum(o4 in OFFERING)( cost_int[o4] )));
solve minimize qos_objective;