# Retro

Retro plans backwards from a goal, accounting for time, uncertain outcomes and decaying resources. It can run a plan one observed action at a time and revise the next decision as conditions change.

[Reuse builds, query cached frontiers and replan locally](Retro-Guide.md#incremental-builds-and-local-replanning) with Retro 1.9. Run `python examples/benchmark_incremental.py` to follow a [four-resource uplink](examples/edge-sync.retro) over 1,000 ticks and see how a lower energy reading changes the decision.

[Check types and compile a plan](Retro-Guide.md#checking-and-compiling-a-plan) with `retro examples/typed-delivery.retro --compile delivery.rir`. Run `retro delivery.rir --policy` to solve the compiled model independently of its source files.

[Optimize and verify a plan](Retro-Guide.md#optimizing-and-verifying-a-plan) with `retro examples/optimized-routes.retro --compile routes.rir --optimize`. Check the saved model with `retro examples/optimized-routes.retro --verify-optimization routes.rir`. The [benchmark](examples/benchmark_optimizer.py) measures how many exact score evaluations the optimizer saves.

Use [interactive sessions and Python callbacks](Retro-Guide.md#running-a-model-with-observed-outcomes) to run a model. The [CSV example](examples/data_quality.py) adapts validation coverage to the available budget, and the [backup tool](Retro-Guide.md#local-backup-execution) recovers interrupted copies.

Use [incremental planning](Retro-Guide.md#incremental-planning) to refine probability bounds, [planning certificates](Retro-Guide.md#planning-certificates) to verify a guarantee, or [reusable queries](Retro-Guide.md#reusable-planning-queries-in-10) to find resource budgets. [Parameterized components](Standard-Library.md#planning-components) support retry and fallback plans.

| Start here | Use | Boundary |
|---|---|---|
| [Expression library](Standard-Library.md) | Compute values and build reusable functions | Prefer `names strict` for new code; legacy atoms are supported. |
| [Planning guide](Retro-Guide.md) | Choose a history, controller or resource threshold | Exact frontiers support one to three pools. Dense surfaces can exceed the search budget. |
| [Task queues](Standard-Library.md#dependencies-retries-and-resource-budgets) | Model dependencies, retries and costs | Worklist expansion defaults to 10,000 states and 100,000 transitions. |
| [Dispatch application](examples/Archive-Transfer.md) | Compare transfers and export a plan | Import `dispatch_core` for headless use; only the desktop needs Tk. |

**Programming library:** [Functions, records, collections and algorithms](Standard-Library.md). Run `python retro.py examples/collections.retro` for a standalone Retro program or `python retro.py examples/graph-plan.retro --eval` for a graph computation whose result feeds the planner.

**Desktop application:** Open `冷链转运调度台.pyw` on Windows with Python and Tk installed, run `python dispatch.py`, or launch `retro-dispatch` after installation. Enter the transfer deadline, carrier windows and measured reserve parameters. The desk compares supply and route choices, lets the dispatcher follow observed outcomes, saves reusable tasks as JSON, and exports an offline dispatch sheet. The initial values are demonstration data. The courier's conditional reliability after a truck failure can be set separately.

**Worked application:** [plan the transfer of a frozen climate archive](examples/Archive-Transfer.md). Compare two fixed routes with a contingent plan, calculate the smallest reserve meeting a 98% receipt target, and inspect the margin on its backup branch.

```console
python retro.py examples/archive-transfer.retro --frontier
python examples/verify_archive.py
```

Use Python 3.10 or later. From this directory, run:

```console
python retro.py station-relay.retro --compare
python retro.py beacon.retro --explain --seed 7
python retro.py station-relay.retro --size power 39/50 30
python -m unittest discover -s tests -v
```

The first example compares an individual history with an adaptive controller. The most likely qualifying archive history has conditional probability 2/7. Starting before any outcomes are observed, the optimal policy delivers an archive with probability 18/25. These probabilities answer different questions and have different denominators. The second computes the battery increase needed to recover a missed broadcast. The third sizes an observatory supply against a probability target. For an installed command, run `python -m pip install -e .`, then substitute `retro` for `python retro.py`.

See [the language guide](Retro-Guide.md) for the grammar, worked cases, numerical semantics and limits.

For a machine-readable comparison with the optimal controller, run
`python retro.py retry.retro --best --mass-report --json`.
The highest-mass individual history is a successful slow transmission.
The optimal controller chooses the fast transmission and reserves time for a retry.

## License

MIT. See [LICENSE](LICENSE).
