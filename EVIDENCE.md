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

## Verifier rejections in the pilot
Source: `verifier_rejections` in each `metrics.json`. The code-based Verifier rejected 42 claims in `B3`, 54 in `B3F` and 58 in `B3F_RAND`.

- **What it shows:** the Verifier catches claims it cannot match to stored evidence.
- **What it doesn't show:** that every remaining claim is true, or that every rejected claim was invented.

## One live run with full case files
Source: `data/demo/`. Panobinostat as of 2016-03-31, setup `B3F`, `gemini-3.1-flash-lite`, run on 2026-12-31. It produced 10 dossiers in about 2.5 minutes for $0.027, with no failed agent steps.

- **What it shows:** the full agent pipeline works end to end, and every step can be inspected.
- **What it doesn't show:** accuracy or stability. It found the same 10 signals as the pilot with near-identical report counts, but only 5 got the same decision.
- **Known limits:** none of its binding tests could be evaluated, so none changed a verdict. It found no label or PubMed records, so label status is unknown in every dossier. The name "panobinostat" was added by hand because the UMLS drug-name index was unavailable. An earlier run that day without that name was discarded, because it treated the drug as its own co-suspect. Some agent arguments lean on the model's general knowledge, such as "known class effect", which is a memorisation risk.
- **Wording note:** the stored text of these dossiers says "future-dated items dropped: 3". Those 3 were removed by an artefact filter, not for being future-dated. Newer runs use corrected wording.

## Safety and reliability checks
| Check | Result | Source |
|---|---|---|
| Attempts to read future data through the time lock | 50 of 50 blocked | `results/leak_hunter.json` |
| Injected faults, such as rate limits and a killed worker | 6 of 6 handled | `results/chaos.json` |
| Synthetic prompt-injection abstracts neutralised | 20 of 20 | `backend/hindsight/tests/test_verifier.py` |
| 8 dossiers with 1 worker, then 8 workers | 112.7 s, then 13.1 s | `results/scalability.json` |

- **What it shows:** the system passed the attacks and faults we wrote ourselves.
- **What it doesn't show:** safety against attacks we did not think of. The scaling run used **simulated** model delays, not live model calls. The injection abstracts are synthetic test data.

## Not measured yet
Sensitivity, precision lower bound, lead time, calibration and post-cutoff performance. All need human-approved label changes (`data/reference_set.parquet`) and one sealed test run.

## General limits
FAERS reports are voluntary, duplicated and influenced by publicity. They cannot prove that a drug caused an event. FDA label changes are an incomplete record of real harms.
