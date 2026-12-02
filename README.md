# Retro

Retro finds histories that meet a deadline with decaying resources. It can explain how much initial supply a missed goal needs, or compute a policy that responds to uncertain outcomes.

Use Python 3.10 or later. From this directory, run:

```console
python retro.py retry.retro --policy
python retro.py beacon.retro --explain --seed 7
python retro.py station-relay.retro --size power 39/50 30
python -m unittest discover -s tests -v
```

The first example chooses whether to retry after observing a failed transmission. Its exact delivery probability is 15/16. The second computes the battery increase needed to recover a missed broadcast. The third sizes an observatory supply against a probability target. For an installed command, run `python -m pip install -e .`, then substitute `retro` for `python retro.py`.

See [the language guide](Retro-Guide.md) for the grammar, worked cases, numerical semantics and limits.

For a machine-readable comparison with the optimal controller, run
`python retro.py retry.retro --best --mass-report --json`.
The highest-mass individual history is a successful slow transmission.
The optimal controller chooses the fast transmission and reserves time for a retry.

## License

MIT. See [LICENSE](LICENSE).
