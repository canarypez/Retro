# Retro language guide

See [the standard library](Standard-Library.md) for pure functions, records, collections, graph algorithms and computed planning parameters.

## Search semantics and operational limits

An action weight is an author's preference. A risk is an outcome probability conditional on taking that action. The default query samples a complete feasible history at the first reachable goal; each history has mass equal to the product of action weights and realized outcome probabilities. A stochastic step prints its observed destination in brackets. This distribution conditions on reaching the goal: it cannot forecast the probability that a controller will reach it. Use policy mode for that question. Policy mode maximizes the ordered vector of goal probabilities using the declared risks, independently of author preference.

`wait NAME STATE` declares a named one-tick action staying in that state with unit weight and normal resource decay. Waiting is opt-in. Declarations may reference later lines. Source order still fixes traversal order among rules and can affect seeded draws.

The CLI checks a cooperative search deadline (`--timeout`, default 8 seconds) and caps policy state evaluations (`--max-states`, adaptive default described below). Each sizing probe and the final reconstruction get a fresh state allowance under one shared deadline. Exit 0 means success, 1 means unreachable or target outside the sizing cap, 2 means invalid input or arguments, and 3 means search stopped at a limit. Exit 3 leaves feasibility undecided. A transition with a nonfinite resource result is unavailable. Sizing conservatively checks overflow of the varied pool before using binary search.

