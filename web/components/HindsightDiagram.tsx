import React from "react"
import { ArrowRight, Database, Lock, Bot, CheckCircle2, FileText, History } from "lucide-react"

const STAGES = [
  {
    title: "1. Historical Data",
    desc: "FAERS quarters, DailyMed SPLs, PubMed abstracts, RxNorm",
    icon: Database,
    tone: "bg-slate-100 border-slate-300 text-slate-900",
  },
  {
    title: "2. Time-Lock Gateway",
    desc: "Enforces as_of <= T, drops future items, logs audit & SHA-256",
    icon: Lock,
    tone: "bg-blue-50 border-blue-300 text-blue-950",
  },
  {
    title: "3. Agents + Debate",
    desc: "Miner, Profiler, Triage, Label, Lit, Skeptic vs Advocate, Judge",
    icon: Bot,
    tone: "bg-indigo-50 border-indigo-300 text-indigo-950",
  },
  {
    title: "4. Code Verifier",
    desc: "Checks IDs, verbatim quotes, stats numbers, and PMID edat <= T",
    icon: CheckCircle2,
    tone: "bg-emerald-50 border-emerald-300 text-emerald-950",
  },
  {
    title: "5. Verified Dossier",
    desc: "JSON + Markdown + Time-Lock Receipt + Zip Evidence Bundle",
    icon: FileText,
    tone: "bg-amber-50 border-amber-300 text-amber-950",
  },
  {
    title: "6. Later FDA Check",
    desc: "Eval-only comparison vs human-verified SrLC label changes",
    icon: History,
    tone: "bg-slate-900 border-slate-900 text-white",
  },
]

export function HindsightDiagram() {
  return (
    <section aria-label="Hindsight in one picture" className="bg-white border border-slate-200 rounded-xl p-5 shadow-sm">
      <div className="flex items-center justify-between mb-4">
        <h2 className="text-base font-semibold text-slate-900">Hindsight in One Picture</h2>
        <span className="text-xs text-slate-600">Capabilities separated: SrLC ground truth is eval-only</span>
      </div>
      <div className="grid grid-cols-1 md:grid-cols-6 gap-3 items-stretch">
        {STAGES.map((stage, idx) => {
          const Icon = stage.icon
          return (
            <div key={stage.title} className="flex items-center gap-2">
              <div className={`flex-1 h-full rounded-lg border p-3 flex flex-col justify-between ${stage.tone}`}>
                <div className="flex items-center gap-2 mb-1.5">
                  <Icon className="w-4 h-4 shrink-0" aria-hidden="true" />
                  <span className="text-xs font-bold leading-tight">{stage.title}</span>
                </div>
                <p className="text-[11px] leading-snug opacity-90">{stage.desc}</p>
              </div>
              {idx < STAGES.length - 1 && (
                <ArrowRight className="w-4 h-4 text-slate-400 hidden md:block shrink-0" aria-hidden="true" />
              )}
            </div>
          )
        })}
      </div>
    </section>
  )
}
