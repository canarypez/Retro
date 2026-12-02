# Retro language guide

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
```

Each program needs one `start`, one `horizon`, and one `want`. Declare each pool before referring to it, each action before modifying it, and the goal list before setting a reserve. Resource and action names must be unique within their respective namespaces. Combine all pools for a given modifier on one line. Each modifier may appear once per action and each reserve once per goal.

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

Within the selected goal, the weight of a feasible history is the product of its action weights. Its selection probability is that product divided by the sum of the products over all feasible histories for that goal. In the example, `collect → short` has probability 3/4 and `collect → pulse` has probability 1/4. A large weight on a fallback action cannot outrank a feasible preferred goal. Omit `--seed` to draw again, or supply an integer seed to replay a draw with the same interpreter and program.

## Experiments

Make each change independently to the original beacon program.

| Change | Predicted result | Rule being explored |
|---|---|---|
| Lower the broadcast reserve to 2 | Broadcast wins with 2.8284 charge | A terminal contract can change which goal wins. |
| Also in the lowered-reserve variant, raise the wide guard to 8 | Ping wins again | A terminal surplus cannot satisfy a missed entry guard. |
| Remove the collection gain | Collection ends with 3 charge. Both pings remain feasible. | Replenishment arrives after decay. |
| Shorten the horizon to 2 | All goals are unreachable | The deadline measures elapsed ticks. |
| Change the short weight to 9 | The short ping has probability 9/10 | Sampling changes within a fixed goal. |

For explicit waiting, add a self-loop such as `rule wait ready -> ready weight 1` and increase the horizon to four. The extra tick permits waiting and consumes a tick of decay. Positive durations bound loops. At horizon zero only the initial state can qualify, subject to its reserve.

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

The modifier `risk ACTION PROBABILITY -> ALTERNATE_STATE` follows its rule and may appear once per action. Supply a fraction or decimal strictly between zero and one. The alternate state must differ from the rule's destination. On each invocation the alternate state occurs with the declared probability; the ordinary destination takes the remaining probability. Draws on repeated attempts are independent. Both outcomes incur the same duration, cost, decay, and gain.

In the example, the first transmission costs two of six power units. After one tick of decay, the remaining two units can fund a retry. A successful first transmission uses the second tick to hold the delivered state. The chance of delivery by the deadline under this policy is `1 - (1/4)^2 = 15/16`, higher than the slow transmission's `9/10`. Change the initial power from six to five and run again. The first attempt would leave only 1.5 units for a retry, so the preferred first action switches to the slow transmission.

At the deadline each goal scores one for a matching state with sufficient reserves, and zero otherwise. An earlier dead end scores zero for every goal. For each legal action the planner averages its successor score vectors using outcome probabilities, then selects the lexicographically greatest vector in the order declared by `want`. For example, `want full preview` maximizes the probability of full quality first, then preview among policies tied on full quality. Exact ties select the lexicographically smallest action name. Rule weights continue to govern history sampling in the original mode and have no role in this optimization.

The CLI prints exact rational probabilities and the reachable part of the chosen policy. Each numbered line identifies a decision or terminal node. An edge such as `1/4 -> #2` points to the observed successor. Policies are computed deterministically, so omit `--seed`. Resource checks retain floating-point semantics. Risk declarations require policy mode; the existing `--explain` resource-repair analysis applies to deterministic histories. The planner caches distinct state, time and balance combinations. Runtime and memory can still grow exponentially when paths produce different balances.