Resource balances use Python binary64 floats on supported CPython platforms. Each distinct half-life yields one cached binary64 per-tick decay factor. JSON includes the factors under `decay`. Given identical binary64 inputs and factors, balances can be replayed with round-to-nearest, ties-to-even subtraction, individual tick multiplications and final addition, preserving subnormals. Rounded display values are informational. Exact threshold replay and seeded sample reproduction should use the same runtime and platform. Policy probabilities use rational arithmetic.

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
include PATH
start STATE
horizon TICKS [exactly | by]
resource POOL INITIAL half HALF_LIFE
want GOAL [GOAL ...]
rule ACTION SOURCE -> TARGET weight WEIGHT [POOL=AMOUNT ...]
duration ACTION TICKS
require ACTION POOL=AMOUNT [POOL=AMOUNT ...]
gain ACTION POOL=AMOUNT [POOL=AMOUNT ...]
reserve GOAL POOL=AMOUNT [POOL=AMOUNT ...]
window ACTION FIRST LAST
risk ACTION PROBABILITY -> ALTERNATE_STATE
bind ACTION HANDLER
wait ACTION STATE
```

Included files share the same namespace. Relative paths resolve against the including file. Use `load_program(path)` to expand includes; `parse(text)` accepts standalone source.

Each program needs one `start`, one `horizon`, and one `want`. Declarations can appear in any order. Names are resolved after collection. Resource and action names must be unique within their respective namespaces. Combine all pools for a given modifier on one line. Each modifier may appear once per action and each reserve once per goal.

| Declaration | Meaning |
|---|---|
| horizon | Deadline from 0 through 1000. Default: exactly. See solver limits below. |
| resource | Initial balance and half-life in ticks. Half-lives may be fractional. |
| want | Goals in decreasing priority. The first feasible goal wins. |
| rule | Directed action with a positive weight. Listed costs are paid at entry. |
| bind | Select the application handler for a rule or worklist attempt. See [execution](#running-a-model-with-observed-outcomes). |
| duration | Integer elapsed time from 1 through 1000. Defaults to one tick. |
| require | Minimum entry balances. Checking a threshold spends nothing. |
| gain | Resource amounts delivered at completion. Available to the next action. |
| reserve | Minimum final balances required to accept this goal. |

All quantities must be finite. Balances, thresholds, costs, and gains may be zero. Weights and half-lives must be strictly positive. Resource arithmetic uses floating point. Threshold comparisons use the stored values at full precision, while output rounds balances to five significant digits.

## How a history qualifies

1. Start at the first desired goal with the full time budget. For each incoming action, subtract its duration and search from its source. Skip actions longer than the remaining time. At zero ticks the state must equal the declared start.
2. Replay the candidate from the start. For every pool, its entry balance must cover both its guard and its cost. A guard of seven and a cost of three require seven on entry. Three units are spent.
3. For each action of duration *d* and each pool with half-life *h*, subtract cost, perform *d* consecutive binary64 multiplications by the per-tick factor `2^(-1/h)`, then add gain. Omitted costs and gains are zero. Even a pool untouched by an action decays during its execution. All listed effects complete together.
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

For the beacon, the path `collect -> wide` finishes at tick 3 with 2.8284271 charge against a reserve of 4. Set the initial charge to **11.313708498984756** to make this path feasible. Use the printed absolute setting when editing the program. The displayed increase is rounded.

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

* `window ACTION FIRST LAST` sets inclusive integer **start** ticks, with `0 <= FIRST <= LAST <= 1000`. Declare it once per rule. Completion must still fit the horizon. The same constraint applies to deterministic sampling, repair explanations, and stochastic policies.
* `--size POOL PROBABILITY MAX_UNITS` finds the smallest nonnegative whole-unit addition to one initial pool that meets the first goal's requested probability. It prints the resulting policy. Other pools, the deadline, and the model stay fixed. An already sufficient allocation returns zero. A target beyond the cap exits with status 1.
* Every policy feasible at a lower balance can be followed at a higher balance under these lower-bound resource rules. The best primary-goal probability therefore increases or stays constant. Sizing uses binary search on integer additions, evaluates only scores during probes, and builds the printable policy once at the winning allocation. This saves repeated policy rendering and uses logarithmically many probes in the cap. Each probe still solves a finite-horizon planning problem.


## Queries and diagnostics

| Query | Interpretation |
|---|---|
| Default | Draw a history conditioned on the first reachable goal and its reserve. |
| `--best` | Return a maximum-mass history at that goal. Exact ties use the first history in enumeration order. |
| `--policy` | Choose actions before observing their outcomes and maximize the ordered goal probabilities. |
| `--explain`, `--size` | Explain deterministic repairs or stochastic policy misses; size one resource against a probability target. |

For example, run `python retro.py retry.retro --best --mass-report --json`. The slow transmission has mass 9/10. The three qualifying histories together have mass 147/80, so the conditional probability of this history is 24/49. The optimal controller instead starts with the fast transmission and delivers with probability 15/16. History mass includes action preferences and sums over alternative decisions, so it can exceed one. The optional discarded mass (13/80 here) covers executable histories of exactly the specified duration ending outside the chosen goal or failing its reserve. Early dead ends are excluded. This option enumerates all executable histories through the deadline and can take several times as long as the main query. If only this extra pass times out, the CLI keeps the successful history, prints a warning on stderr in text mode, and returns exit 0. JSON reports a warning and a null discarded mass.

Weights accept positive decimals, fractions and scientific notation. Both `0.1` and `1/10` mean exactly one tenth. The engine uses integer scores on a shared denominator when practical and exact fractions otherwise. Long masses in plain text use a decimal approximation marked with a tilde. JSON retains exact values. State budgets apply to policy evaluation, including sizing probes. History enumeration and deterministic repair searches check the shared time limit.

On stochastic input, `--explain` reports a policy with terminal miss probabilities and resource-blocked alternatives at reached nodes. A blocked action is a local observation; its availability alone does not guarantee a better policy. With `--size power 39/50 30 --explain`, the observatory also reports the best primary probability one unit below the minimum. These are single-resource counterfactuals. The deterministic Pareto repair query remains available for programs without risk.

`include PATH` expands a file at the declaration site. Paths are single whitespace-free tokens relative to the including file. Included declarations share one namespace. Cycles and duplicate definitions produce diagnostics. CLI file queries and the Python API `load_program(path)` resolve includes; `parse(text)` accepts standalone source.

Policy searches allow 25,000 state evaluations through horizon 8, then 50,000 at 9, 100,000 at 10, and 200,000 from 11 onward. A limit diagnostic gives the evaluated count and a lower bound on the required total. Exact remaining work is unknown. The state limit also caps the number of concrete nodes when rendering a policy. Pools, branching, exact fractions, Python builds and retained decisions affect memory use. Set both budgets explicitly for benchmarking.

`--json` writes one object for query results and runtime errors. Exit codes follow the table above. Probabilities and masses are strings containing exact rationals. Extremely large history masses use a hexadecimal numerator and denominator when decimal conversion exceeds Python's digit limit. Policy nodes carry their tick, balances, and either an action with successor IDs or a terminal status. CLI argument syntax errors are reported by argparse on stderr.


## Deadlines and exact resource frontiers

`horizon 96 exactly` requires receipt at tick 96. With `horizon 96 by`, reaching a goal with its reserve allows immediate delivery. Delivery terminates the history and freezes its reported balances. The controller can also continue, for example to pursue a preferred goal. Stopping and continuing are separate decisions; equal policy values favor immediate delivery. History mass counts each distinct stopping path once. In by mode the optional mass report ranges over early accepted deliveries plus complete executable histories at the deadline.

`--frontier` computes the maximum probability of the first goal for **every finite initial balance of one pool**. Each row gives the inclusive minimum balance at which a new probability becomes attainable. Exact outcome probabilities are combined after the successor thresholds are inverted. Results include the actual initial balance's probability and the number of reachable state/time pairs. State budgets bound the processed threshold levels and a shared deadline limits runtime. The solver rejects transitions that can overflow at a finite balance because an upper cutoff breaks the lower-threshold representation.

Single-pool sizing without gains uses this frontier. Policy queries support deadlines up to 1,000 ticks. For horizons above ten, monotone models use a threshold table with one pool and one goal, or Pareto tables with two or three pools and ordered goals. Other models use an explicit stack to evaluate reachable balances. Dense models can still exhaust the state or time budget. History sampling, highest-mass history search and deterministic path repair retain a 100-tick limit. Terminal nodes in a policy's JSON output report signed reserve margins by pool.

See [the frozen archive transfer case](examples/Archive-Transfer.md) for a complete decision, two fixed-route controls, expected results and independent checks.

## JSON examples

Save this small program as `signal.retro`. Each example below is the actual CLI output.

```text
start ready
horizon 1
want sent
resource power 1 half 1
rule send ready -> sent weight 0.1 power=1
risk send 1/4 -> lost
```

`retro signal.retro --seed 7 --json`

```json
{"query": "sample", "goal": "sent", "degradation": 0, "feasible_paths": 1, "path": ["send[sent]"], "balances": {"power": 0.0}, "mass": "3/40", "feasible_mass": "3/40", "conditional_probability": "1", "decay": {"power": 0.5}, "exit_code": 0}
```

`retro signal.retro --best --json`

```json
{"query": "best", "goal": "sent", "degradation": 0, "feasible_paths": 1, "path": ["send[sent]"], "balances": {"power": 0.0}, "mass": "3/40", "feasible_mass": "3/40", "conditional_probability": "1", "decay": {"power": 0.5}, "exit_code": 0}
```

`retro signal.retro --policy --json`

```json
{"query": "policy", "probabilities": {"sent": "3/4"}, "nodes": [{"id": 0, "state": "ready", "tick": 0, "balances": {"power": 1.0}, "action": "send", "outcomes": [{"probability": "3/4", "node": 1}, {"probability": "1/4", "node": 2}]}, {"id": 1, "state": "sent", "tick": 1, "balances": {"power": 0.0}, "status": "accepted", "reserve_margins": {}}, {"id": 2, "state": "lost", "tick": 1, "balances": {"power": 0.0}, "status": "missed", "reserve_margins": {}}], "decay": {"power": 0.5}, "exit_code": 0}
```

`retro signal.retro --size power 3/4 2 --json`

```json
{"query": "policy", "probabilities": {"sent": "3/4"}, "nodes": [{"id": 0, "state": "ready", "tick": 0, "balances": {"power": 1.0}, "action": "send", "outcomes": [{"probability": "3/4", "node": 1}, {"probability": "1/4", "node": 2}]}, {"id": 1, "state": "sent", "tick": 1, "balances": {"power": 0.0}, "status": "accepted", "reserve_margins": {}}, {"id": 2, "state": "lost", "tick": 1, "balances": {"power": 0.0}, "status": "missed", "reserve_margins": {}}], "minimum_extra": 0, "resource": "power", "initial_balance": 1.0, "target": "3/4", "decay": {"power": 0.5}, "exit_code": 0}
```

## Crossing the model boundary

Declare `param required number` beside `let required = div 1 3`. Use `resource power $required half 8` to pass the value to the resource model. Contracts accept number, integer and text. The receiving slot checks its type even without an explicit contract. Resource quantities must be finite and nonnegative; numeric-looking text cannot supply a duration or a cost. Planning JSON lists rounded expression values in `conversion` with the source rational, binary64 result and hexadecimal encoding. Risk probabilities and weights remain exact. The `semantics` field identifies the numerical contract independently of package version.

Use `retro retry.retro --frontier --epsilon 1/20 --json` for grouped output. Each displayed row covers balances up to the next row. Its lower and upper success probabilities enclose all exact levels in that range and differ by at most epsilon. The probability at the actual starting balance stays exact. Grouping occurs after solving and saves output space; it cannot accelerate the solver or certify a service target that lies inside a displayed interval. Omit epsilon for every exact threshold. Long near-one probabilities in plain text show the remaining failure mass.

In a worklist model `worklimit 20000 150000` sets the maximum number of queue states and generated transitions. Higher caps can increase both memory consumption and compilation time. The caps count structural expansion before balance feasibility is known.

## Two-resource frontiers

Run `retro station-relay.retro --frontier --json`. Each row is a pair of inclusive minimum balances and a guaranteed primary success probability. For a given supply pair, take the greatest probability among rows affordable in **both** coordinates. A zero score is implicit if no positive row fits. There is no meaningful total ordering of these rows.

For a risky action, each outcome may use a different continuation. The DP takes the coordinatewise maximum of their required balances, inverts both resource transitions, and combines successor scores using the outcome probabilities. In exact mode a point is removed only when another requires no more of either pool and guarantees an equal or higher score. Policies compare full lexicographic score vectors. The state budget charges state/time rows and candidate combinations, before pruning. Dense surfaces and risky branch products can exhaust budgets even on short horizons.

Exact JSON is appropriate for replay. Plain text abbreviates long probabilities, showing residual failure mass for near-certain events. The six fixtures in tests/golden pin representative results to a numerical semantics identifier. Review fixture changes alongside the identifier and changelog whenever intentionally changing numerical behavior.

### Choosing the tolerance

Use `--frontier --epsilon 1/20` to group rows by absolute success probability. Each band keeps its incomparable minimum balance pairs. For a given supply pair, take the largest affordable lower and upper values separately. They enclose the computed probability and differ by at most 1/20. Display grouping leaves the reported probability at the initial balances untouched.

Use `--frontier --pareto-epsilon 1e-6` for faster two-pool solving. At each state and tick the solver may drop an equal-score point if both coordinates are relatively close to a retained feasible point. The retained point keeps its original balances. Each reported lower bound is achievable and can underestimate the optimum. The relative tolerance applies locally to resource coordinates. It gives no global bound on probability loss. Zero balances compare close only to zero. Omitting this option gives the exact solver.

The two flags can be combined. In JSON, `pareto_epsilon` records the relative solver tolerance, `pruned_points` counts near points dropped across all tables, and `solution` identifies conservative results. The display tolerance `epsilon` bounds the width of a probability band for the computed frontier. `root_points` precedes display grouping and `displayed_points` counts the emitted rows.

## Reusable planning queries in 1.0

Install the project and run the following command, or replace `retro-query` with `python retro_query.py` in the checkout.

```console
retro-query station-relay.retro --budget power=12 coolant=7 --budget power=20 coolant=8 --target 3/4
```

The model is solved once for its first declared goal. Each budget must name every pool exactly once. Repeated targets return every componentwise-minimal sufficient budget on the compiled frontier. An empty list means the compiled frontier has no witness. In exact mode this proves the target unreachable for any finite budget. Balances use the model's binary64 arithmetic. Probabilities in JSON use Retro's rational encoding.

To reuse the frontier from Python:

```python
from retro import load_program
from retro_query import compile_frontier

