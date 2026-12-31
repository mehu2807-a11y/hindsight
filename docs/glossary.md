# Glossary

- **FAERS**: FDA Adverse Event Reporting System — a public database of spontaneous adverse-event reports.
- **Signal**: a drug–event pair reported more often than expected by chance.
- **PRR**: Proportional Reporting Ratio — a disproportionality statistic.
- **IC025**: lower 95% confidence bound of the Information Component (Bayesian shrinkage statistic).
- **Label change**: the FDA adding/revising a warning in a drug's label (SrLC).
- **Time lock**: every tool call carries an `as_of` date; nothing dated after it is served.
- **Leak probe**: checks whether the model already knows the answer before a replay.
- **Evidence ID**: SHA-256 of a record's content; every agent claim cites one.
- **Verifier**: code that mechanically checks quotes, numbers, citations, and dates.
- **Dossier**: the structured case file for one signal (stats, features, label, literature, objections, judge decision).
- **Ledger**: sealed predictions on the latest data, published as a SHA-256 hash.
