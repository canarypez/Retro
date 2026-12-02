# Retro language guide

## Search semantics and operational limits (0.3)

An action weight is an author's preference. A risk is an outcome probability conditional on taking that action. The default query samples a complete feasible history at the first reachable goal; each history has mass equal to the product of action weights and realized outcome probabilities. A stochastic step prints its observed destination in brackets. This distribution conditions on reaching the goal: it cannot forecast the probability that a controller will reach it. Use policy mode for that question. Policy mode maximizes the ordered vector of goal probabilities using the declared risks, independently of author preference.

`wait NAME STATE` declares a named one-tick action staying in that state with unit weight and normal resource decay. Waiting is opt-in. Declarations may reference later lines. Source order still fixes traversal order among rules and can affect seeded draws.

The CLI checks a cooperative search deadline (`--timeout`, default 8 seconds) and caps policy state evaluations (`--max-states`, adaptive default described below). Each sizing probe and the final reconstruction get a fresh state allowance under one shared deadline. Exit 0 means success, 1 means unreachable or target outside the sizing cap, 2 means invalid input or arguments, and 3 means search stopped at a limit. Exit 3 leaves feasibility undecided. A transition with a nonfinite resource result is unavailable. Sizing conservatively checks overflow of the varied pool before using binary search.

Resource balances use Python binary64 floats on supported CPython platforms. Decay uses the platform power operation followed by multiplication and addition. Rounded display values are informational. Exact threshold replay and seeded sample reproduction should use the same runtime and platform. Policy probabilities use rational arithmetic.

Retro chooses a history that reaches a requested future at an exact time. A program describes an initial state, a deadline, an ordered list of acceptable outcomes, and the actions that connect states. The interpreter works backward through the action graph. As a candidate history unwinds from the initial state, it accounts for resources in chronological order.

## Run the beacon example

Place `retro.py` and `beacon.retro` in the same directory. With Python 3.10 or later, run the following command there. The interpreter uses the Python standard library.

```console
python retro.py beacon.retro --seed 7
```

A beacon has three ticks to transmit. Its preferred outcome is a broadcast with at least four units of charge left for the next operator. A short ping is an acceptable fallback.

```text
start idle
horizon 3
resource charge 8 half 2
want broadcast ping
reserve broadcast charge=4

rule collect idle -> ready weight 1 charge=2
duration collect 2
gain collect charge=4
rule wide ready -> broadcast weight 1 charge=3
require wide charge=7
rule short ready -> ping weight 3 charge=2
rule pulse ready -> ping weight 1 charge=1
```

Working backward from `broadcast` at tick 3 gives `ready` at tick 2 and `idle` at tick 0. To check that history, start with eight units. Collection costs two up front. During its two ticks the remaining six halve to three. Collection then delivers four, so the transmitter starts with seven.

| Last action | Charge before action | Cost | Charge after one tick | Outcome |
|---|---:|---:|---:|---|
| wide | 7 | 3 | 2.8284 | Broadcast misses its reserve of 4 |
| short | 7 | 2 | 3.5355 | Feasible ping, weight 3 |
| pulse | 7 | 1 | 4.2426 | Feasible ping, weight 1 |

The seed above produces this output.

```text
goal=ping degradation=1 feasible_paths=2
collect -> short
charge=3.5355
```

`degradation` is the zero-based position in the goal list. The path count covers the selected goal and includes only histories that pass its reserve. The last line reports the balances after the final action.

## Syntax reference

Write one declaration per line. Whitespace separates tokens. A hash starts a comment through the end of the line. Names are case-sensitive, single tokens. State names are implicit. In the grammar below, brackets mark optional parts and an ellipsis marks repetition.

```text
start STATE
horizon TICKS
resource POOL INITIAL half HALF_LIFE
want GOAL [GOAL ...]
rule ACTION SOURCE -> TARGET weight WEIGHT [POOL=AMOUNT ...]
duration ACTION TICKS
require ACTION POOL=AMOUNT [POOL=AMOUNT ...]
gain ACTION POOL=AMOUNT [POOL=AMOUNT ...]
reserve GOAL POOL=AMOUNT [POOL=AMOUNT ...]
window ACTION FIRST LAST
risk ACTION PROBABILITY -> ALTERNATE_STATE
wait ACTION STATE
```