index = compile_frontier(load_program("station-relay.retro"))
options = index.requirements("3/4")
lower, upper = index.bounds(options[0])
```

Monotone models with one, two, or three pools are supported. Exact mode returns equal bounds. With two or three pools, pass `--pareto-epsilon 1e-6` (Python: `epsilon=1e-6`) to enable conservative pruning. One additional scalar solve per resource keeps that constraint and drops the others. Every original policy is feasible in every relaxation, so the smallest relaxed optimum is a valid upper bound. The retained feasible plans supply the lower bound. Equal endpoints certify the optimum at that budget. Unequal endpoints quantify uncertainty. In approximate mode reverse queries return sufficient budgets from the retained frontier and can miss cheaper alternatives.

The command writes one JSON document with schema version 1. The budget and target arrays preserve input order within each query type. Invalid inputs exit with status 2 and an exhausted search budget exits with status 3. The deadline covers compilation, including all relaxations. The state cap applies per solver pass.

Run `python examples/benchmark_frontiers.py` to measure a relay, a dependency-aware release queue and a dense three-route model in exact and bounded modes. Each JSON line records elapsed seconds, root point count and the total solver work units charged across passes. Compare timing on the same machine.


## Three-resource backup window

Run `retro-query examples/backup-window.retro --budget energy=12 bandwidth=8 scratch=6 --target 9/10`. Streaming consumes more bandwidth, compression consumes more energy, and staging needs additional scratch space. Scratch also has the shortest half-life and a terminal reserve. The specified budget guarantees 9/10 success. The exact inverse query finds four incomparable minimum budgets for that target.

Use `retro examples/backup-window.retro --policy` to see the adaptive actions at the declared balances. Use `--frontier --epsilon 1/20` to group the three-coordinate surface for display. Exact dominance checks sweep the first resource and index the remaining two. Dense surfaces can still exceed the search budget, particularly when both outcomes of a risky action have many feasible continuations.

## Composing plans

Import `std:planning` to wire verified copies, retries and fallback actions into a common resource budget. See [Planning components](Standard-Library.md#planning-components) for syntax, resource guarantees and two complete examples.

## Planning certificates

Run both commands against the same model. The first creates a new certificate file and the second checks it.

```console
retro-proof make examples/double-archive.retro archive.json --target 9/16
retro-proof check examples/double-archive.retro archive.json --target 9/16
```

Each node records the state, tick, balances in declaration order, policy choice, feasible actions, branch probabilities, and proof interval. A null choice ends the witness path and counts success only at an eligible goal with its reserves satisfied. The checker reads the original model including imports and checks its compiled fingerprint. It replays each supplied transition with the interpreter's resource arithmetic, checks completeness of the local action list, and checks the weighted child bounds. The lower endpoint is achieved by the recorded choices. The upper endpoint covers every feasible action, including stopping. Verification visits the supplied graph without running a planning search. The checker shares the parser and transition semantics with the interpreter.

At six units of energy the double archive returns [0,0]. The second write leaves less than the one unit required for verification. A target above the upper endpoint is unreachable for this initial state and horizon. A target at or below the lower endpoint is achievable. A target inside the remaining gap is undetermined.

Full generation enumerates reachable state, time and balance combinations for the first declared goal. Large certificates may exceed the default 50,000-node generation limit. Use `--max-nodes` to adjust it or `--cutoff 2` to stop expansion at tick two. An unfinished node then has upper bound one and the lower bound from stopping. Cutoff bounds can be loose. This certificate format covers exact and cutoff proofs; existing epsilon-pruned frontier JSON uses its own format. Checking a valid certificate with an unreachable target succeeds and reports that decision in JSON. Invalid certificates exit with status 2. The fingerprint binds the model and numerical semantics; it does not authenticate the author.

## Local backup execution

The installed command `retro-run` uses the bundled `retro_std/live_backup.retro` model. From a checkout, substitute `python retro_run.py`. Use a regular source file, two distinct local destination directories and a dedicated checkpoint path in an existing writable directory. Try the following in a fresh working directory containing a file named `sample.bin`.

```console
retro-run sample.bin left right --checkpoint job.json --steps 1
retro-run sample.bin left right --checkpoint job.json --energy 1
retro-run sample.bin left right --checkpoint job.json --energy 5
```

On successful local storage the first invocation verifies one replica and pauses. The second reports a degraded result because one energy unit cannot pay for the remaining action. The third supplies a new observed balance and finishes the second copy. Omit the energy option to keep the checkpoint balance. Use the same command and paths after interruption. An interrupted publication must be reconciled before supplying a new balance. Use `--steps 0` to inspect the plan at an action boundary.

One modeled tick covers a copy and its SHA-256 readback. The left and right actions consume three and four energy units respectively. Modeled failure probabilities are illustrative planning inputs. Real I/O outcomes select the branch. Each I/O failure consumes a modeled attempt, and the planner reevaluates its choices against the remaining five-tick horizon. Energy is a model input supplied by the caller. The tool does not measure battery charge. Time between runs consumes no modeled ticks.

The checkpoint contains source and model fingerprints, paths, balances, a pending action and event history. A companion lock serializes access. The executor verifies completed replicas on resume, publishes verified temporary files without overwriting existing targets, and reuses matching content after interruption. Different content at the same destination, changed source bytes or an altered completed replica stop the job. A process killed while writing can leave a temporary file. Resume operates at action boundaries and can recopy an unfinished file from the beginning. Use local storage supporting atomic rename on Windows or hard links on POSIX. A second directory on the same drive shares its failure risks.

Exit status 0 indicates complete or paused, 1 indicates degraded or blocked, and 2 indicates an input, checkpoint or integrity error. The JSON result reports the observed state and conditional plan probabilities. The backup adapter uses the shared action runtime to bind the four model actions to filesystem operations. The Python helper `retro_run.replan(program, state, tick, balances)` also supports other planning models and preserves absolute action windows.

## Incremental planning

Use `retro-scale station-relay.retro --steps 1 10 20 200` or run `python retro_scale.py` with the same arguments from the checkout. Each number grants additional node expansions. The command prints one JSON line per stage and keeps its search graph in memory across those stages. The initial resources and the first goal determine the question. This point query accepts any number of resource pools. Use `retro-query` for inverse budget queries on one to three pools.

The lower bound comes from feasible decisions followed by stopping at unfinished leaves. The upper bound allows unresolved outcomes to succeed. Each expansion considers every affordable action and both outcomes of risky actions. The planner follows an action with the largest upper bound and refines the outcome contributing the largest probability-weighted gap. A zero gap establishes the exact primary success probability. The reported action is the first decision supporting the current lower bound. A null action means the current witness stops. The model's other goals are ignored.

Use `--gap 1/20` to stop at an absolute probability gap of at most five percentage points, subject to the expansion budget. The optional `--seconds 2` adds a soft limit per stage, checked between expansions. Always inspect the returned gap. A single expansion can generate many children. Memory grows with the retained graph and cached state is scoped to the process.

```python
from retro import load_program
from retro_scale import Planner

