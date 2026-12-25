# hindsight-pv

Time-locked, evidence-locked pharmacovigilance signal investigation over FAERS.

Provides standalone deterministic modules for:
- `hindsight.gateway`: Time-Lock Gateway (`as_of` enforcement, audit log, SHA-256 evidence store)
- `hindsight.stats`: PRR, ROR, Yates chi-square, BCPNN IC/IC025, batch cohort scoring, and time series
- `hindsight.data`: FAERS parser, as-of deduplication, DailyMed, PubMed, RxNorm, and optional UMLS loader

**Research tool. Signals are hypotheses, not causal findings. Not medical advice.**
