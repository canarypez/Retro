# How much cold reserve buys a credible backup route?

A climate archive is moving frozen research samples during a planned eight-hour freezer outage. The logistics lead has two decisions before packing begins: how much thermal reserve to load, and whether to reserve a courier in case the scheduled truck cannot accept the shipment. The receiving facility will sign for the samples only while at least three units of reserve remain.

This is a reproducible planning study with **synthetic inputs**. A unit represents a calibrated thermal margin in the model. The half-life, handling losses and carrier probabilities are assumptions. A deployment would need temperature-logger measurements and conditional carrier reliability data; these results do not establish a safe temperature or certify a cold chain.

## Model the decision

One tick is five minutes. Packing, inventory and release take 90 ticks, leaving six ticks for transport. Thermal reserve halves every 160 ticks. The table gives losses paid at departure in addition to ongoing decay.

| Route | Permitted departure | Transit | Handling loss | Outcome |
|---|---|---:|---:|---|
| Scheduled truck | Tick 90 only | 2 ticks | 2 units | Receipt with probability 3/4. Otherwise the crate is back at the dock at tick 92. |
| Reserved courier | Ticks 90–92 | 4 ticks | 5 units | Receipt with probability 19/20. Otherwise the shipment misses the deadline. |

The model uses `horizon 96 by`: a receipt at tick 92 completes the mission. The courier probability applies conditional on choosing it, including after a truck failure. It therefore assumes that failing to board the truck does not reduce courier reliability.

## Run the comparison

From the project root:

```console
python retro.py examples/archive-transfer.retro --frontier
python retro.py examples/archive-transfer.retro --size cold 49/50 10 --explain --json
python examples/verify_archive.py
```

The first command returns **all** changes in the optimal receipt probability, including resource levels between whole units. The second asks for the smallest whole-unit addition that meets a 98% service target. The verification script fixes one route at a time, runs both the point solver and the threshold solver, and checks their answers against direct probability calculations.

| Initial reserve, lower endpoint (rounded) | Best attainable receipt probability | Operational decision |
|---:|---:|---|
| 0 | 0% | Neither route can deliver the required reserve. |
| 7.422685 | 75% | Use the scheduled truck. |
| 11.892053 | 95% | Send the courier directly. |
| 14.949189 | 98.75% | Use the truck, then the courier if loading fails. |

Use the full-precision endpoints from the CLI for boundary checks. Each row extends to the next endpoint. At 14 units the best decision is the direct courier. **At 15 units, attempting the less reliable truck first becomes optimal.** A successful primary transfer arrives with 8.08655 units. Recovery after a failed attempt arrives with 3.03352 units, just **0.03352 above the receipt requirement**. That narrow model margin matters if the input parameters are uncertain.

| Initial reserve | Scheduled route only | Direct courier only | Retro adaptive policy |
|---:|---:|---:|---:|
| 14 | 75% | 95% | 95% |
| 15 | 75% | 95% | 98.75% |

At 15 units, the adaptive success probability is `3/4 + (1/4)(19/20) = 79/80`. The failure probability drops from 5% for the best single route to 1.25%, a 75% relative reduction. A single extra unit buys the recovery branch. Additional reserve above the last threshold cannot improve carrier reliability in this model. If common disruptions reduce backup reliability to a conditional probability q, the two-attempt policy meets 98% only when `3/4 + q/4 >= 0.98`, or **q >= 92%**. This is a concrete parameter for the logistics lead to verify.

## What the engine contributes

Manual arithmetic can verify the success probability of a proposed route. The frontier query solves the inverse question for every admissible route and initial balance at once. For each destination it pulls resource thresholds backward through the tick-by-tick transition, combines outcome probabilities, and keeps the best available action at each resource level. Only eight reachable state/time pairs are needed for this case.

The script also runs a **separate scaling control**: one state, three actions of different resource cost, and an exact deadline. At horizon 12 the point solver exceeds 25,000 evaluated states; the frontier visits 13 state/time pairs. At horizon 1,000 the frontier visits 1,001 pairs and returns just two starting-balance intervals. These counts demonstrate the benefit of sharing thresholds in this family. Models with many distinct probability levels can still generate large frontiers.