planner = Planner(load_program("station-relay.retro"))
print(planner.refine(31))
print(planner.refine(200, gap="1/100"))
```

### Sharing work across component exits

Retro traces resource dependencies backwards from the primary terminal reserve and every cost and guard through both action outcomes. At a component exit, two histories at the same state and tick can share the remaining computation when their balances agree on every resource that could still matter. Dependencies propagate through cycles. If resource overflow could affect feasibility, all balances remain in the key. Use `Planner(model, share=False)` as a baseline with full balance keys.

Run `python examples/benchmark_scale.py` from the checkout to reproduce the comparison. Each JSON line includes cumulative wall time in seconds, peak Python allocations in bytes measured by tracemalloc, state count, expansions, cache hits and the probability interval. Model parsing is excluded. The benchmark checks final agreement on the relay, release queue and ten-stage pipeline. It separately checks a hundred-stage pipeline against the product of its independent stage probabilities. Each stage spends a private quota, so this workload favors sharing. Workloads that continue to use every pool may see little benefit and incur indexing overhead.

## Running a model with observed outcomes

A Retro model can drive a program in two ways. Use `retro-session` for a person or external worker reporting one outcome at a time. Use `retro_runtime.execute` to dispatch callbacks in a Python application. Both paths replan after each outcome with the remaining balances, the original deadline, absolute time windows and the full priority order in `want`.

### Manual session

From a checkout, replace `retro-session` with `python retro_runtime.py`. Start with a fresh checkpoint path. The following PowerShell session records a failed transmission followed by a successful retry.

```powershell
$first = retro-session retry.retro --checkpoint retry-job.json | ConvertFrom-Json
$second = retro-session retry.retro --checkpoint retry-job.json --report $first.operation_id failure | ConvertFrom-Json
retro-session retry.retro --checkpoint retry-job.json --report $second.operation_id success
retro-session retry.retro --checkpoint retry-job.json --audit
```

Each response contains the current state, tick, balances and conditional goal probabilities. A pending response includes the action, its handler name, a unique operation ID, the normal destination and any failure destination. Reading the same checkpoint again returns the same pending ID. A failed attempt that leads back to the same action receives a new ID. A duplicate report for an older ID is rejected. Report `failure` only when the action has a `risk` branch.

Give `--observe power=8` on the initial call to supply a current balance, or with a report to replace a balance after the transition. Unlisted pools retain the result of modeled costs, decay and gains. A pending operation needs an outcome before balances can change. A session stops as `blocked` when all goals have probability zero. Reopening a blocked session with a new observation can make an action feasible again.

Manual exit codes are 0 for pending, complete or verified, 1 for degraded or blocked, and 2 for an invalid request or execution error. A degraded result means the controller stopped at an accepted fallback goal.

### Application callbacks

```python
from pathlib import Path
import retro
from retro_runtime import Outcome, execute

