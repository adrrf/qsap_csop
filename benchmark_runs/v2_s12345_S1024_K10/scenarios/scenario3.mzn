array[OFFERING] of set of int: ALLOWED =
  [ { k | k in 0..N where (o != fake_torino \/ (k * STEP) >= 700) }
  | o in OFFERING ];
constraint forall(o in OFFERING)( s_units[o] in ALLOWED[o] );
array[OFFERING] of var 0..COST_UB: cost_int;
constraint forall(o in OFFERING)( cost_int[o] = cost_i[o, s_units[o]] );
array[OFFERING] of var 0..EXEC_TIME_UB: exec_time_int;
constraint forall(o in OFFERING)( exec_time_int[o] =
  if EXEC_AFFINE[o] then EXEC_A[o] * s_units[o] + EXEC_B[o] * bool2int(used[o])
  else exec_i[o, s_units[o]] endif );
constraint sum(o in OFFERING)( cost_int[o] ) <= (700 * 1000);
% qos_objective = objective * 1000
var int: qos_objective = max(o2 in OFFERING)( (exec_time_int[o2] + (waiting_time_i[o2] * bool2int(used[o2]))) + (min(o3 in OFFERING)((0 + waiting_time_i[o3]))) * (1 - bool2int(used[o2])) );
solve minimize qos_objective;