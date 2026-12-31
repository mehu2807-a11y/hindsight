# Questions for the humans

- Which 4 students are on the team; Devpost team created?
- Which models and API keys; spending caps (`docs/models.md` and `configs/final.yaml` use Google `gemini-3.1-flash-lite-preview` for fast roles + `gemini-2.5-flash` for `skeptic`/`judge`, cutoff `2025-01-31`; also supports `anthropic` and `openai` via env overrides)?
- Pre-freeze `PALBOCICLIB` handling: move `PALBOCICLIB` from `test` to `dev` in `results/split.json`, or report test metrics both with and without it?
- Security: `ADMIN_TOKEN` in local `.env` has been rotated to a 43-char random secret; disable `/review` completely on any public deployment.
- Stage B LLM tuning USD budget cap and `cost_target` per replay (see `docs/EVAL_OBJECTIVE.md`)?
- VM / domain / Postgres provisioning for deployment?
- Confirm the 2015–2016 FDA novel-drug approval list extracted via openFDA Drugs@FDA against FDA's published annual NME/BLA tables (69 drugs in Haguinet et al.).
- Which SrLC entries in `data/srlc_candidate_queue.csv` are confirmed positives (human verification via CSV or `/review`)?
- RxNorm overrides in `data/rxnorm_overrides.csv` to confirm for cohort drugs (brand names, salts, misspellings) and optional UMLS/PVLens directory (`UMLS_DATA_DIR`) once downloaded.
- Protocol freeze commit hash (`PROTOCOL_FROZEN_COMMIT`) before running the test set?
- Outside reviewer (pharmacologist / clinical pharmacist / drug-safety professional) for 10–15 blind dossier reviews?
- Public claim wording for UI, README, and video (see `docs/claims-style.md`)?
- openFDA API key and NCBI PubMed API key?
- **IC025 approximation verification (Section 6)**: Checked `IC025 ≈ IC - 3.3*(a+0.5)^(-1/2) - 2*(a+0.5)^(-3/2)` against Norén, Hopstadius & Bate (2013, *SMMR* 22(1):57–69) and an independent exact Gamma(a+0.5, E_ab+0.5) 2.5th-percentile solver (`stats/independent.py`). For `a >= 1`, they agree within ~0.04–0.21 bits (`a=0`: -10.32 vs -9.99; `a=3`: -2.07 vs -2.05; `a=10`: -1.08 vs -1.03); note that older `BCPNN.R` (`PhViD`/`pvm`) implements Norén et al. (2006) multinomial Dirichlet shrinkage (`alpha.. = 0.5/(q1.*q.1)`) rather than the 2013 Gamma-Poisson shrinkage formula. Both are deterministic; we retain the Gamma-Poisson shrinkage formula specified in Section 6 and cross-test both in `test_stats.py`.