program = retro.parse("""
start ready
horizon 1 by
want present
rule inspect ready -> present weight 1
risk inspect 1/10 -> missing
bind inspect check_file
""")
source = Path("README.md").resolve()

def check_file(request):
    return Outcome(source.is_file(), detail={"path": str(source)})

result = execute(program, "inspect-job.json", {"check_file": check_file},
                 context={"source": str(source)})
print(result["status"], result["last_result"])
```

`bind ACTION HANDLER` selects a key in the application's callback dictionary. HANDLER is a single identifier. With no binding the key is the full action name. Inside a component, local actions are scoped to their instance while handler names remain shared. In a worklist, bind the name declared by `attempt` to apply the same handler to every generated occurrence. The application explicitly supplies each callable.

A request provides `action`, `handler`, `state`, `tick`, a private copy of `balances`, `operation_id` and `recovering`. Return `Outcome(success=True, detail=None, observations=None)`. The outcome selects the actual branch. The model's probabilities guide planning. The optional detail must be JSON-compatible with finite numbers. Observations are a dictionary of measured balances to apply after the action. Pass `steps=1` to pause after one committed action, or `steps=0` to inspect the current plan. The returned dictionary includes `last_action` and `last_result`.

The runtime saves the pending operation before calling a handler. An exception, invalid result or interrupted commit leaves that operation available for recovery. On resume the callback receives the same ID with `recovering=True`. Make side effects idempotent, for example by looking up an earlier receipt under that ID before issuing a new request. A process can stop after an external effect and before the local commit. The checkpoint alone cannot guarantee exactly-once delivery to an external service.

A companion file locks each job. Use a dedicated path per job and keep the same execution mode, model and application context on resume. Include input fingerprints and adapter versions in the context when changes affect the meaning of a job. Existing local backup checkpoints upgrade on resume. An audit replays transitions and recomputes policy decisions, checking balances, branch destinations, ticks and probabilities without invoking handlers. It checks consistency with recorded observations. External facts and the contents of handler receipts remain the responsibility of the application.

### Worked application: CSV quality checks

The [CSV model](examples/data_quality.retro) chooses between a full numeric column scan and a cheaper prefix check. The [adapter](examples/data_quality.py) reads a UTF-8 CSV snapshot and reports missing values, incorrect field counts, malformed numbers and nonfinite values. Run these commands from the source tree with a file named `readings.csv` containing a `temperature` column.

```console
python examples/data_quality.py readings.csv --column temperature --checkpoint quality.json --steps 1
python examples/data_quality.py readings.csv --column temperature --checkpoint quality.json --budget 4
python retro_runtime.py examples/data_quality.retro --checkpoint quality.json --audit
```

After a valid header the default plan calls for a full scan. The updated credit balance allows only a prefix check. A passing prefix reaches `sampled` and exits with code 1. Only a full passing scan reaches `clean`. The default prefix covers up to 100 records. Set `--sample-size` consistently across invocations. Every invocation reads the whole file to compute its fingerprint, so the budget models validation work rather than file I/O. The report includes at most ten example defects and the total invalid record count for the inspected scope.

## Checking and compiling a plan

Use a fresh output path. These commands check [typed-delivery.retro](examples/typed-delivery.retro), compile it once and ask several tools about the same model. From a source checkout use `python retro.py`, `python retro_query.py` and `python retro_scale.py` in place of the corresponding installed commands.

```console
retro examples/typed-delivery.retro --check --json
retro examples/typed-delivery.retro --compile delivery.rir
retro delivery.rir --policy
retro-query delivery.rir --budget power=9 --target 19/20
retro-scale delivery.rir --steps 1 10
```

Three units at a rate of 3/2 cost 9/2 units of power. With nine initial units and a two-tick deadline, the first attempt delivers with probability 4/5. After failure a retry succeeds with probability 3/4. This gives 19/20 delivered and 1/20 delayed. The minimum initial balance for that 19/20 target is 7.715320387608879. Both actions use the same `ship` handler.

### What the check covers

`--check` checks expressions, then resolves top-level values and validates planning declarations. This includes evaluating constants needed for durations, costs and queue expansion. It runs no planning search or action handlers. The [type reference](Standard-Library.md#function-signatures) explains inference and runtime checks. A type error in an unused function or a skipped branch can fail compilation. Existing unsigned programs keep their ordinary lazy execution behavior outside checking and compilation.

The JSON report includes inferred value types, declared signatures, handler keys, the compiled model fingerprint and a list of warnings. Component definitions are checked for parameter references and statically named child calls. Full contract and action checks run on instantiated components. For planning models, the checker propagates possible ticks through both outcomes, respecting duration, absolute windows and the deadline. `earliest_ticks` reports the earliest permitted acceptance tick or null for an unreachable goal. This analysis ignores resource balances. A reachable tick alone gives no promise that the goal is affordable. Unreachable actions and goals produce warnings so a deliberately infeasible model can still be analyzed. Invalid input exits with status 2.

### Planning intermediate representation

A `.rir` file is a standalone UTF-8 JSON plan. Compilation resolves includes, evaluates bindings and lowers component instances and worklists to the same rules used by the interpreter. The result preserves action and pool order, handlers, reserve and guard thresholds, exact rational weights, probabilities and the original conversion reports. Floating-point resource values use binary64 hexadecimal strings. The file stores the plan before policy search. Use source for expression-only evaluation with `--eval`. Compilation requires a planning model and a new output filename ending in `.rir`.

The loader validates the format tag, schema version, numerical semantics, content checksum, rule structure and model fingerprint. Checksums detect changes to the payload. They do not authenticate the producer. Checking an existing `.rir` validates the compiled data and its timing constraints. The source expressions have already been evaluated. Keep the original files for editing or inspecting function types.

Compiled plans work with `retro`, `retro-query`, `retro-scale`, `retro-proof` and `retro-session`. Matching source and compiled plans can exchange policy certificates and resume the same session under the same application context. Application callbacks stay in the host process.

```python
import retro
from retro_std import ir
from retro_std.compiler import build

