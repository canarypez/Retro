# Changelog

## 1.9.0

- Added opt-in `--cache-dir` support for checked builds and resource frontiers. Timing analysis can survive edits to costs, handlers or probabilities.
- Added `LocalPlanner` for repeated decisions, bounded memoization and selective invalidation after model edits. Live sessions and audits reuse their own model snapshots.
- Extended policy solving to 1,000 ticks for all pool counts with an explicit evaluation stack. History enumeration retains its 100-tick limit.
- Added a four-resource relay example, repeatable work-count benchmark and regression tests for dependency changes, cache corruption, observation updates and large integer balances.

## 1.8.0

Added optional constant folding, elimination of unreachable actions and reuse of equivalent policy scores. Use `--check --optimize` to inspect changes, `--compile PLAN.rir --optimize` to save a schema 2 plan and `--verify-optimization PLAN.rir` to compare it with the source. Ordinary builds keep schema 1. A new routing example and two reproducible benchmarks cover score sharing, resource dependencies and concrete handler selection.

## 1.7.0

Added optional function signatures, static checks of expressions and planning windows, and a versioned JSON planning IR. Use `--check` to inspect a model and `--compile FILE.rir` to build a reusable plan. Existing planning tools accept compiled inputs.

## 1.6.0

Added the shared action runtime, named handler bindings, manual outcome reporting and event replay. Local backups now use the same runtime as the new CSV validation example. The runtime skips dispatch when every goal has probability zero and preserves pending operations across retries.

## 1.5.0

Added incremental primary-goal bounds, reuse of equivalent continuations across component exits, and a benchmark for time, memory and probability gaps.

## 1.4.0

Added a local two-directory backup executor, SHA-256 verification, checkpoint recovery, observed energy updates and replanning after real I/O outcomes.

## 1.3.0

Added independently checkable primary-goal policy certificates, infeasibility bounds, and partial certificates with tick cutoffs.

## 1.2.0

Added scoped planning components with nested instances, entry and exit resource contracts, a Retro planning standard module, and single-backup and double-archive examples.

## 1.1.0

Added three-resource exact Pareto planning, bounded approximate queries, inverse budget lookup, and grouped frontier output. The backup-window example exercises energy, bandwidth, and scratch-space tradeoffs.

## 1.0.0

Added reusable primary-goal frontiers, batch budget and inverse target queries, certified two-pool probability bounds, and a reproducible benchmark suite. Existing model syntax and numerical semantics are preserved.

## 0.7.3

Accelerated exact two-pool dominance checks and added optional conservative resource pruning and probability-band display. Added a two-pool numerical fixture and migrated three library examples to strict names.

## 0.7.2

Added exact two-pool Pareto frontiers and policy reconstruction, shared probability presentation, numerical golden fixtures, and a recursion diagnostic. A CLI migration notice accompanies evaluated legacy atoms; existing programs remain supported.

## 0.7.1

Added typed planning parameter checks, JSON rounding reports, bounded-error frontier display, configurable queue compilation limits, and headless dispatch imports. Solver arithmetic stays exact for probabilities.

## 0.7.0

Added hard worklist dependencies, per-task retry limits, ready-task scheduling, and resource costs. Added lexical closures, stable key-based sorting, explicit function references, quoted strings and opt-in strict expression names.

## 0.6.0

Added native value bindings, pure functions, records, reusable collection and graph operations, three standard modules written in Retro, and an evaluation query. Planning declarations can consume computed scalars.

## 0.5.0

Changed decay to a sequence of individually rounded per-tick multiplications. Multi-tick balances and exact repair endpoints can change by a few ULPs. Added optional early delivery, exact single-pool stochastic threshold curves, long-horizon policy reconstruction, replay constants, terminal reserve margins, and the frozen archive transfer case. Program records now expose an additional by flag.

## 0.4.0

Weights now parse as exact rationals. History queries use integer mass accumulation when practical. Optional mass statistics can time out independently. Added the comparison query, grouped resource deficits, consistent source locations and executable JSON examples.

## 0.3.0

Added highest-mass history search, conditional history probabilities, optional discarded mass, JSON output, relative file inclusion, and stochastic policy explanations. State budgets now scale with the horizon and reset between sizing probes. A shared deadline covers reconstruction before the CLI publishes the allocation. The relay example imports the base station, and the render example starts with enough power to deliver a full frame.

## 0.2.0

Added search limits, local overflow handling, explicit waiting, order-independent declarations, conditioned sampling of stochastic outcomes, and an installable CLI.