Each program needs one `start`, one `horizon`, and one `want`. Declarations can appear in any order. Names are resolved after collection. Resource and action names must be unique within their respective namespaces. Combine all pools for a given modifier on one line. Each modifier may appear once per action and each reserve once per goal.

| Declaration | Meaning |
|---|---|
| horizon | Exact finishing tick, an integer from 0 through 100. |
| resource | Initial balance and half-life in ticks. Half-lives may be fractional. |
| want | Goals in decreasing priority. The first feasible goal wins. |
| rule | Directed action with a positive weight. Listed costs are paid at entry. |
| duration | Integer elapsed time from 1 through 100. Defaults to one tick. |
| require | Minimum entry balances. Checking a threshold spends nothing. |
| gain | Resource amounts delivered at completion. Available to the next action. |
| reserve | Minimum final balances required to accept this goal. |

All quantities must be finite. Balances, thresholds, costs, and gains may be zero. Weights and half-lives must be strictly positive. Resource arithmetic uses floating point. Threshold comparisons use the stored values at full precision, while output rounds balances to five significant digits.

## How a history qualifies

1. Start at the first desired goal with the full time budget. For each incoming action, subtract its duration and search from its source. Skip actions longer than the remaining time. At zero ticks the state must equal the declared start.
2. Replay the candidate from the start. For every pool, its entry balance must cover both its guard and its cost. A guard of seven and a cost of three require seven on entry. Three units are spent.
3. For each action of duration *d* and each pool with half-life *h*, compute `exit = (entry - cost) * 2^(-d/h) + gain`. Omitted costs and gains are zero. Even a pool untouched by an action decays during its execution. All listed effects complete together.
4. At the deadline, check every reserve attached to the goal. If no history survives, repeat the search for the next goal. If all levels fail, the CLI reports `unreachable` and exits with status 1. Invalid declarations exit with status 2.

## What collapses

Within the selected goal, the weight of a feasible history is the product of its action weights and realized outcome probabilities. Its selection probability is that product divided by the sum of the products over all feasible histories for that goal. In the example, `collect → short` has probability 3/4 and `collect → pulse` has probability 1/4. A large weight on a fallback action cannot outrank a feasible preferred goal. Omit `--seed` to draw again, or supply an integer seed to replay a draw with the same interpreter and program.

## Experiments

Make each change independently to the original beacon program.

| Change | Predicted result | Rule being explored |
|---|---|---|
| Lower the broadcast reserve to 2 | Broadcast wins with 2.8284 charge | A terminal contract can change which goal wins. |
| Also in the lowered-reserve variant, raise the wide guard to 8 | Ping wins again | A terminal surplus cannot satisfy a missed entry guard. |
| Remove the collection gain | Collection ends with 3 charge. In this beacon program short costs 2 and pulse costs 1, so both fit. For short the final charge is about 0.70711. | Replenishment arrives after decay. |
| Shorten the horizon to 2 | All goals are unreachable | The deadline measures elapsed ticks. |
| Change the short weight to 9 | The short ping has probability 9/10 | Sampling changes within a fixed goal. |

For explicit waiting, declare `wait pause ready` and increase the horizon to four. The extra tick permits waiting and consumes a tick of decay. Positive durations bound loops. At horizon zero only the initial state can qualify, subject to its reserve.

The interpreter enumerates histories and samples in log-weight space. Time can grow exponentially with the horizon on heavily branching graphs. Short horizons make it practical to inspect how a guard, delivery, or deadline changes the set of possible futures.

## Explain a missed goal

Run `python retro.py beacon.retro --seed 7 --explain`. For each goal skipped before selection, Retro reports which constraint first fails on a representative path under the original balances and which initial balances would repair that path. If every goal fails, it explains all of them and exits with status 1. A goal with no path of exactly the required duration receives a timing and connectivity diagnostic.

For the beacon, the path `collect -> wide` finishes at tick 3 with 2.8284271 charge against a reserve of 4. Set the initial charge to **11.313708498984758** to make this path feasible. Use the printed absolute setting when editing the program. The displayed increase is rounded.

