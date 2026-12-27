# Retro standard library

Retro source can define pure functions and immutable data structures, run algorithms without a planning model, or use their results to configure a planner. Run from the project root:

~~~console
python retro.py examples/collections.retro
python retro.py examples/graph-plan.retro --eval --json
python retro.py examples/graph-plan.retro --best
~~~

## Write a reusable unit

~~~text
record Job name duration
fn finish job start = add $start (get $job duration)
let check = Job inspect 3
let done = finish $check 8
let longer = with $check duration 5
emit done longer
~~~

This prints 11 and a new job with duration 5. The original job still has duration 3. Use `include PATH` to share your own functions and records. Use `include std:core`, `include std:algorithms` and `include std:interval` to import the bundled Retro source modules. Each standard module is loaded once. File-based includes resolve relative to the containing file.

A binding has the form `let NAME = OP ARGS...`; parentheses delimit nested calls. Use `$name` to read a binding or a function parameter. A bare nonnumeric word is a text atom. Integer, fraction and decimal literals in expressions are exact rational numbers. Use whitespace-free text atoms. A declaration may refer to a later declaration. Cyclic value definitions raise a source-located error. Linear recursion can exhaust CPython at roughly 200 Retro calls (expression shape, interpreter and existing stack usage affect the limit). Use fold for linear traversals. The CLI warns once when evaluation uses a legacy bare text atom. The conditional `if CONDITION THEN ELSE` evaluates only the selected arm. Conditions must be boolean. Bindings have file scope after include expansion; function parameters are local.

`emit NAME ...` selects named results. A pure file runs directly. For a file containing planning declarations, use `--eval` for emitted values or a planning command for solver results. Bindings are computed once before planning; they cannot inspect a balance that changes on a stochastic branch. A scalar reference can fill a complete planning token, including the right side of `POOL=$amount`. Resource quantities cross into the planner's binary64 arithmetic. Durations require integer tokens. JSON encodes nonintegral rationals as strings.

## Collections and algorithms

| Unit | Operations | Behavior |
|---|---|---|
| List | `list`, `at`, `length`, `concat`, `take`, `drop` | Immutable, zero-based random access. Index errors are diagnosed. Slices use Python prefix/suffix conventions, including negative counts. |
| Stack | `stack`, `push`, `pop`, `top` | Constant-time linked stack. The last constructor argument is on top. Display order is top first. |
| Queue | `queue`, `enqueue`, `dequeue`, `front` | Persistent two-stack FIFO. Enqueue and dequeue are amortized constant time along a single update sequence. Reusing an older version can repeat a reversal. |
| Record | `record`, its constructor, `get`, `with` | Named fields. Updates return a new record. |
| Sequence algorithms | `sort`, `merge_sorted`, `lower_bound`, `map`, `filter`, `fold` | Stable sort; merge two sorted lists; binary-search insertion index. Search and merge expect sorted, comparable inputs. |
| Arithmetic | `add`, `sub`, `mul`, `div`, `abs`, `idiv`, `mod`, `lt`, `eq` | Exact arithmetic; integer division rounds down. |
| Directed graph | `graph VERTICES EDGES`, `edge SRC DST WEIGHT`, `bfs`, `toposort`, `shortest`, `path`, `cost` | BFS visit order; Kahn topological ordering; Dijkstra minimum-cost route. Costs are nonnegative rationals. Cycles in topological sorting and unreachable shortest paths raise errors. |

Empty-stack and empty-queue reads/removals raise errors. `pop` and `dequeue` return the remaining container; use `top` or `front` to read its item. Graphs retain the declared vertex and edge order; Dijkstra uses the vertex name to order equal-cost heap entries. BFS and topological sorting take O(V+E) time; Dijkstra uses a binary heap and takes O((V+E) log(V+E)) time including adjacency construction, treating numerical operations as unit cost.

## Modules written in Retro

| Import | Public operations |
|---|---|
| `std:core` | `sum`, `mean`, `square`, `sum_squares`, `clamp`, `contains_sorted` |
| `std:algorithms` | `gcd` by Euclid's algorithm and `merge_sort` by recursive splitting and stable merging |
| `std:interval` | `Interval start end`, `span`, `covers`, `shift`; endpoints describe [start, end) with start <= end |

For example, `fn sum xs = fold add 0 $xs` uses the same function syntax available to application authors. `fold` calls its function with the accumulator first and each list item second. In the graph example the route depot → hub → lab costs 5; both the duration and resource payment of a planning rule read that computed value.

## Typed equality, optional routes and callbacks

