This plan has ve parts:
. Problem statement
. What we build
. What the humans must do, with owners and dates
. Day-by-day plan
. Submission checklist
The companion le "Hindsight: AI Agent Build Prompt" is the prompt we give to the coding
agents.
. Only 4 people can be on the Hindsight team. Teams are capped at 4, "each participant may
join only one team and contribute to one submitted entry," and every member must be
listed on Devpost (Zyrelyx rules). The other 6 of us should not contribute to Hindsight's
code. They can form their own teams, such as Verdict and Two Readings.
. Never fabricate or round up a result. "Fabricating benchmarks/metrics or demo results"
leads to immediate disqualication (Zyrelyx rules). Every number in the video and write-up
must come from a committed script anyone can re-run. All AI-built code and third-party
components must be disclosed in the repo and on Devpost.
"Would our AI agents have caught this drug's side eect before the FDA did?" Hindsight
replays history to nd out, under a strict time lock. Then it runs the same team on today's data.
Rare side eects show up after approval. Clinical trials are small. Once a drug reaches
millions of patients, rare harms surface through spontaneous reports to the FDA Adverse
Event Reporting System (FAERS), a public database of millions of reports released every
quarter (FAERS quarterly files).
Statistics ood safety teams with noise. Screening FAERS for drug and side-eect pairs
that are reported "more than expected" produces huge candidate lists. The FDA itself says
this kind of data mining only generates hypotheses and cannot establish causality (FDA
Hindsight: Project Plan
0. Two rules that shape everything
1. Problem statement
One line
The problem

data-mining white paper). One published system cut 41,834 candidate pairs down to 97 by
focusing on events regulators care about (PubMed).
Each signal needs slow manual investigation. A safety scientist pulls the cases, checks
whether the label already lists the event, searches the literature, looks for confounders and
writes an assessment.
Earlier detection is measurable and matters. A 2026 study of 69 drugs approved in 2015–
16 found that a better statistical method raised sensitivity from 0.501 to 0.570 and caught
true signals about 5 months sooner (Haguinet et al.).
AI agents t this work, but nobody can trust a claim like "our AI would have caught it."
There are three reasons:
. The model may have memorized the answer. Models trained on the internet already
know many past label changes.
. The tools may leak the future. A literature search or label lookup run today returns
papers and label text from after the date being replayed.
. Evidence can be invented. Models make up citations, case counts and quotes.
Hindsight is a multi-agent system that investigates drug-safety signals like a safety team
would. It comes with three guarantees that existing tools don't oer together.
. Time-locked. Every tool call carries an as_of date. A gateway refuses any FAERS report,
paper or label version dated after it, and an audit log proves no future data was ever
served.
. Evidence-locked. Numbers come only from deterministic code. Every claim must cite a
record (FAERS case IDs, a PubMed ID with an exact quote, or a label version with an exact
quote), and a verier rejects any claim whose citation or quote doesn't check out.
. Leak-tested. We run a leak probe that asks the model whether it already knows the answer,
a masked-name arm (the drug appears as "Drug 17"), a placebo arm with shued evidence,
and a held-out set of label changes after the model's training cuto.
. Signal dossiers. A ranked list of "unlabeled signals worth investigating," each a structured
case le with statistics, case features, the Skeptic's objections, literature, label status and a
recommendation.
. A time machine. Pick a drug and a date, see exactly what Hindsight knew and agged
then, and compare it with what the FDA later added to the label.
. A sealed prediction ledger. On the latest data, Hindsight publishes its current top signals
with a SHA-256 hash, committed before the deadline. These can only be checked in the
future, and we say so.
Our solution: three guarantees
What Hindsight produces