info = {}
source = retro.load_program("examples/typed-delivery.retro", type_info=info)
assert info["values"]["order"] == "Parcel"
restored = ir.loads(ir.dumps(source))
assert retro.policy(restored, score_only=True) == retro.policy(source, score_only=True)
report = build("examples/typed-delivery.retro")
assert report["handlers"] == ["ship"]
```

Pass an output path as the second argument to `build` to write a compiled plan with its conversion and diagnostic metadata. `retro.load_program` recognizes compiled files by their extension.

## Optimizing and verifying a plan

Use `--optimize` with `--check` to preview the changes or with `--compile` to save them. The optimizer is optional. Run these commands from a checkout with a fresh output path.

```console
retro examples/optimized-routes.retro --check --optimize --json
retro examples/optimized-routes.retro --compile routes.rir --optimize
retro examples/optimized-routes.retro --verify-optimization routes.rir
retro routes.rir --policy
```

In [optimized-routes.retro](examples/optimized-routes.retro), a router assigns a file to the east or west region. Both uploads cost two power units. The validator publishes the file with probability 4/5 and produces a preview with probability 1/5. A session on the west branch must still dispatch `send_west`, even though both regions have the same chance of success.

The JSON report places the following counts under `optimization`.

| Field | Example | Meaning |
|---|---|---|
| `folded_expressions` | 2 | Compute `div 2 2` and the enclosing addition after type checking. |
| `removed_actions` | `["express", "offsite"]` | East is reachable only after the express window closes. The old site has no incoming route. |
| `score_classes` | 5 | Six retained states need five distinct sets of continuation scores. |
| `shared_states` | 1 | East and west can share a score at the same tick with the same relevant balances. |
| `ignored_balance_slots` | 6 | Count state and resource pairs that can be left out of score cache keys. Staging space matters only at the start. |
| `verification.state_tick_pairs` | 6 | The independent traversal visits six reachable combinations of state and tick. |

### What changes during compilation and solving

The compiler evaluates closed scalar arithmetic and comparisons, including constant subexpressions inside functions. A constant `if` can select one arm while preserving lazy evaluation. The compiler checks both arms for type errors before folding.

An action is removable only when no start tick is possible from the declared start. The analysis follows both outcomes, including failure loops, and respects durations, windows and the deadline. It ignores balances. Actions that are too expensive today may become useful in a budget query or after an observation. Losing paths also matter for history mass.

The policy solver groups states with matching future choices. It compares timing, resource changes, guards, probabilities and the paired success and failure destinations. Each declared goal stays distinct. The point solver also tracks which balances can affect later costs, guards and goal reserves. A possible overflow disables balance removal. The solver keeps concrete actions, tie breaking, handler names and balances for execution and replay. Scalar and Pareto solvers can reuse a threshold table at the same tick. Incremental planning shares bounds across equivalent states. History enumeration keeps the original relative action order and weights.

### Verification and compatibility

Every optimized build checks the reduced graph against the expanded plan after constant folding. A second traversal by time layer checks that every reachable action remains available and that retained actions match in order and content. Use `--verify-optimization` to read the saved artifact and compare it with a fresh evaluation of the source with folding disabled. The verifier checks the planning model, history sampling scale and stochastic explanation mode. It skips the policy search and does not run handlers. It cannot establish the correctness of a solver implementation or an external callback.

```python
from retro_std.compiler import build, verify_build