`eq` compares value types and then contents. Numbers compare exactly as rationals. A boolean differs from a number, even inside a record, stack, queue, list or option. Two queues compare in FIFO order regardless of their internal stack layout.

`find_route G SRC DST` returns an option. `some X` and `none` construct options, `is_some` tests presence, and `unwrap` reads a present value. Unknown endpoints remain model errors. Use lazy `if` for fallback:

~~~text
fn shipping_cost g a b = route_cost (find_route $g $a $b)
fn route_cost opt = if (is_some $opt) (cost (unwrap $opt)) 99
~~~

A function parameter can name a builtin or user function. For example, `fn apply f x = $f $x` accepts `apply abs -3`. Forward a callback to a sequence operation with `fn transform f xs = map $f $xs`. For lexical closures and explicit function references see the strict expression mode below. Legacy mode continues to accept bare text atoms.

## Planning with a bounded FIFO

Run `python retro.py examples/task-queue.retro --policy`. Declare the initial queue using ordinary Retro expressions, then bind it to the planning state:

~~~text
let jobs = queue index publish
worklist $jobs
horizon 4 by
attempt quick index duration 1 success 3/4
attempt careful index duration 2 success 99/100
attempt upload publish duration 2 success 1
~~~

An attempt acts only on the first job. Success removes that occurrence. Its first failure moves it to the back and marks its retry as used. Its second failure ends the plan unsuccessfully. Duplicate task names describe separate job occurrences. Clearing the queue reaches the goal `done`. Each attempt consumes its full duration on both outcomes. The compiler expands reachable queue configurations into ordinary Retro planning states; a tilde in a displayed state marks a job on its last try. The selected action is displayed as `name@queue-state`.

At four ticks, careful indexing followed by upload succeeds with probability 99/100. At three ticks, careful indexing leaves insufficient time for upload, and quick indexing gives 3/4. If only quick indexing is available at four ticks, the failure branch processes publish and retries index, giving 15/16 overall.

The default scheduling policy is FIFO among ready jobs, with one retry per occurrence. A by deadline accepts clearance immediately. An exactly deadline requires clearance on the final tick.

## Dependencies, retries, and resource budgets

Run `retro examples/release-pipeline.retro --policy` for an executable release pipeline. Worklist declarations expand into ordinary Retro rules. The compiler stops at 10,000 reachable queue configurations or 100,000 generated actions.

| Declaration | Meaning |
|---|---|
| `depends publish on index audit` | Every occurrence of both prerequisite tasks must have succeeded before publish can run. Unknown tasks and dependency cycles are rejected. |
| `retries index 2` | Each index job can be retried twice after the initial attempt. Zero disables retries. A failed job moves to the back if retries remain. |
| `schedule fifo` | Select the first unblocked occurrence; a prerequisite can run even when its dependent is at the head. |
| `schedule choose` | Let the controller select any ready occurrence. The action suffix identifies its zero-based queue slot. |
| `attempt quick index duration 1 success 3/4 energy=1` | Charge the declared pool on every attempt, including failures. Standard resource decay applies during execution. |

Worklist mode owns start, goal and rules. It accepts normal resource declarations and one deadline. Resource costs influence feasibility at execution time. The queue-state expansion uses structural reachability ignoring balances. Attempts are independent conditioned on their action; the finite queue starts with all task occurrences already present.

## Strict expressions and lexical callbacks

Add `names strict` once to apply strict expression names to the entire expanded program. Use JSON-style double quotes for text, `$name` for a bound value, and `&abs` for a function reference. Planning declarations retain their existing identifier syntax. Bare callback names in the dedicated map/filter/fold/sort_by function position also remain valid. Legacy source keeps its bare atoms. A quoted string can contain spaces, a hash sign, parentheses and JSON escapes. Substitution into a planning declaration still requires one safe token.

~~~text
names strict
fn make_offset delta = lambda x (add $x $delta)
let plus_two = make_offset 2
let ys = map $plus_two (list 1 2 3)
let sorted = sort_by (lambda x (abs $x)) (list -3 1 -2)
let result = call &abs -5
emit ys sorted result
~~~

A lambda captures the defining function's local bindings, and its own arguments can shadow them. Use `call FUNCTION ARG ...` for a computed callback, including a zero-argument closure. `sort_by` computes a key for each element and keeps input order among equal keys. User recursion still uses the host call stack.

## Planning components

A component describes a finite graph of actions with three state ports: `entry`, `success`, and `failure`. Declare a template with `component NAME [PARAM ...]` and close it with `end`. Instantiate it with `use INSTANCE NAME ENTRY SUCCESS FAILURE [ARG ...]`. Bind the three ports to distinct states in the surrounding model. Each instance gets private action and internal state names. A child can bind its success port to the next child's entry state. Wiring consumes no ticks or energy.