Drug-safety (pharmacovigilance) teams at pharma companies.
Contract research organisations.
Regulators such as the FDA, and in India, CDSCO and the Pharmacovigilance Programme
of India.
Academic pharmacoepidemiologists.
Existing agent tools already explore FAERS (MedCheckpoint, Echo, PharmaGuard,
ToolUniverse pharmacovigilance skill). They mostly show case studies. Hindsight's contribution
is a systematic, time-locked, leakage-controlled replay that scores the agents against a full
reference set of real label changes, compared with statistical baselines at the same alert
budget.
We claim: what Hindsight agged, when, under the time lock, and how that compares with
baselines on a protocol we published before running the evaluation.
We don't claim causality. A report-based signal is a hypothesis (FDA white paper).
We don't claim clinical validity or medical advice.
We don't claim real-world adoption.
We don't claim certainty about "false positives." An unlabeled signal may still be real.
Data layer (deterministic)
  FAERS quarterly files -> de-duplicated as-of views (DuckDB/Parquet)
  SrLC label-change records, DailyMed label versions, PubMed (date-filtered)
  RxNorm drug-name normalisation
Time-Lock Gateway  <- every tool call passes as_of; audit log; property-tested
Orchestrator (durable step journal on Postgres: retries, leases, resume, budgets)
  1. Signal Miner (code): PRR, ROR, IC/IC025, chi-square, time series
  2. Case Profiler (code): reporter type, co-suspects, indications, duplicates, spike
  3. Triage agent: picks signals worth investigating under an alert budget
  4. Label agent: was the event already labeled as of T? (quote required)
  5. Literature agent: PubMed up to T (PMID + quote required)
  6. Skeptic agent: confounding, notoriety, duplicates, indication overlap
  7. Mechanism agent: biological plausibility from drug class/target (as of T)
  8. Advocate vs Skeptic rebuttal round -> Judge agent: investigate / monitor / dismi
  9. Verifier (code): checks every citation, quote, date and number; rejects failures
 10. Dossier Writer: structured JSON + readable case file
Who uses it
How it diers from existing tools
What we will claim, and what we won't
2. What we build
Architecture at a glance

Evaluation harness: pre-registered protocol, baselines, ablations, leak probe, bootst
Web app: Time Machine, Dossier, Agent Trace, Evaluation, Ledger, Architecture
Replay mode: cached LLM responses, so judges can explore with no API key
Item Decision
Historical
cohort
Novel drugs approved by the FDA in 2015–2016, matching the published baseline study (Haguinet
et al.). Split by drug into a dev set (about 30%) and a test set (about 70%), and freeze the split.
Ground
truth
Safety-related label changes from the FDA's SrLC database, which covers January 2016 onward
(FDA SrLC). Each positive is a (drug, event) added to Boxed Warning, Warnings and Precautions,
Contraindications or Adverse Reactions after approval. Every positive is checked by a human.
Replay
dates Quarterly, from 1 year after approval through 2019, then optionally through 2023
Data in
force at T
FAERS case versions with FDA receipt date ≤ T. Configurable reporting lag, default 0 days, with a
90-day sensitivity check.
Baselines B0: PRR (Evans criteria). B1: IC025 > 0. B2: a single model triaging the B1 list. B3: full Hindsight.
Ablations No Skeptic. No literature. Placebo (shuffled evidence from another drug). Masked drug names.
Leak
controls
A leak probe before each replay, reporting probe-positive cases separately. A post-cutoff cohort
of label changes after the model's stated training cutoff.
Metrics Sensitivity before the label date at a fixed alert budget, median lead time, precision@k (reported as a lower bound), and cost and latency per dossier. Bootstrap 95% CIs over drugs.
Honesty
file EVIDENCE.md lists what each number does not show
A durable orchestrator. Kill a worker mid-run on camera and show it resuming from the
journal.
Structured outputs with JSON-schema validation, retries with backo, and handling of
rate limits from openFDA, PubMed and the model APIs.
Per-run token and cost budgets, plus timeouts and circuit breakers.
Prompt-injection defence: abstracts and label text are treated as data, never as
instructions.
Full tracing of every agent step, tool call, time-lock decision and verier result, visible in
the UI.
Content-addressed caching of LLM calls, so evaluation runs and the no-key replay mode
are reproducible.
Tests, including property tests that the time lock never returns future data, and CI on
every push.
Evaluation design (write this into PROTOCOL.md and commit it before running the test
set)
Engineering features judges look for (Zyrelyx weights architecture at 35%)

