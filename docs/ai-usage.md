# AI-assisted development

This codebase was built with initial scaffolding from Claude Code (Anthropic) and completed, audited, optimized, and verified with Antigravity (Google Deepmind), covering backend pipelines (FAERS, DailyMed, PubMed, openFDA, RxNav, SrLC, UMLS/PVLens loader), time-lock gateway, deterministic statistics and independent verification checks, LLM caching/resilience/sanitization, verifier and durable orchestrator, FastAPI endpoints, Next.js UI pages, CI workflows, and documentation.

All statistics formulas, the time-lock gateway, the verifier, the orchestrator journal, and agent schemas were verified against unit tests, Hypothesis property tests, security injection fixtures, independent statistical checks, and live API/UI tests. No benchmark or metric has been fabricated; every number in `results/` traces directly to a script run on recorded inputs.

AI usage was recorded here per the build prompt's requirement. Human team members own: reference-set verification, protocol freeze, live API-key runs, Devpost submission, and outside clinical review.

---

Co-Authored-By: Claude Fable 5.2 <noreply@anthropic.com>