The analysis starts with the terminal reserve. If a later action needs balance R, the preceding action has cost C, gain G, guard Q and decay factor D. For positive D, the real-arithmetic entry threshold is `max(Q, C + max(0, R - G) / D)`. Applying this operation backward along the path gives a threshold for each starting resource. The interpreter finds the boundary using the same floating-point operations as execution. This also handles decay that rounds to zero.

With several pools, repairs are compared component by component. A repair is discarded if another needs no more of any pool. For example, an extra unit of fuel and two extra units of battery may represent two separate alternatives. Apply all settings within one alternative together. Equal repairs share one representative path. The analysis holds action rules, deadline, guards, and reserves fixed. It can examine exponentially many paths and runs only for missed goals when requested.

## Plan under uncertain action outcomes

Run `python retro.py retry.retro --policy`. A policy specifies what to do at each reachable decision point. After a transition the controller observes its destination and can choose a different next action for each outcome.

```text
rule send ready -> delivered weight 1 power=2
risk send 1/4 -> ready
```

The modifier `risk ACTION PROBABILITY -> ALTERNATE_STATE` may appear once per action. Supply a fraction or decimal strictly between zero and one. The alternate state must differ from the rule's destination. On each invocation the alternate state occurs with the declared probability; the ordinary destination takes the remaining probability. Draws on repeated attempts are independent. Both outcomes incur the same duration, cost, decay, and gain.

In the example, the first transmission costs two of six power units. After one tick of decay, the remaining two units can fund a retry. A successful first transmission uses the second tick to hold the delivered state. The chance of delivery by the deadline under this policy is `1 - (1/4)^2 = 15/16`, higher than the slow transmission's `9/10`. Change the initial power from six to five and run again. The first attempt would leave only 1.5 units for a retry, so the preferred first action switches to the slow transmission.

At the deadline each goal scores one for a matching state with sufficient reserves, and zero otherwise. An earlier dead end scores zero for every goal. For each legal action the planner averages its successor score vectors using outcome probabilities, then selects the lexicographically greatest vector in the order declared by `want`. For example, `want full preview` maximizes the probability of full quality first, then preview among policies tied on full quality. Exact ties select the lexicographically smallest action name. Rule weights continue to govern history sampling in the original mode and have no role in this optimization.

The CLI prints exact rational probabilities and the reachable part of the chosen policy. Each numbered line identifies a decision or terminal node. An edge such as `1/4 -> #2` points to the observed successor. Policies are computed deterministically, so omit `--seed`. Resource checks retain floating-point semantics. Conditioned history sampling also supports risk. The `--explain` resource-repair analysis applies to deterministic histories. The planner caches distinct state, time and balance combinations. Runtime and memory can still grow exponentially when paths produce different balances.

## Worked case: a six-tick observatory downlink

The station must boot, calibrate its instrument, expose for two ticks, and deliver an archive by tick 6 with at least one unit of power remaining. It starts with 12 power and 6 coolant; their half-lives are 8 and 6 ticks. Calibration can fail, and a second calibration consumes more coolant. A digest is acceptable if a full archive cannot be delivered. All constants are synthetic. The objective is lexicographic: any improvement in archive probability takes priority over digest delivery.

Run these three stages from the directory containing the interpreter.

```console
python retro.py station.retro --policy
python retro.py station-relay.retro --policy
python retro.py station-relay.retro --size power 39/50 30
```

| Stage | Initial power | Archive | Digest | Neither |
|---|---:|---:|---:|---:|
| Ground downlink | 12 | 60% | 40% | 0% |
| Add a scheduled orbital relay | 12 | 72% | 20% | 8% |
| Size the supply for a 78% archive target | 18 | 78% | 20% | 2% |

**1. Solve the baseline.** Boot and calibrate immediately. A successful calibration (4/5) allows an exposure and one ground transmission (3/4), yielding 3/5 archive probability. If the radio fails, one tick remains to compress the buffered packet into a digest. If calibration fails, the recovery branches still deliver a digest.

**2. Model the contact window.** The relay version adds a transmission costing four power with success probability 9/10. The declaration `window relay 5 5` permits starting it only at tick 5. With the original battery, the optimal policy spends tick 1 charging, then calibrates, exposes, and uses the relay. Multiplying 4/5 by 9/10 gives 18/25. A relay failure at the deadline leaves no time to compress. This explains why the better archive rate comes with an 8% chance of no delivery. A mission that prioritizes delivery of *anything* would require a different objective.