The coding agents can't do the tasks below. Owners use the role names from section 4.
. Choose the 4 team members. Create the Devpost team and add all 4 names. Everyone must
be a student (Zyrelyx page). Owner: Product Lead.
. Create a public GitHub repo called hindsight, with branch protection on main. Add all 4
members. Owner: Product Lead.
. Get a free openFDA API key. Without a key, the limit is 1,000 requests per day. With one,
it's 120,000 (openFDA). Owner: Data Lead.
. Get an NCBI (PubMed) API key from an NCBI account, for a higher request rate. Owner:
Agents Lead.
. Apply for a UMLS licence from the U.S. National Library of Medicine, as a backup for
terminology mapping. PVLens needs it (PVLens). Our main path doesn't, but approval can
take days. Owner: Data Lead.
. Check MedDRA terms of use for academic or non-commercial use. MedDRA is the medical
terminology FAERS uses for side eects. We plan to use only the preferred-term text that
FAERS already contains, not the licensed hierarchy. Owner: Eval Lead.
. Choose the models and get API keys with a spending cap. Record each model's exact ID
and stated training cuto in MODELS.md, since the leak controls depend on it. Owner:
Agents Lead.
. Provision hosting: a single cloud VM (4 vCPU, 16 GB RAM, about 100 GB disk), a domain
or subdomain, and a managed Postgres instance or Postgres on the same VM. Owner:
Product Lead.
. Put all secrets in a password manager or GitHub Secrets. Never paste keys into prompts or
commit them. Owner: everyone.
. Verify the ground truth (most important human task). For every candidate positive (drug,
event, date) the agent extracts from SrLC, a human conrms it against the FDA page. Two
people independently check a 20% sample, and we report agreement. Expect a few
hundred items. Owner: Eval Lead, plus anyone free.
. Freeze the protocol by committing PROTOCOL.md and the dev/test split before running the
test set. Post the commit hash in our team chat as a timestamp. Owner: Eval Lead.
. Get outside review (our "proof from outside"). Ask a pharmacology professor, a clinical
pharmacist or a drug-safety professional to blind-review 10–15 dossiers and score whether
each is worth investigating. Quote them only with permission. Owner: Product Lead.
. Review the agents' work daily. Read the PRs, run the tests, and spot-check 5 dossiers
against their sources. The agents can be condently wrong. Owner: everyone.
3. What the humans must do
Tonight (Dec 19)
During the build

. Watch spending on the model and cloud dashboards every day. Owner: Agents Lead.
. Record the video using the script in section 5. Owner: Product Lead.
. Write the Devpost submission: the live URL, the repo, the video, the architecture and
setup summary, and the third-party and AI-use disclosures (Zyrelyx requirements). Owner:
Product Lead.
. Run a fresh-clone test. Someone who didn't build it follows the README on a clean
machine and opens the live site in incognito. Owner: Eval Lead.
Each member runs their own AI coding agents on one workstream, using the build prompt.
Role Owns
Data
Lead
FAERS ingestion, de-duplication, as-of
views, RxNorm mapping, Time-Lock
Gateway, statistics
Agents
Lead
Orchestrator, agents, Verifier, model
gateway, caching, budgets, tracing
Eval Lead
Reference set from SrLC, human
verification, protocol, baselines, ablations,
leak probe, EVIDENCE.md
Product
Lead
Web app, replay mode, deployment, docs,
video, Devpost, outside review
Date Goal Done when
--- --- ---
Sat Dec
19 Setup Repo, keys, Devpost team, VM ready. The build prompt has been given to the agents.
Sun Dec
20
Data foundation
FAERS 2012 Q4 onward loaded in DuckDB, with
de-duplication tests passing. The cohort drug list
is drafted.
Mon Dec
21 Time lock and statistics
The gateway and its property tests pass. PRR,
ROR and IC match hand-computed examples.
SrLC extraction has started.
Tue Dec
22
First end-to-end slice
One drug at one date produces one verified
dossier through all agents, and it shows in a bare
UI.
Wed Dec
23 Scale-out and durability
All agents run with retries, budgets and resume-
after-kill. Ground-truth verification is 50% done.
Thu Dec
24 Dev-set evaluation
Baselines and Hindsight run on the dev set. We fix
problems found there, but never look at the test
set.
At the end
4. Team and day-by-day plan

