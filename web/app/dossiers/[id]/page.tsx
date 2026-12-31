"use client"

import React, { useState } from "react"
import Link from "next/link"
import { useParams } from "next/navigation"
import { useQuery } from "@tanstack/react-query"
import { Bar, BarChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts"
import { Download, ExternalLink, Lock, ShieldCheck } from "lucide-react"
import { apiFetch, bundleDownloadUrl, DossierItem, signalRecordDownloadUrl } from "../../../lib/api"

export default function DossierDetail() {
  const params = useParams<{ id: string }>()
  const id = params?.id || ""

  const { data: dossier, isLoading, error } = useQuery<DossierItem>({
    queryKey: ["dossier", id],
    queryFn: () => apiFetch<DossierItem>(`/dossiers/${encodeURIComponent(id)}`),
    enabled: Boolean(id),
  })
  const { data: decisionsData, refetch: refetchDecisions } = useQuery<{
    decisions: Array<{
      id: number
      reviewer_id: string
      agree_or_override: string
      final_decision: string
      rationale: string
      created_at: string
      supersedes_id: number | null
    }>
  }>({
    queryKey: ["dossier-decisions", id],
    queryFn: () => apiFetch(`/dossiers/${encodeURIComponent(id)}/decisions`),
    enabled: Boolean(id),
  })
  const [revToken, setRevToken] = useState("")
  const [agreeOrOverride, setAgreeOrOverride] = useState<"agree" | "override">("agree")
  const [overrideDec, setOverrideDec] = useState("MONITOR")
  const [rationale, setRationale] = useState("")
  const [decMsg, setDecMsg] = useState("")

  const aiDecision = String(dossier?.decision || "").toUpperCase()
  const agreesWithAi =
    agreeOrOverride === "agree" && ["INVESTIGATE", "MONITOR", "DISMISS", "NEEDS_HUMAN"].includes(aiDecision)
  const finalDec = agreesWithAi ? aiDecision : overrideDec

  async function submitDecision(e: React.FormEvent) {
    e.preventDefault()
    setDecMsg("")
    const apiBase = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000"
    const res = await fetch(`${apiBase}/dossiers/${encodeURIComponent(id)}/decisions`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Reviewer-Token": revToken },
      body: JSON.stringify({
        agree_or_override: agreeOrOverride,
        final_decision: finalDec,
        rationale,
      }),
    })
    if (!res.ok) {
      setDecMsg(`Error ${res.status}: ${await res.text()}`)
      return
    }
    setRationale("")
    setDecMsg("Decision appended (immutable audit row saved).")
    await refetchDecisions()
  }

  if (isLoading) return <p className="text-sm text-slate-600">Loading dossier {id}...</p>
  if (error || !dossier) {
    return (
      <div className="bg-white border border-red-200 rounded-xl p-6 text-sm text-red-800 space-y-2">
        <p>Dossier {id} was not found or could not be loaded.</p>
        <Link href="/dossiers" className="text-blue-700 font-semibold hover:underline">
          ← Back to dossiers
        </Link>
      </div>
    )
  }

  const stats = (dossier.stats || {}) as Record<string, unknown>
  const counts = (stats.counts || {}) as Record<string, number>
  const features = (dossier.features || {}) as Record<string, unknown>
  const label = (dossier.label || {}) as Record<string, unknown>
  const literature = (dossier.literature || {}) as Record<string, unknown>
  const litEvidence = (literature.evidence || []) as Array<Record<string, string>>
  const skeptic = (dossier.skeptic || {}) as Record<string, unknown>
  const objections = (skeptic.objections || []) as Array<Record<string, unknown>>
  const advocate = (dossier.advocate || {}) as Record<string, unknown>
  const rebuttals = (advocate.rebuttals || []) as Array<Record<string, unknown>>
  const judge = (dossier.judge || {}) as Record<string, unknown>
  const reasons = (judge.reasons || []) as Array<Record<string, unknown>>
  const verifier = (dossier.verifier_summary || {}) as Record<string, unknown>
  const tlr = (dossier.time_lock_receipt || {}) as Record<string, unknown>

  const fmt = (v: unknown) => (typeof v === "number" ? v.toFixed(3) : "—")

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="bg-white border border-slate-200 rounded-xl p-6 shadow-sm flex flex-col md:flex-row md:items-center md:justify-between gap-4">
        <div>
          <span className="text-xs font-mono text-slate-600">
            Dossier {dossier.dossier_id} · as_of {dossier.as_of}
          </span>
          <h1 className="text-2xl font-bold text-slate-950 mt-1">
            {dossier.drug} + <span className="capitalize">{dossier.event}</span>
          </h1>
          <div className="flex flex-wrap items-center gap-2 mt-2">
            <span className="text-xs font-bold px-3 py-1 rounded-full bg-blue-100 text-blue-900">
              Judge: {dossier.decision} ({dossier.confidence})
            </span>
            <Link
              href={`/agent-trace?run_id=${encodeURIComponent(dossier.run_id)}`}
              className="text-xs font-semibold text-blue-700 hover:underline"
            >
              Inspect Agent Trace →
            </Link>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <a
            href={signalRecordDownloadUrl(dossier.dossier_id, "md")}
            className="inline-flex items-center gap-1.5 px-3 py-2.5 rounded-lg border border-slate-300 bg-white hover:bg-slate-50 text-slate-900 text-xs font-semibold"
          >
            <Download className="w-3.5 h-3.5" aria-hidden="true" />
            <span>Signal Record (.md)</span>
          </a>
          <a
            href={signalRecordDownloadUrl(dossier.dossier_id, "json")}
            className="inline-flex items-center gap-1.5 px-3 py-2.5 rounded-lg border border-slate-300 bg-white hover:bg-slate-50 text-slate-900 text-xs font-semibold"
          >
            <Download className="w-3.5 h-3.5" aria-hidden="true" />
            <span>Signal Record (.json)</span>
          </a>
          <a
            href={bundleDownloadUrl(dossier.dossier_id)}
            className="inline-flex items-center gap-2 px-4 py-2.5 rounded-lg bg-slate-900 hover:bg-slate-800 text-white text-sm font-semibold"
          >
            <Download className="w-4 h-4" aria-hidden="true" />
            <span>Download evidence bundle (.zip)</span>
          </a>
        </div>
      </div>

      {/* Stats + Quarterly Count Chart */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <div className="bg-white border border-slate-200 rounded-xl p-5 shadow-sm">
          <h2 className="text-sm font-bold text-slate-900 mb-3">Disproportionality Statistics (Deterministic)</h2>
          <table className="w-full text-xs text-left">
            <tbody className="divide-y divide-slate-100">
              <tr>
                <td className="py-2 font-semibold">2×2 Counts</td>
                <td className="py-2 font-mono">
                  a={counts.a ?? "—"}, b={counts.b ?? "—"}, c={counts.c ?? "—"}, d={counts.d ?? "—"}, N={counts.n ?? "—"}
                </td>
              </tr>
              <tr>
                <td className="py-2 font-semibold">PRR (95% CI)</td>
                <td className="py-2 font-mono">
                  {fmt(stats.prr)} ({fmt(stats.prr_ci_lower)} – {fmt(stats.prr_ci_upper)})
                </td>
              </tr>
              <tr>
                <td className="py-2 font-semibold">ROR (95% CI)</td>
                <td className="py-2 font-mono">
                  {fmt(stats.ror)} ({fmt(stats.ror_ci_lower)} – {fmt(stats.ror_ci_upper)})
                </td>
              </tr>
              <tr>
                <td className="py-2 font-semibold">IC / IC025</td>
                <td className="py-2 font-mono">
                  {fmt(stats.ic)} / {fmt(stats.ic025)}
                </td>
              </tr>
              <tr>
                <td className="py-2 font-semibold">Chi-square (Yates)</td>
                <td className="py-2 font-mono">{fmt(stats.chi2)}</td>
              </tr>
            </tbody>
          </table>
        </div>

        <div className="bg-white border border-slate-200 rounded-xl p-5 shadow-sm">
          <h2 className="text-sm font-bold text-slate-900 mb-3">Quarterly Case Count Series (as of {dossier.as_of})</h2>
          {!dossier.quarterly_counts || dossier.quarterly_counts.length === 0 ? (
            <p className="text-xs text-slate-600 py-8">No quarterly count series recorded.</p>
          ) : (
            <div className="h-48 w-full">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={dossier.quarterly_counts}>
                  <XAxis dataKey="quarter" tick={{ fontSize: 10 }} />
                  <YAxis tick={{ fontSize: 10 }} />
                  <Tooltip />
                  <Bar dataKey="a" fill="#1d4ed8" radius={[4, 4, 0, 0]} />
                </BarChart>
              </ResponsiveContainer>
            </div>
          )}
        </div>
      </div>

      {/* Case Features & Label Status */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <div className="bg-white border border-slate-200 rounded-xl p-5 shadow-sm space-y-2 text-xs">
          <h2 className="text-sm font-bold text-slate-900">Deterministic Case Profile</h2>
          <p>
            Indication overlap: <strong>{typeof features.indication_overlap === "number" ? `${(features.indication_overlap * 100).toFixed(1)}%` : "0.0%"}</strong> · Duplicate clusters: <strong>{String(features.duplicate_clusters ?? 0)}</strong> · CUSUM spike:{" "}
            <strong>{features.spike_flag ? "YES" : "NO"}</strong> · Class SrLC prior to T:{" "}
            <strong>{features.class_srlc_exists ? "YES" : "NO"}</strong>
          </p>
          <p>Serious outcomes: <code>{JSON.stringify(features.serious_outcomes || {})}</code></p>
          <p>Reporter mix: <code>{JSON.stringify(features.reporter_type_mix || {})}</code></p>
          <p>Top co-suspects: <code>{JSON.stringify(features.top_co_suspects || [])}</code></p>
        </div>

        <div className="bg-white border border-slate-200 rounded-xl p-5 shadow-sm space-y-2 text-xs">
          <h2 className="text-sm font-bold text-slate-900">Label Status at T ({dossier.as_of})</h2>
          <p>
            Status: <strong className="text-slate-950">{String(label.status || "UNKNOWN")}</strong>{" "}
            {label.section ? `(${String(label.section)})` : ""}
          </p>
          {label.quote ? (
            <blockquote className="border-l-4 border-blue-600 pl-3 py-1 bg-slate-50 text-slate-800 italic">
              &ldquo;{String(label.quote)}&rdquo;
            </blockquote>
          ) : (
            <p className="text-slate-600">No verbatim label quote recorded.</p>
          )}
        </div>
      </div>

      {/* Literature */}
      <div className="bg-white border border-slate-200 rounded-xl p-5 shadow-sm space-y-3">
        <h2 className="text-sm font-bold text-slate-900">Literature Evidence (edat ≤ {dossier.as_of})</h2>
        <p className="text-xs text-slate-700">{String(literature.summary || "No summary.")}</p>
        {litEvidence.length > 0 && (
          <div className="space-y-2">
            {litEvidence.map((item, idx) => (
              <div key={idx} className="border border-slate-200 rounded-lg p-3 bg-slate-50 text-xs space-y-1">
                <div className="flex items-center justify-between">
                  <a
                    href={`https://pubmed.ncbi.nlm.nih.gov/${item.pmid}/`}
                    target="_blank"
                    rel="noreferrer"
                    className="font-bold text-blue-700 inline-flex items-center gap-1 hover:underline"
                  >
                    <span>PMID {item.pmid}</span>
                    <ExternalLink className="w-3 h-3" />
                  </a>
                  <span className="font-semibold uppercase text-slate-800">{item.classification}</span>
                </div>
                {item.quote && <p className="italic text-slate-700">&ldquo;{item.quote}&rdquo;</p>}
              </div>
            ))}
          </div>
        )}
      </div>

      {/* Binding Predictions & Verdict Enforcement */}
      <div className="bg-white border border-slate-200 rounded-xl p-5 shadow-sm space-y-3 text-xs">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-sm font-bold text-slate-900">
            Binding Predictions &amp; Verdict Enforcement
          </h2>
          <div className="flex flex-wrap gap-2 font-mono">
            <span className="px-2 py-0.5 rounded bg-slate-100 text-slate-800 border border-slate-200">
              Raw: <strong>{String(dossier.verdict_raw || judge.verdict_raw || dossier.decision)}</strong>
            </span>
            <span className="px-2 py-0.5 rounded bg-blue-50 text-blue-900 border border-blue-200">
              Enforced:{" "}
              <strong>{String(dossier.verdict_enforced || judge.verdict_enforced || dossier.decision)}</strong>
            </span>
            {Boolean(dossier.override_attempt || judge.override_attempt) && (
              <span className="px-2 py-0.5 rounded bg-amber-100 text-amber-900 border border-amber-300 font-bold">
                OVERRIDE_ATTEMPT (cap: {String(dossier.enforced_cap || judge.enforced_cap || "MONITOR")})
              </span>
            )}
          </div>
        </div>
        {!dossier.commitments || dossier.commitments.length === 0 ? (
          <p className="text-slate-600">No locked pre-test commitments recorded for this dossier.</p>
        ) : (
          <div className="space-y-2">
            {dossier.commitments.map((ce, idx) => {
              const c = (ce.commitment || {}) as Record<string, unknown>
              const tr = (ce.test_result || {}) as Record<string, unknown>
              const st = String(ce.status || "NOT_EVALUABLE").toUpperCase()
              const cls =
                st === "FAILED"
                  ? "border-rose-300 bg-rose-50"
                  : st === "SURVIVED"
                    ? "border-emerald-300 bg-emerald-50"
                    : "border-slate-200 bg-slate-50"
              return (
                <div key={idx} className={`border rounded-lg p-3 space-y-1 ${cls}`}>
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-bold">
                      {String(c.test_name || "test")}: if {String(c.field)} {String(c.op)}{" "}
                      {String(c.value)} → cap {String(c.cap || "MONITOR")}
                    </span>
                    <span className="font-mono font-bold">{st}</span>
                  </div>
                  <div className="font-mono text-[11px] text-slate-700 break-all">
                    locked_at={String(ce.locked_at || "—")} · sha256=
                    {String(ce.commitment_sha256 || "—")}
                  </div>
                  <div className="text-slate-800">
                    Test result: <strong>{String(tr.status || "—")}</strong> · observed=
                    <code>{JSON.stringify(ce.observed ?? null)}</code> · {String(ce.reason || "")}
                  </div>
                </div>
              )
            })}
          </div>
        )}
      </div>

      {/* Human Decision (Append-Only) */}
      <div className="bg-white border border-slate-200 rounded-xl p-5 shadow-sm space-y-3 text-xs">
        <h2 className="text-sm font-bold text-slate-900">Human Decision (Append-Only Audit Log)</h2>
        <form onSubmit={submitDecision} className="grid grid-cols-1 md:grid-cols-4 gap-2 items-end">
          <label className="space-y-1">
            <span className="font-semibold">Reviewer token</span>
            <input
              type="password"
              value={revToken}
              onChange={(e) => setRevToken(e.target.value)}
              placeholder="X-Reviewer-Token"
              className="w-full border border-slate-300 rounded px-2 py-1.5"
            />
          </label>
          <label className="space-y-1">
            <span className="font-semibold">Action</span>
            <select
              value={agreeOrOverride}
              onChange={(e) => setAgreeOrOverride(e.target.value as "agree" | "override")}
              className="w-full border border-slate-300 rounded px-2 py-1.5 bg-white"
            >
              <option value="agree">Agree with AI</option>
              <option value="override">Override AI</option>
            </select>
          </label>
          <label className="space-y-1">
            <span className="font-semibold">Final decision</span>
            <select
              value={finalDec}
              onChange={(e) => setOverrideDec(e.target.value)}
              className="w-full border border-slate-300 rounded px-2 py-1.5 bg-white"
            >
              <option value="INVESTIGATE">INVESTIGATE</option>
              <option value="MONITOR">MONITOR</option>
              <option value="DISMISS">DISMISS</option>
              <option value="NEEDS_HUMAN">NEEDS_HUMAN</option>
            </select>
          </label>
          <button
            type="submit"
            className="px-3 py-1.5 rounded bg-slate-900 text-white font-semibold"
          >
            Record decision
          </button>
          <label className="md:col-span-4 space-y-1">
            <span className="font-semibold">Rationale (required)</span>
            <input
              type="text"
              value={rationale}
              onChange={(e) => setRationale(e.target.value)}
              placeholder="Clinical rationale for agreeing or overriding..."
              className="w-full border border-slate-300 rounded px-2 py-1.5"
            />
          </label>
        </form>
        {decMsg && <p className="text-blue-900 bg-blue-50 border border-blue-200 rounded p-2">{decMsg}</p>}
        {(decisionsData?.decisions || []).length === 0 ? (
          <p className="text-slate-600">DRAFT, not reviewed — no human decision recorded yet.</p>
        ) : (
          <ul className="divide-y divide-slate-100">
            {(decisionsData?.decisions || []).map((row) => (
              <li key={row.id} className="py-2">
                <strong>#{row.id} {row.final_decision}</strong> ({row.agree_or_override}) by{" "}
                <code>{row.reviewer_id}</code> at <span className="font-mono">{row.created_at}</span>
                {row.supersedes_id ? ` · supersedes #${row.supersedes_id}` : ""} — {row.rationale}
              </li>
            ))}
          </ul>
        )}
      </div>

      {/* Skeptic vs Advocate side by side */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <div className="bg-white border border-slate-200 rounded-xl p-5 shadow-sm space-y-2">
          <h2 className="text-sm font-bold text-rose-900">Skeptic Objections</h2>
          {objections.length === 0 ? (
            <p className="text-xs text-slate-600">No objections raised.</p>
          ) : (
            objections.map((o, idx) => (
              <div key={idx} className="border border-rose-200 bg-rose-50 rounded-lg p-3 text-xs">
                <span className="font-bold">{String(o.type)}</span> (severity {String(o.severity)}):{" "}
                {String(o.description)}
              </div>
            ))
          )}
        </div>
        <div className="bg-white border border-slate-200 rounded-xl p-5 shadow-sm space-y-2">
          <h2 className="text-sm font-bold text-emerald-900">Advocate Rebuttals</h2>
          {rebuttals.length === 0 ? (
            <p className="text-xs text-slate-600">{String(advocate.overall_assessment || "No rebuttals needed.")}</p>
          ) : (
            rebuttals.map((r, idx) => (
              <div key={idx} className="border border-emerald-200 bg-emerald-50 rounded-lg p-3 text-xs">
                <span className="font-bold">{String(r.objection_type)}</span>: {String(r.rebuttal)}
              </div>
            ))
          )}
        </div>
      </div>

      {/* Judge Reasons, Verifier Summary, Time-Lock Receipt */}
      <div className="grid grid-cols-1 md:grid-cols-3 gap-4 text-xs">
        <div className="bg-white border border-slate-200 rounded-xl p-5 shadow-sm space-y-2">
          <h2 className="text-sm font-bold text-slate-900">Judge Decision</h2>
          <p className="font-bold">
            {String(judge.decision || dossier.decision)} ({String(judge.confidence || dossier.confidence)})
          </p>
          <ul className="list-disc pl-4 space-y-1 text-slate-700">
            {reasons.map((r, i) => (
              <li key={i}>{String(r.reason)}</li>
            ))}
          </ul>
        </div>
        <div className="bg-white border border-slate-200 rounded-xl p-5 shadow-sm space-y-2">
          <h2 className="text-sm font-bold text-slate-900 flex items-center gap-1.5">
            <ShieldCheck className="w-4 h-4 text-emerald-700" />
            <span>Verifier Summary</span>
          </h2>
          <p>Claims checked: <strong>{String(verifier.total_checked ?? 0)}</strong></p>
          <p>Claims rejected &amp; dropped: <strong>{String(verifier.rejection_count ?? 0)}</strong></p>
        </div>
        <div className="bg-white border border-slate-200 rounded-xl p-5 shadow-sm space-y-2">
          <h2 className="text-sm font-bold text-slate-900 flex items-center gap-1.5">
            <Lock className="w-4 h-4 text-blue-700" />
            <span>Time-Lock Receipt</span>
          </h2>
          <p>Gateway calls: <strong>{String(tlr.gateway_calls ?? 0)}</strong></p>
          <p>Items dropped (future-dated or filtered): <strong>{String(tlr.dropped_future ?? 0)}</strong></p>
          {Array.isArray(tlr.reasons) && tlr.reasons.length > 0 && <p>Reasons: {tlr.reasons.map(String).join("; ")}</p>}
        </div>
      </div>
    </div>
  )
}
