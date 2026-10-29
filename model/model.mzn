%-----------------------------------------------------------------------------
% Block-based shot allocation model, all-integer formulation (fixed-point
% QoS values). Notes:
%   - the search variable s_units (units of STEP shots) indexes every table
%     directly, so tables have S/STEP+1 entries
%   - execution time is written as EXEC_A*s_units + EXEC_B*used when the
%     table is exactly affine at this fixed-point scale, instead of a lookup
%   - no floats reach the solver: a scenario compiled by src/qos_int.py
%     supplies integer constraints and an integer objective, and turns
%     per-offering max/min constraints into the allowed unit counts per
%     offering (the ALLOWED set) instead of solver constraints
% A compiled scenario is concatenated after this file (see qos_int.py for
% what it declares).
%-----------------------------------------------------------------------------

int: FID_SCALE   = 1000000;                        % fidelity resolution: 1e-6
int: MONEY_SCALE = 1000;                         % money resolution: milli-EUR
int: TIME_SCALE  = 1000;                    % time resolution: milliseconds

float: FID_SCALE_F   = int2float(FID_SCALE);
float: MONEY_SCALE_F = int2float(MONEY_SCALE);
float: TIME_SCALE_F  = int2float(TIME_SCALE);

%-----------------------------------------------------------------------------
% TASK
%-----------------------------------------------------------------------------

int: S;                                              % total shots of the task
constraint assert(S > 0, "S must be positive");

int: circuit_depth;                        % qc.depth(), as parsed from qasm
constraint assert(circuit_depth > 0, "circuit_depth must be positive");

int: STEP;                   % shots per offering must be a multiple of STEP
constraint assert(STEP >= 1, "STEP must be positive");
constraint assert(S mod STEP == 0, "S must be a multiple of STEP");

int: N = S div STEP;                                  % units of STEP shots

%-----------------------------------------------------------------------------
% OFFERING
%-----------------------------------------------------------------------------

enum OFFERING;

array[OFFERING] of float: time_per_shot_per_depth;         % seconds/shot/depth
array[OFFERING] of float: base_time;                    % seconds, fixed per job
array[OFFERING] of float: price_per_time;                       % EUR per time^BETA
array[OFFERING] of float: error_per_depth;             % per-gate-layer error rate
array[OFFERING] of float: waiting_time;                    % queue time, seconds

float: BETA = 0.9;                                              % cost discount

constraint assert(
  forall(o in OFFERING)(
    time_per_shot_per_depth[o] >= 0.0 /\ base_time[o] >= 0.0 /\
    price_per_time[o] >= 0.0 ),
  "time_per_shot_per_depth, base_time and price_per_time must be non-negative");
constraint assert(
  forall(o in OFFERING)( error_per_depth[o] >= 0.0 ),
  "error_per_depth must be non-negative");

%-----------------------------------------------------------------------------
% PER-UNIT TABLES  (parameters only -- happens at compile time)
%-----------------------------------------------------------------------------
% QoS functions with fixed-point rounding, evaluated at k*STEP shots for
% k = 0..N. k = 0 means the offering is unused.

float: CIRCUIT_DEPTH_F = int2float(circuit_depth);

array[OFFERING, 0..N] of float: exec_time_f =
  array2d(OFFERING, 0..N,
    [ if k = 0 then 0.0
      else time_per_shot_per_depth[o] * CIRCUIT_DEPTH_F * int2float(k * STEP) + base_time[o]
      endif
    | o in OFFERING, k in 0..N ]);

array[OFFERING, 0..N] of int: cost_i =
  array2d(OFFERING, 0..N,
    [ round(price_per_time[o] * pow(exec_time_f[o,k], BETA) * MONEY_SCALE_F)
    | o in OFFERING, k in 0..N ]);

array[OFFERING, 0..N] of int: exec_i =
  array2d(OFFERING, 0..N,
    [ round(exec_time_f[o,k] * TIME_SCALE_F) | o in OFFERING, k in 0..N ]);