**3. Work backward from the service target.** Request a 39/50 archive probability and permit at most 30 extra whole power units. The minimum is six. The larger battery permits immediate calibration, a ground attempt at tick 4 and, on radio failure, a relay retry at tick 5. The archive probability becomes `(4/5) * (3/4 + (1/4)*(9/10)) = 39/50`. Independently evaluating additions of zero through seven units gives 72% at additions 0–4, 75% at 5, and 78% at 6–7. Extra battery cannot restore the coolant consumed by a failed calibration.

### Window and sizing reference

* `window ACTION FIRST LAST` sets inclusive integer **start** ticks, with `0 <= FIRST <= LAST <= 100`. Declare it once per rule. Completion must still fit the horizon. The same constraint applies to deterministic sampling, repair explanations, and stochastic policies.
* `--size POOL PROBABILITY MAX_UNITS` finds the smallest nonnegative whole-unit addition to one initial pool that meets the first goal's requested probability. It prints the resulting policy. Other pools, the deadline, and the model stay fixed. An already sufficient allocation returns zero. A target beyond the cap exits with status 1.
* Every policy feasible at a lower balance can be followed at a higher balance under these lower-bound resource rules. The best primary-goal probability therefore increases or stays constant. Sizing uses binary search on integer additions, evaluates only scores during probes, and builds the printable policy once at the winning allocation. This saves repeated policy rendering and uses logarithmically many probes in the cap. Each probe still solves a finite-horizon planning problem.


## Queries and diagnostics in 0.3

| Query | Interpretation |
|---|---|
| Default | Draw a history conditioned on the first reachable goal and its reserve. |
| `--best` | Return a maximum-mass history at that goal. Exact ties use the first history in enumeration order. |
| `--policy` | Choose actions before observing their outcomes and maximize the ordered goal probabilities. |
| `--explain`, `--size` | Explain deterministic repairs or stochastic policy misses; size one resource against a probability target. |

For example, run `python retro.py retry.retro --best --mass-report --json`. The slow transmission has mass 9/10. The three qualifying histories together have mass 147/80, so the conditional probability of this history is 24/49. The optimal controller instead starts with the fast transmission and delivers with probability 15/16. History mass includes action preferences and sums over alternative decisions, so it can exceed one. The optional discarded mass (13/80 here) covers executable histories of exactly the specified duration ending outside the chosen goal or failing its reserve. Early dead ends are excluded. This option costs an additional enumeration. Mass calculations use rational products of parsed binary64 weights and rational outcome probabilities.

On stochastic input, `--explain` reports a policy with terminal miss probabilities and resource-blocked alternatives at reached nodes. A blocked action is a local observation; its availability alone does not guarantee a better policy. With `--size power 39/50 30 --explain`, the observatory also reports the best primary probability one unit below the minimum. These are single-resource counterfactuals. The deterministic Pareto repair query remains available for programs without risk.

`include PATH` expands a file at the declaration site. Paths are single whitespace-free tokens relative to the including file. Included declarations share one namespace. Cycles and duplicate definitions produce diagnostics. CLI file queries and the Python API `load_program(path)` resolve includes; `parse(text)` accepts standalone source.

Policy searches allow 25,000 state evaluations through horizon 8, then 50,000 at 9, 100,000 at 10, and 200,000 from 11 onward. A limit diagnostic gives the evaluated count and a lower bound on the required total. Exact remaining work is unknown. The state limit counts evaluations, not bytes. The review's small loop benchmark estimated roughly 0.7 KB per state above baseline; at that rate ten million states alone need roughly 7 GB. Pools, branching, exact fractions, Python builds, and retained decisions change this substantially. Set both budgets explicitly for benchmarking.

`--json` writes one object for query results and runtime errors. Exit codes follow the table above. Probabilities and masses are strings containing exact rationals. Extremely large history masses use a hexadecimal numerator and denominator when decimal conversion exceeds Python's digit limit. Policy nodes carry their tick, balances, and either an action with successor IDs or a terminal status. CLI argument syntax errors are reported by argparse on stderr.
