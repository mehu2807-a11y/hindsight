"use client"

import React from "react"
import Link from "next/link"
import { useQuery } from "@tanstack/react-query"
import { ArrowRight, Clock, FileCheck2, Lock, Microscope, ShieldAlert } from "lucide-react"
import { apiFetch, EvalResponse } from "../lib/api"
import { HindsightDiagram } from "../components/HindsightDiagram"
import { GlossaryTip } from "../components/GlossaryTip"

const CURATED_SLOTS = [
  { category: "Early catches (3)", desc: "Signals flagged before the FDA label change date under time lock." },
  { category: "Honest misses (2)", desc: "Real FDA label changes Hindsight missed, and why." },
  { category: "Skeptic dismissals (2)", desc: "Signals correctly dismissed due to stimulated reporting or confounding." },
  { category: "Already labeled (1)", desc: "Event caught by the deterministic Label agent from DailyMed as of T." },
  { category: "Verifier bad-quote catch (1)", desc: "Claim rejected mechanically because quote did not match evidence." },
  { category: "Time-lock future paper drop (1)", desc: "PubMed record with edat > T blocked and logged in the audit trail." },
]

export default function Landing() {
  const { data: evalData, isLoading, error } = useQuery<EvalResponse>({
    queryKey: ["eval-landing"],
    queryFn: () => apiFetch<EvalResponse>("/eval/hindsight_v1"),
  })

  const arms = evalData?.arms ? Object.values(evalData.arms) : []
  const curated = evalData?.curated_cases || []

  return (
    <div className="space-y-8">
      {/* Above-the-fold Hero + Arms Comparison Table */}
      <section className="grid grid-cols-1 lg:grid-cols-12 gap-6 items-start">
        <div className="lg:col-span-6 space-y-4">
          <div className="inline-flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-blue-800 bg-blue-50 border border-blue-200 px-3 py-1 rounded-full">
            <Lock className="w-3.5 h-3.5" aria-hidden="true" />
            <span>Time-Locked Pharmacovigilance Replay</span>
          </div>
          <h1 className="text-3xl sm:text-4xl font-bold tracking-tight text-slate-950">
            Would our AI agents have caught this drug&apos;s side effect before the FDA did?
          </h1>
          <p className="text-base text-slate-700 leading-relaxed">
            Hindsight replays <GlossaryTip term="FAERS" /> history at any past quarter-end under a strict{" "}
            <GlossaryTip term="time lock" />, investigates candidate <GlossaryTip term="signal" label="signals" /> with a
            multi-agent safety team, verifies every claim with deterministic code, and scores itself against real FDA{" "}
            <GlossaryTip term="label change" label="label changes" />.
          </p>
          <div className="flex flex-wrap gap-3 pt-1">
            <Link
              href="/time-machine"
              className="inline-flex items-center gap-2 px-5 py-2.5 rounded-lg bg-blue-700 hover:bg-blue-800 text-white font-semibold text-sm shadow-sm"
            >
              <span>Open the Time Machine</span>
              <ArrowRight className="w-4 h-4" aria-hidden="true" />
            </Link>
            <Link
              href="/evaluation"
              className="inline-flex items-center gap-2 px-5 py-2.5 rounded-lg bg-white hover:bg-slate-100 text-slate-900 border border-slate-300 font-semibold text-sm"
            >
              <span>See the evaluation</span>
            </Link>
          </div>
        </div>

        {/* Arms Comparison Table above the fold (Lesson 1) */}
        <div className="lg:col-span-6 bg-white border border-slate-200 rounded-xl p-5 shadow-sm">
          <div className="flex items-center justify-between mb-3">
            <h2 className="text-sm font-bold text-slate-900">Evaluation Arms Comparison (Protocol K = 10)</h2>
            <Link href="/evaluation" className="text-xs font-semibold text-blue-700 hover:underline">
              Full metrics &amp; CIs →
            </Link>
          </div>
          {isLoading ? (
            <p className="text-sm text-slate-600 py-6">Loading evaluation arms from results/manifest.json...</p>
          ) : error ? (
            <p className="text-sm text-amber-800 bg-amber-50 border border-amber-200 rounded p-3">
              Backend evaluation manifest unavailable yet. Start the API or run <code>make eval</code>.
            </p>
          ) : arms.length === 0 ? (
            <div className="text-sm text-slate-700 bg-slate-50 border border-slate-200 rounded-lg p-4 space-y-2">
              <p className="font-semibold text-slate-900">No evaluation results published yet.</p>
              <p className="text-xs text-slate-600">
                Arms <code>B0 (PRR)</code>, <code>B1 (IC025)</code>, <code>B2 (single LLM)</code>,{" "}
                <code>B3 (full Hindsight)</code>, <code>A1/A2 (ablations)</code>, <code>P (placebo)</code>, and{" "}
                <code>M (masked names)</code> appear here automatically once <code>make eval</code> writes{" "}
                <code>results/manifest.json</code>. Zero fabricated numbers are ever displayed.
              </p>
            </div>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-xs text-left">
                <thead className="border-b border-slate-200 text-slate-700">
                  <tr>
                    <th className="py-2 pr-2 font-semibold">Arm</th>
                    <th className="py-2 pr-2 font-semibold">Sensitivity (95% CI)</th>
                    <th className="py-2 pr-2 font-semibold">Lead Time</th>
                    <th className="py-2 font-semibold">Precision@K (LB)</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {arms.map((m) => (
                    <tr key={m.arm} className="hover:bg-slate-50">
                      <td className="py-2 pr-2 font-bold text-slate-900">{m.arm}</td>
                      <td className="py-2 pr-2">
                        {m.sensitivity.toFixed(3)} ({m.sensitivity_ci[0].toFixed(3)}–{m.sensitivity_ci[1].toFixed(3)})
                      </td>
                      <td className="py-2 pr-2">{m.lead_time_median_days.toFixed(1)}d</td>
                      <td className="py-2">{m.precision_at_k_lower_bound.toFixed(3)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </section>

      {/* Three Guarantees */}
      <section aria-label="Three guarantees" className="grid grid-cols-1 md:grid-cols-3 gap-4">
        <div className="bg-white border border-slate-200 rounded-xl p-5 shadow-sm">
          <div className="flex items-center gap-2 font-bold text-slate-900 mb-2">
            <Lock className="w-4 h-4 text-blue-700" aria-hidden="true" />
            <span>1. Time-locked</span>
          </div>
          <p className="text-sm text-slate-700">
            Every tool call carries an <code>as_of</code> date. The gateway refuses any FAERS version, PubMed record (
            <code>edat &gt; T</code>), or DailyMed label dated after it, logging every drop.
          </p>
        </div>
        <div className="bg-white border border-slate-200 rounded-xl p-5 shadow-sm">
          <div className="flex items-center gap-2 font-bold text-slate-900 mb-2">
            <FileCheck2 className="w-4 h-4 text-emerald-700" aria-hidden="true" />
            <span>2. Evidence-locked</span>
          </div>
          <p className="text-sm text-slate-700">
            Numbers come strictly from deterministic code. Every claim cites a SHA-256{" "}
            <GlossaryTip term="evidence ID" /> and verbatim quote checked mechanically by the{" "}
            <GlossaryTip term="Verifier" />.
          </p>
        </div>
        <div className="bg-white border border-slate-200 rounded-xl p-5 shadow-sm">
          <div className="flex items-center gap-2 font-bold text-slate-900 mb-2">
            <Microscope className="w-4 h-4 text-indigo-700" aria-hidden="true" />
            <span>3. Leak-tested</span>
          </div>
          <p className="text-sm text-slate-700">
            Evaluated with a zero-context <GlossaryTip term="leak probe" />, masked drug names (<code>Drug-&lt;id&gt;</code>
            ), shuffled-evidence placebo, and a post-cutoff cohort.
          </p>
        </div>
      </section>

      {/* Hindsight in One Picture */}
      <HindsightDiagram />

      {/* Judge Paths (1-, 5-, 15-minute guides per Lesson 4) */}
      <section aria-label="Judge quickstart paths" className="bg-white border border-slate-200 rounded-xl p-5 shadow-sm">
        <div className="flex items-center justify-between mb-4">
          <h2 className="text-base font-bold text-slate-900 flex items-center gap-2">
            <Clock className="w-4 h-4 text-blue-700" aria-hidden="true" />
            <span>For Judges: 1-, 5-, and 15-Minute Paths (No API Key Required)</span>
          </h2>
          <span className="text-xs text-slate-600">See JUDGES.md</span>
        </div>
        <div className="grid grid-cols-1 md:grid-cols-3 gap-4 text-sm">
          <Link href="/time-machine" className="block border border-slate-200 hover:border-blue-400 rounded-lg p-4 bg-slate-50">
            <span className="text-xs font-bold text-blue-700 uppercase">1 Minute</span>
            <p className="font-semibold text-slate-900 mt-1">Explore the Time Machine</p>
            <p className="text-xs text-slate-700 mt-1">
              Pick a cohort drug, drag the quarter-end slider, inspect decision chips and stats sparklines, then toggle Reveal the Future.
            </p>
          </Link>
          <Link href="/dossiers" className="block border border-slate-200 hover:border-blue-400 rounded-lg p-4 bg-slate-50">
            <span className="text-xs font-bold text-blue-700 uppercase">5 Minutes</span>
            <p className="font-semibold text-slate-900 mt-1">Inspect a Dossier &amp; Bundle</p>
            <p className="text-xs text-slate-700 mt-1">
              Read Skeptic vs Advocate rebuttals, inspect the Agent Trace and Time-Lock Receipt, and download a verifiable zip bundle.
            </p>
          </Link>
          <Link href="/architecture" className="block border border-slate-200 hover:border-blue-400 rounded-lg p-4 bg-slate-50">
            <span className="text-xs font-bold text-blue-700 uppercase">15 Minutes</span>
            <p className="font-semibold text-slate-900 mt-1">Reproduce &amp; Kill-Resume</p>
            <p className="text-xs text-slate-700 mt-1">
              Run <code>make demo</code>, <code>make demo-kill</code> (SIGKILL worker mid-step resume), and <code>make verify-bundle</code> offline.
            </p>
          </Link>
        </div>
      </section>

      {/* Ten Curated Case Files (Lesson 4) */}
      <section aria-label="Curated case files" className="bg-white border border-slate-200 rounded-xl p-5 shadow-sm">
        <div className="flex items-center justify-between mb-3">
          <h2 className="text-base font-bold text-slate-900 flex items-center gap-2">
            <ShieldAlert className="w-4 h-4 text-amber-700" aria-hidden="true" />
            <span>Ten Curated Real Case Files</span>
          </h2>
          <span className="text-xs text-slate-600">Selected from verified test-set outputs only</span>
        </div>
        {curated.length > 0 ? (
          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-5 gap-3">
            {curated.map((c) => (
              <Link
                key={c.dossier_id}
                href={`/dossiers/${encodeURIComponent(c.dossier_id)}`}
                className="border border-slate-200 hover:border-blue-400 rounded-lg p-3 bg-slate-50 text-xs"
              >
                <span className="font-bold text-blue-800 block">{c.category}</span>
                <span className="font-semibold text-slate-900 block mt-1">{c.title}</span>
                <span className="text-slate-600 block mt-1">{c.summary}</span>
              </Link>
            ))}
          </div>
        ) : (
          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3">
            {CURATED_SLOTS.map((s) => (
              <div key={s.category} className="border border-dashed border-slate-300 rounded-lg p-3 bg-slate-50 text-xs">
                <span className="font-bold text-slate-900 block">{s.category}</span>
                <span className="text-slate-600 block mt-1">{s.desc}</span>
                <span className="inline-block mt-2 text-[11px] text-slate-500">Pending full test-set replay</span>
              </div>
            ))}
          </div>
        )}
      </section>
    </div>
  )
}