Role Owns
Fri Dec
25 Freeze Protocol and test split committed. Ground truth 100% verified. The UI Time Machine works.
Sat Dec
26 Test-set run
The full test-set evaluation, ablations and leak
probe run once. Results are committed as
produced.
Sun Dec
27
Product polish Evaluation dashboard, Ledger, Agent Trace view,
replay mode, deployed to the live URL
Mon Dec
28 Outside review and docs
Reviewers score the dossiers. README,
ARCHITECTURE, EVIDENCE, DATA and SAFETY
docs written.
Tue Dec
29 Video and hardening Video recorded. Fresh-clone test passes. Sealed ledger hash committed.
Wed Dec
30 Submit Devpost submitted by 11:59 PM IST, with all links checked in incognito
Thu Dec
31 Buffer Fixes only. The hard deadline is 8:45 PM IST.
If the results are weak, report them honestly. A clear "Hindsight beat IC025 on lead time but
not sensitivity, and here's why" still scores well on architecture and honesty. A fabricated
number disqualies us.
. 0:00–0:20, the hook. "In 2017, the data already held signs of a side eect the FDA added to
this drug's label in 2019. Would AI agents have caught it, without cheating?" Use a real
example from our results only.
. 0:20–0:50, why it's hard. Cover the three trust problems: memorized answers, tools
leaking the future, and invented evidence.
. 0:50–1:50, live run. Pick a drug and date in the Time Machine. Show the agents working,
the time lock refusing a future paper (shown in the audit log), the Skeptic raising
confounding, and the Verier rejecting a bad quote. Kill a worker and watch the run
resume. Finish on the dossier.
. 1:50–2:30, results. Show the evaluation table against baselines, with CIs, the leak-probe
and placebo results, and one honest miss.
. 2:30–2:50, real-world t. Cover the users, the sealed ledger, and cost per dossier.
. 2:50–3:00, limits. "Hypotheses, not causality. Not medical advice." End with the URL.
5. Video script (about 3 minutes)

[ ] Live deployment URL works in incognito, and replay mode needs no API key
[ ] Public repo: README with a 2-minute quickstart, ARCHITECTURE.md, PROTOCOL.md,
EVIDENCE.md, DATA.md, SAFETY.md, THIRD_PARTY.md, AI_USAGE.md, MODELS.md
[ ] Every number in the video and write-up traces to a committed script and output le
[ ] Protocol committed before the test-set run, with the commit hash quoted
[ ] CI passing, including the time-lock property tests
[ ] Sealed ledger hash committed and quoted on Devpost
[ ] Video uploaded, showing a real end-to-end run
[ ] All 4 members listed on Devpost
[ ] Third-party code, datasets and AI assistance disclosed
[ ] "Not medical advice" shown in the UI and docs
Zyrelyx overview and rules: https://zyrelyx-global-ai-hackathon.devpost.com/ and https://
zyrelyx-global-ai-hackathon.devpost.com/rules
FAERS quarterly data les: https://fis.fda.gov/extensions/FPD-QDE-FAERS/FPD-QDE-FAE
RS.html
openFDA API keys and limits: https://open.fda.gov/apis/authentication/
FDA SrLC database: https://www.accessdata.fda.gov/scripts/cder/safetylabelingchanges/
DailyMed label version history API: https://dailymed.nlm.nih.gov/dailymed/webservices-h
elp/v2/spls_setid_history_api.cfm
PVLens (label extraction, reference sets): https://github.com/GSK-Global-Safety/pvlens
Baseline study (IC SSM vs IC): https://arxiv.org/html/2504.12052v3
Earlier label-change prediction study: https://pubmed.ncbi.nlm.nih.gov/26946292/
FDA data-mining white paper: https://www.fda.gov/science-research/data-mining/data-m
ining-fda-white-paper
Stimulated-reporting example (statins and diabetes): https://link.springer.com/article/10.11
86/s44247-026-00325-1
6. Submission checklist
Key sources