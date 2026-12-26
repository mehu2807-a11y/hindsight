# Timed Review Study: Protocol and Blank Data Sheet

> **Status:** BLANK TEMPLATE — **no results have been collected or filled in.**
> Label any completed output explicitly as a **non-expert pilot, n=4** unless conducted by
> qualified pharmacovigilance professionals.

## Study Design

- **Reviewers:** 4 teammates who did **not** build the specific dossiers being scored (`R1`, `R2`, `R3`, `R4`).
- **Pairs:**
  - **Pair A:** `R1`, `R2`
  - **Pair B:** `R3`, `R4`
- **Alerts:** 12 `dev`-split drug-event alerts (`A01`–`A12`), selected before the review starts from a completed `dev` replay (`as_of <= 2019-12-31`). Never use `test`-split drugs.
- **Formats (6 per reviewer):**
  - `raw_evidence`: raw FAERS 2×2 statistics, case-line summary, label excerpt at `T`, and PubMed abstracts at `<= T` (no Hindsight Skeptic/Advocate/Judge/commitment synthesis).
  - `hindsight_dossier`: full Hindsight dossier view (evidence citations, falsification tests, locked commitments, enforced verdict, agent trace).
- **Counterbalancing (swapped between pairs so alert difficulty cannot favor one format):**
  - Pair A (`R1`, `R2`) reviews `A01`–`A06` in `raw_evidence` and `A07`–`A12` in `hindsight_dossier`.
  - Pair B (`R3`, `R4`) reviews `A01`–`A06` in `hindsight_dossier` and `A07`–`A12` in `raw_evidence`.

## Reviewer Instructions

1. Do **not** inspect FDA SrLC, PVLens, or post-`T` web pages during the review.
2. Start a stopwatch when you open an alert; stop it the moment you write your decision and rationale.
3. Review alerts in randomized order (alternate formats if possible to avoid fatigue bias).
4. Record your result in the matching blank row of [timed_review_sheet.csv](./timed_review_sheet.csv):
   - `minutes_spent`: elapsed decimal minutes (e.g., `4.5`).
   - `decision`: one of `INVESTIGATE`, `MONITOR`, `DISMISS`.
   - `confidence_1_to_5`: integer `1` (very uncertain) to `5` (very confident).
   - `evidence_sufficient_y_n`: `Y` or `N`.
   - `notes`: short reason / missing information noted.
5. Report **every** row honestly once finished, including if Hindsight dossiers are slower or show lower confidence than raw evidence.
6. One hour of blind review with a qualified pharmacovigilance professional or faculty mentor should be recorded separately and never pooled into `n=4`.

## Blank Alert Key (Fill Before Review Starts)

| Alert ID | Dossier ID | Drug (`dev` only) | Event | `as_of` | Run ID |
|---|---|---|---|---|---|
| A01 | | | | | |
| A02 | | | | | |
| A03 | | | | | |
| A04 | | | | | |
| A05 | | | | | |
| A06 | | | | | |
| A07 | | | | | |
| A08 | | | | | |
| A09 | | | | | |
| A10 | | | | | |
| A11 | | | | | |
| A12 | | | | | |

## Blank Summary Table (Fill Only After All 48 Rows Are Complete)

| Format | Rows Completed | Median Minutes | IQR Minutes | Mean Confidence (1–5) | % `evidence_sufficient = Y` |
|---|---|---|---|---|---|
| `raw_evidence` | | | | | |
| `hindsight_dossier` | | | | | |

- **Format-order / fatigue notes:**
- **Disagreements between Pair A and Pair B:**
- **Honest limitations:**
