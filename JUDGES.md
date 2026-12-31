# For judges: 1-, 5-, and 15-minute paths

Open the live demo: https://hindsight-q9vv.onrender.com. No sign-in or API key is needed. To run it locally instead, use `make demo` and open `http://localhost/`.

## 1 minute
Open the **Time Machine**. It starts on panobinostat at 2016-03-31, with the decisions the agents actually made using only data available at that date. Move the slider one quarter to see them change.

## 5 minutes
Open **Pilot Results** and compare every signal across four setups: statistics only (`B1`), the multi-agent team (`B3`), the team with binding tests (`B3F`), and a random-test control (`B3F_RAND`). Tick "Chosen tests vs random tests differ" to see where the agents' own choice of test changed the outcome.

## 15 minutes
Run `make demo-kill` to watch a worker die mid-run and resume from the step journal without repeating completed model calls. Then read [ARCHITECTURE.md](ARCHITECTURE.md), [PROTOCOL.md](PROTOCOL.md) and [the audit report](docs/reports/audit-report.md).

## What this demo does not include
- **Accuracy results.** The FDA label-change reference set needs human review first, so sensitivity, precision and lead time are unmeasured. "Reveal the future" therefore shows no scored label changes.
- **Case files for the pilot.** Those stay in the pilot database. The **Dossiers** page instead has 10 case files from one separate real run on 2026-12-31, with the agent debate, trace and downloadable evidence.
- **Curated test-set cases.** None have been selected, because the sealed test evaluation has not been run.
