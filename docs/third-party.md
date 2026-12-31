# Third-party libraries, datasets, and code snippets

## Python (backend — packaged as `hindsight-pv`)

| Library | Purpose | License |
|---------|---------|---------|
| Python 3.12+ | runtime | PSF |
| uv | dependency management | MIT / Apache 2.0 |
| FastAPI | web API framework | MIT |
| Pydantic v2 | data & schema validation | MIT |
| SQLAlchemy 2 | ORM / Postgres & SQLite step journal | MIT |
| Alembic | migrations | MIT |
| psycopg | Postgres driver | LGPL |
| DuckDB | analytics / Parquet SQL views | MIT |
| PyArrow | Parquet serialization | Apache 2.0 |
| httpx | HTTP client | BSD |
| tenacity | exponential-backoff HTTP/LLM retries | Apache 2.0 |
| truststore | OS native TLS certificate store integration | MIT |
| structlog | structured JSON logging | MIT / Apache 2.0 |
| OpenTelemetry | distributed tracing spans | Apache 2.0 |
| pytest | test runner | MIT |
| Hypothesis | time-lock property tests | MPL 2.0 |
| Playwright | browser UI smoke tests | Apache 2.0 |
| ruff | linter | MIT |
| mypy | strict static type checker | MIT |
| import-linter | architectural boundary enforcement | BSD |
| pip-audit | dependency vulnerability audit | Apache 2.0 |

## Datasets & References

| Dataset / Reference | Source | Terms | Use |
|---------------------|--------|-------|-----|
| FAERS quarterly ASCII | https://fis.fda.gov/extensions/FPD-QDE-FAERS/FPD-QDE-FAERS.html | U.S. government public data | core analysis |
| FDA Drugs@FDA / openFDA | https://api.fda.gov/drug/drugsfda.json | U.S. government public data | 2015–2016 cohort metadata |
| FDA SrLC | https://www.accessdata.fda.gov/scripts/cder/safetylabelingchanges/ | U.S. government public data | ground truth (eval only) |
| DailyMed SPL | https://dailymed.nlm.nih.gov/ | U.S. government public data | historical label text |
| PubMed | https://pubmed.ncbi.nlm.nih.gov/ | NCBI terms | literature abstracts (`edat <= T`) |
| RxNorm / RxNav / RxClass | https://rxnav.nlm.nih.gov/ | NLM terms | drug normalisation & class lookup |
| UMLS Metathesaurus (optional backup) | https://uts.nlm.nih.gov/ | NLM UMLS License | optional terminology/PVLens mapping |
| Norén et al. (2013) / `bips-hb/pvm` | https://github.com/bips-hb/pvm/blob/master/R/BCPNN.R | GPL-2 / literature reference | independent BCPNN comparison only |

## Frontend (Next.js)

| Library | Purpose | License |
|---------|---------|---------|
| Next.js | App Router framework | MIT |
| React | UI | MIT |
| TypeScript | language | Apache 2.0 |
| Tailwind CSS | styling | MIT |
| Recharts | charts | MIT |
| TanStack Query | server state | MIT |
| lucide-react | accessible icons | ISC |

## Design & UX Guidelines Referenced

| Resource | Source | License | Use |
|----------|--------|---------|-----|
| `frontend-design` skill | https://github.com/anthropics/skills/tree/main/skills/frontend-design | Apache 2.0 / repo license | Visual hierarchy & anti-template design direction for `site/` |
| `web-design-guidelines` & `web-interface-guidelines` | https://github.com/vercel-labs/web-interface-guidelines | MIT | Accessibility, focus, typography, and interaction checklist for `site/` |