```retro
include std:planning
start ready
want protected
resource energy 7 half 100
horizon 4 by
use first verified_copy ready one_copy lost energy 2 1 1 1/4 0
use second verified_copy one_copy protected lost energy 2 1 1 1/4 0
```

Here the arguments select the pool, write cost, verification cost, write duration, verification failure probability and minimum remaining balance on success. Verification takes one tick. Its risk models a failed check after paying for the action. Losing the ability to afford an action leaves that path blocked. It does not dispatch the failure continuation. The declared probabilities describe conditional outcomes on each attempt; persistent faults must be modeled explicitly.

A template body may contain `rule`, `require`, `duration`, `window`, `risk`, `gain`, nested `use`, and resource contracts. A parameter reference such as `%pool=%cost` expands in the caller's instance. Durations, probabilities, and costs use ordinary Retro validation and arithmetic after expansion. Action windows use the model's absolute tick. Only the caller declares the horizon, resource half-lives, start, and goals. Exit states are terminal inside the component. Components may contain state loops bounded by the model horizon; recursive template instantiation is rejected. Compilation allows up to 100 nesting levels, 10,000 instances and 100,000 generated declarations.

`requires energy=6` guards every action leaving the entry port. `ensures success energy=2` or `ensures failure energy=1` guarantees a minimum balance upon entering that exit. The compiler inverts the action's actual cost, duration, decay and gain to find the minimum entry balance. Every possible outcome must satisfy its applicable contract before the action is available. This matters for risky actions because the resource payment precedes the outcome. These guards compose across nested instances and take no extra tick.

### Standard planning components

| Component | Parameters after the three ports | Behavior |
|---|---|---|
| `verified_copy` | `pool write audit ticks miss remaining` | Pay to write, then pay to verify. Only a passed check reaches success. |
| `retry_once` | `task pool write audit ticks miss remaining` | Try the supplied component again after its failure exit. |
| `fallback` | `primary alternate pool write audit ticks miss remaining alt_write alt_audit alt_ticks alt_miss` | Route failure to an alternative component with its own costs, duration, and failure probability. |

Both adapters expect child components with the six-argument signature of `verified_copy`. You can define other signatures and wire them directly with `use`. Import the definitions with `include std:planning`.

Run `retro-query examples/double-archive.retro --budget energy=6 --budget energy=7 --budget energy=9 --target 9/16`. The result moves from zero to 9/16 when both primary copies fit, then to 21/32 when the fallback also fits. The exact binary64 threshold for 9/16 is 6.05588663534397 units. Use `retro examples/single-backup.retro --policy` to inspect retry decisions. Both examples model backup operations. See [Local backup execution](Retro-Guide.md#local-backup-execution) for the executable two-directory model.

## Function signatures

Declare an optional contract with `signature NAME [ARG_TYPE ...] -> RESULT_TYPE`. Function arguments are positional. The signature and the matching `fn` can appear in either order. A signature activates static checking across the expanded source. Without signatures, request the same pass with `--check` or `--compile`.

```retro
names strict
record Parcel units priority
signature transfer_cost Parcel number -> number
fn transfer_cost parcel rate = mul (get $parcel "units") $rate
let crate = Parcel 3 "urgent"
let cost_estimate = transfer_cost $crate 3/2
emit cost_estimate
```

The result is 9/2. Passing a text rate such as `"fast"` produces an error naming the argument and source location. A record type uses its declared name. A record with the same fields and a different name has a different type.

| Type | Values |
|---|---|
| `integer`, `number` | Integral and general exact rationals. An integer satisfies a number contract. |
| `text`, `bool` | Strings and Boolean values |
| `list`, `stack`, `queue` | Immutable collections |
| `graph`, `route`, `option` | Graphs, paths with costs, and optional values |
| `function` | Closures and explicit function references such as `&abs` |
| `any` | An unconstrained value |
| A declared record name | An instance of that record |

The checker inspects every function body, both branches of `if`, known callback arities, field references and built-in operations. It propagates known element and field types when possible. A value whose type is still unknown may appear as `any`. A general numeric computation may produce an integer, so an integer contract is checked again at the call boundary. For example, a function declared to return an integer that evaluates `div $x 2` will reject an actual result of 3/2. Evaluation retains lazy branch selection. A signature checks a collection's outer type, with no declaration for its element type in this version.

See [checking and compiling a plan](Retro-Guide.md#checking-and-compiling-a-plan) for a runnable typed model and a portable plan file.
