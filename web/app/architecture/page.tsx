import React from "react"
import { HindsightDiagram } from "../../components/HindsightDiagram"

const COMPONENTS = [
  {
    name: "Time-Lock Gateway",
    path: "backend/hindsight/gateway/time_lock.py",
    desc: "Single entry point requiring as_of on every method. Enforces edat <= T on PubMed, published_date <= T on DailyMed, and fda_dt <= T - lag on FAERS. EvalGateway is capability-separated for ground truth.",
  },
  {
    name: "Deterministic Stats & Profiler",
    path: "backend/hindsight/stats/ & backend/hindsight/profiler/",
    desc: "Computes PRR, ROR, Yates chi-square, BCPNN IC/IC025, quarterly CUSUM spikes, co-suspect PRRs, duplicate PT-set clusters, and serious outcomes without touching an LLM.",
  },
  {
    name: "Durable Step Journal",
    path: "backend/hindsight/orchestrator/journal.py",
    desc: "Postgres-backed runs/steps engine using SELECT ... FOR UPDATE SKIP LOCKED, idempotent input_hash keys, lease expiry recovery, and OpenTelemetry spans.",
  },
  {
    name: "Agents, Sanitizer & Verifier",
    path: "backend/hindsight/agents/ & backend/hindsight/verifier/",
    desc: "Prompt-injection sanitizer neutralizes instruction payloads inside untrusted text; Verifier enforces verbatim quotes, stats numeric agreement, and PMID edat <= T with 1 repair retry.",
  },
]

export default function Architecture() {
  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold text-slate-950">Architecture &amp; Engineering Guarantees</h1>
        <p className="text-sm text-slate-700 mt-1">
          Inspect the data flow, durable step journal, time-lock capability separation, scaling strategy, and code layout.
        </p>
      </div>

      <HindsightDiagram />

      <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
        {COMPONENTS.map((c) => (
          <div key={c.name} className="bg-white border border-slate-200 rounded-xl p-5 shadow-sm space-y-2">
            <h2 className="text-sm font-bold text-slate-900">{c.name}</h2>
            <p className="text-xs font-mono text-blue-800">{c.path}</p>
            <p className="text-xs text-slate-700 leading-relaxed">{c.desc}</p>
          </div>
        ))}
      </div>

      <div className="bg-white border border-slate-200 rounded-xl p-5 shadow-sm space-y-2 text-xs text-slate-700">
        <h2 className="text-sm font-bold text-slate-900">Scaling &amp; Reproducibility</h2>
        <ul className="list-disc pl-5 space-y-1">
          <li>Horizontal worker scaling via Docker Compose replicas sharing Postgres <code>SKIP LOCKED</code> queues.</li>
          <li>Quarter-partitioned Parquet queried via DuckDB with precomputed cohort marginals (&lt; 60s per full cohort T).</li>
          <li>Content-addressed LLM response cache (SHA-256 of model_id + params + prompt) exportable to JSONL for zero-key replay mode.</li>
          <li>Import-linter CI contract mathematically prevents runtime agents from importing ground-truth SrLC modules.</li>
        </ul>
      </div>
    </div>
  )
}
