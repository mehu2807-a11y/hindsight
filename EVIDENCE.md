# EVIDENCE.md

Every number below comes from a committed file. No accuracy metric is reported, because none has been measured.

## Development pilot: decisions by setup
Source: `results/pilot_v2/hindsight_v1/<arm>/items.csv` and `metrics.json`. 3 development drugs, 2 past dates, 6 replays per setup.

| Setup | Signals | Investigate | Monitor | Dismiss | Already labeled | Total cost | Latency p95 |
|---|---|---|---|---|---|---|---|
| `B1` | 43 | 43 | 0 | 0 | 0 | $0.000 | 1.0 s |
| `B3` | 44 | 20 | 19 | 1 | 4 | $0.109 | 952.3 s |
| `B3F` | 44 | 16 | 17 | 7 | 4 | $0.081 | 440.2 s |
| `B3F_RAND` | 44 | 16 | 24 | 0 | 4 | $0.059 | 422.1 s |

- **What it shows:** the agents send fewer signals to "investigate" than statistics alone, and forcing them to honour their own tests changes some verdicts.
- **What it doesn't show:** that those decisions were right. A dismissed signal could be a missed harm.
- **Known biases:** very small sample; only development drugs; step timings suggest later setups reused cached results, so cost and latency are not a fair comparison; all dates are before the model's stated training cutoff, so memorisation cannot be ruled out.

The `sensitivity`, `precision` and `false_alarms` fields in the pilot `metrics.json` files are zeros or raw counts produced without a reference set. Do not read them as results.

## Not measured yet
Sensitivity, precision lower bound, lead time, calibration and post-cutoff performance. All need human-approved label changes (`data/reference_set.parquet`) and one sealed test run.

## General limits
FAERS reports are voluntary, duplicated and influenced by publicity. They cannot prove that a drug caused an event. FDA label changes are an incomplete record of real harms.
