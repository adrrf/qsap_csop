array[OFFERING] of set of int: ALLOWED =
  [ { k | k in 0..N where (k = 0 \/ ((exec_i[o, k] + waiting_time_i[o]) <= (((3 * total_shots) + (200 * 10)) * 100))) }
  | o in OFFERING ];
constraint forall(o in OFFERING)( s_units[o] in ALLOWED[o] );
array[OFFERING] of var 0..COST_UB: cost_int;
constraint forall(o in OFFERING)( cost_int[o] = cost_i[o, s_units[o]] );
array[OFFERING] of var 0..FID_SCALE: fidelity_masked_int;
constraint forall(o in OFFERING)( fidelity_masked_int[o] = fid_masked_i[o, s_units[o]] );
constraint sum(o in OFFERING)( cost_int[o] ) <= ((1 * total_shots) * 100);
% qos_objective = objective * 1000000
var int: qos_objective = (-min(o2 in OFFERING)( fidelity_masked_int[o2] + (max(o3 in OFFERING)(FID_SCALE)) * (1 - bool2int(used[o2])) ));
solve minimize qos_objective;