% fidelity, including its value at k = 0 (used by an
% indexed pick like fidelity['fake_x'] of an unused offering) ...
array[OFFERING, 0..N] of int: fid_i =
  array2d(OFFERING, 0..N,
    [ let { float: depth_error = pow(error_per_depth[o] * CIRCUIT_DEPTH_F, 2.0),
            float: shots_error = if k = 0 then 0.0
                                  else pow(1.0 / (2.0 * sqrt(int2float(k * STEP))), 2.0) endif
          } in round(max(0.0, 1.0 - sqrt(depth_error + shots_error)) * FID_SCALE_F)
    | o in OFFERING, k in 0..N ]);

% ... and with 0 for an unused offering, for use inside aggregates
array[OFFERING, 0..N] of int: fid_masked_i =
  array2d(OFFERING, 0..N,
    [ if k = 0 then 0 else fid_i[o,k] endif | o in OFFERING, k in 0..N ]);

array[OFFERING] of int: waiting_time_i =
  array1d(OFFERING, [ round(waiting_time[o] * TIME_SCALE_F) | o in OFFERING ]);

int: COST_UB      = max([ cost_i[o, N] | o in OFFERING ]);
int: EXEC_TIME_UB = max([ exec_i[o, N] | o in OFFERING ]);

% Execution time is affine in k (a*k*STEP + base_time) -- when that still
% holds exactly after rounding to ms, use EXEC_A*k + EXEC_B*used instead of a
% table lookup (lookups are what solvers like CP-SAT choke on).
array[OFFERING] of int: EXEC_A =
  [ if N >= 2 then exec_i[o,2] - exec_i[o,1] else 0 endif | o in OFFERING ];
array[OFFERING] of int: EXEC_B = [ exec_i[o,1] - EXEC_A[o] | o in OFFERING ];
array[OFFERING] of bool: EXEC_AFFINE =
  [ forall(k in 1..N)( exec_i[o,k] = EXEC_A[o] * k + EXEC_B[o] ) | o in OFFERING ];

%-----------------------------------------------------------------------------
% DECISION VARIABLES
%-----------------------------------------------------------------------------

array[OFFERING] of var 0..N: s_units;          % the search variable
array[OFFERING] of var bool: used;             % offering gets >= 1 shot
array[OFFERING] of var 0..S: s;                % shots sent to each offering

constraint forall(o in OFFERING)( s[o] = s_units[o] * STEP );
constraint forall(o in OFFERING)( used[o] <-> s_units[o] > 0 );
constraint sum(o in OFFERING)( s_units[o] ) = N;          % shot preservation

int: total_shots = S;

%-----------------------------------------------------------------------------
% QOS SPEC  (generated by src/qos_int.py, concatenated after this file)
%-----------------------------------------------------------------------------
% Declares only the per-offering value arrays it references (cost_int,
% exec_time_int, fidelity_int, fidelity_masked_int), an optional ALLOWED
% set per offering, its integer constraints, and `solve minimize ...;`.

%-----------------------------------------------------------------------------
% OUTPUT  (parsed by benchmark.py)
%-----------------------------------------------------------------------------
output
  [ "shots    :\n" ] ++
  [ "  \(o): \(fix(s_units[o]) * STEP)\n" | o in OFFERING where fix(s_units[o]) > 0 ] ++
  [ "used: \(sum(o in OFFERING)(bool2int(fix(used[o]))))\n" ] ++
  [ "\(o): fidelity=\(int2float(fid_i[o, fix(s_units[o])]) / FID_SCALE_F)" ++
    " cost=\(int2float(cost_i[o, fix(s_units[o])]) / MONEY_SCALE_F)" ++
    " execution_time=\(int2float(exec_i[o, fix(s_units[o])]) / TIME_SCALE_F)" ++
    " waiting_time=\(waiting_time[o])\n"
  | o in OFFERING where fix(s_units[o]) > 0 ];