source = "examples/optimized-routes.retro"
report = build(source, "verified.rir", optimize=True)
assert report["optimization"]["shared_states"] == 1
assert verify_build(source, "verified.rir")["verified"]
```

Ordinary source builds still emit IR schema 1. Optimized plans use schema 2 and require Retro 1.8 or later. Schema 2 retains the original sampling scale and risk flag even if the optimizer removes the last risky action. Removing actions changes the model fingerprint. Use the same compiled model for a checkpoint or certificate throughout its lifetime. Recompile from source after changing the start, deadline or action windows. Resource budget queries and observations on reachable branches remain supported.

### Measuring the savings

Run `python examples/benchmark_optimizer.py` from the project root. The script checks each exact result against an independent formula and counts point solver evaluations with `score_only=True`.

| Model | Original | Optimized | Exact probability |
|---|---:|---:|---|
| Ten transfers with separate quotas | 4,093 | 21 | (4/5)^10 |
| Sixteen equivalent dispatch regions | 36 | 6 | 19/20 sent, 1/20 delayed |

These counts exclude compilation, analysis and rendering the full policy. Small models with few reusable scores can take longer with optimization enabled. Measure elapsed time on your own workload before choosing a build mode.

## Incremental builds and local replanning

Use a build cache while editing a model, a frontier cache when comparing budgets, and a `LocalPlanner` when the next decision depends on new observations. The two disk caches are opt-in. The planner lives in the current Python process.

### Reuse a checked build

```console
retro examples/edge-sync.retro --check --optimize --cache-dir .retro-cache --json
retro examples/edge-sync.retro --compile sync.rir --optimize --cache-dir .retro-cache
retro examples/edge-sync.retro --verify-optimization sync.rir
```

The first call reads the source, expands includes, checks the program and saves a reusable build. The second call can publish the same plan from that build. Choose a fresh output name for each compilation. The compiler still refuses to replace an existing plan.

| Change since the previous build | Work reused |
|---|---|
| Same inputs and optimizer mode | The checked report and validated planning IR, if present |
| Cost, guard, initial balance, handler, weight or probability changes with the same graph and timing | Reachable start ticks and goal arrival times |
| An action window, duration, destination, start, deadline or ordered goal list changes | Recompute timing for the new graph |

The compiler hashes the ordered source rows with their resolved locations and dependencies, including standard modules. It reads the files on each invocation. This catches edits even if the timestamp and file size stay the same. A source change still runs the frontend. Reusing the timing analysis leaves resource checks, the model fingerprint and optimization verification dependent on the edited rules.

In JSON, `cache.hit` indicates a complete build hit and `cache.dependencies` counts distinct inputs. `cache.timing_hit` indicates whether the timing pass reused an earlier graph. It is null when the pass was skipped. The Python API accepts `build(source, output, optimize=True, cache_dir=".retro-cache")`.

### Ask another budget question

```console
retro-query station-relay.retro --target 3/4 --cache-dir .retro-cache
retro-query station-relay.retro --budget power=12 coolant=7 --cache-dir .retro-cache
```

Both queries use the same primary-goal surface. The second call can reuse it even in a new process. Starting balances, requested targets and the order of budget queries can change. The resource order, half-lives, rules, goals, numerical semantics and approximation settings must match. Exact and approximate surfaces have separate entries. Scalar budget and target lookups use binary search.

With caching enabled, inspect `cache.hit` and `cache.work_units` in the JSON result. In Python, pass `cache_dir` to `retro_query.compile_frontier` and inspect `index.cache_hit` and `index.work_units`. A hit uses zero solver work units. Reading the model and validating the saved thresholds still take time. The search deadline applies when loading the index.

Use a **trusted local directory** for caches. Entries are checksummed JSON, written through a temporary file and an atomic rename. A truncated entry or checksum mismatch triggers a rebuild. Checksums cannot authenticate the producer. A cache may contain model data and source paths. Disk entries persist until you remove them. Changing Retro versions starts a new set of entries. Checkpoints, certificates and the output plan remain separate from the cache.

### Replan after an observation

In [edge-sync.retro](examples/edge-sync.retro) a station waits for a scheduled uplink. It has energy, link capacity, staging space and transfer credits. Either region can publish a full archive or fall back to a digest. A full upload succeeds with probability 9/10 in the east and 4/5 in the west. The equal assignment probabilities give an initial full-publication probability of 17/20.

```python
from fractions import Fraction
import retro
from retro_std.local import LocalPlanner

model = retro.load_program("examples/edge-sync.retro")
planner = LocalPlanner(model, capacity=5000)
initial = {key: value for key, (value, _) in model.pools.items()}
scores, first = planner.decide("waiting", 0, initial)
assert scores == (Fraction(17, 20), Fraction(3, 20))
assert first == "sleep"

observed = dict(power=4, uplink=2, buffer=2, credits=1)
assert planner.decide("west", 998, observed)[1] == "full_west"
observed["power"] = 2
assert planner.decide("west", 998, observed) == ((0, 1), "compact_west")
print(planner.stats)
```

Supply the full balance map and the absolute tick. The planner returns exact probabilities in `want` order and the next action name, or `None` if there is no selected action. It can choose an action with a zero score when no goal is achievable. The execution runtime treats that situation as blocked and skips dispatch.

A planner owns a snapshot. `decide` reuses completed decisions with matching future resource needs. For eligible long horizons, the planner builds a threshold table from the first requested state and tick and reuses it across observations. `capacity` bounds the number of point entries, with the least recently used entry evicted first. Table storage is separate and subject to the search budget. Pass `limits=retro.Budget(max_states=50000, timeout=4)` to limit a decision. `planner.stats` reports cumulative evaluations, cache and table hits, current point entries and successful table builds. `planner.clear()` releases the entries and tables. Use one planner per worker.

### Edit a running model

```python
# Continue from the previous Python example.
model.incoming["archived"][1].costs["power"] = 5.0
changes = planner.update(model)
observed["power"] = 4
assert planner.decide("west", 998, observed)[1] == "compact_west"
print(changes)
```

`update` takes a new snapshot. A rule change invalidates the affected states and their predecessors through both outcomes in the old and new graphs. Unaffected point decisions can survive. Changing the deadline, goal order, resource order or half-lives clears the entire decision cache. A structural change discards the threshold table. Changing only initial balances preserves it. The returned counts describe invalidated states and retained or discarded entries. If you change a pruned plan, recompile the source first to recover any newly reachable actions.

A callback run and an audit each use one planner for their duration. Separate CLI runs reload the journal and create new planners. A live checkpoint remains bound to its original model fingerprint. Use a new checkpoint to execute a different model.

### Reproduce the benchmark

Run `python examples/benchmark_incremental.py`. It checks 41 observations against fresh decisions and the independent 17/20 probability. The 1,000-tick case takes 20,667 point evaluations with a new planner per observation and 1,004 with a shared planner. When the west relay reports reduced energy, the fallback takes one extra evaluation. These are work counts. Compilation, table construction, disk access and wall-clock time are separate measurements.
