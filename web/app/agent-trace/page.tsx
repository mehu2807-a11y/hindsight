"use client"

import React, { Suspense, useState } from "react"
import { useSearchParams } from "next/navigation"
import { useQuery } from "@tanstack/react-query"
import { apiFetch, AuditEntry, TraceStep } from "../../lib/api"

function AgentTraceInner() {
  const searchParams = useSearchParams()
  const [runIdInput, setRunIdInput] = useState<string | null>(null)
  const runId = runIdInput ?? searchParams.get("run_id") ?? ""
  const setRunId = (v: string) => setRunIdInput(v)
  const [activeTab, setActiveTab] = useState<"timeline" | "audit">("timeline")
  const [selectedStep, setSelectedStep] = useState<TraceStep | null>(null)

  const { data: traceData, isLoading: loadingTrace } = useQuery<{ run_id: string; steps: TraceStep[] }>({
    queryKey: ["trace", runId],
    queryFn: () => apiFetch(`/runs/${encodeURIComponent(runId)}/trace`),
    enabled: Boolean(runId.trim()),
  })

  const { data: auditData, isLoading: loadingAudit } = useQuery<{ run_id: string; audit: AuditEntry[] }>({
    queryKey: ["audit", runId],
    queryFn: () => apiFetch(`/audit/${encodeURIComponent(runId)}`),
    enabled: Boolean(runId.trim()) && activeTab === "audit",
  })

  const steps = traceData?.steps ?? []
  const maxTiming = Math.max(1, ...steps.map((s) => s.timing_ms || 1))

  return (
    <div className="space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-slate-950">Agent Trace &amp; Gateway Audit Log</h1>
          <p className="text-sm text-slate-700">
            Gantt-style step timeline with status, retries, cache hits, tokens, cost, latency, Verifier results, and Time-Lock Gateway audit entries.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <input
            type="text"
            value={runId}
            onChange={(e) => setRunId(e.target.value)}
            placeholder="Enter run_id..."
            aria-label="Run ID"
            className="border border-slate-300 rounded-lg px-3 py-2 text-sm bg-white font-mono w-64"
          />
        </div>
      </div>

      <div className="flex gap-2 border-b border-slate-200">
        <button
          type="button"
          onClick={() => setActiveTab("timeline")}
          className={`px-4 py-2 text-sm font-semibold border-b-2 ${
            activeTab === "timeline" ? "border-blue-700 text-blue-800" : "border-transparent text-slate-600"
          }`}
        >
          Step Timeline ({steps.length})
        </button>
        <button
          type="button"
          onClick={() => setActiveTab("audit")}
          className={`px-4 py-2 text-sm font-semibold border-b-2 ${
            activeTab === "audit" ? "border-blue-700 text-blue-800" : "border-transparent text-slate-600"
          }`}
        >
          Time-Lock Audit Log
        </button>
      </div>

      {!runId.trim() ? (
        <div className="bg-white border border-slate-200 rounded-xl p-6 text-sm text-slate-700">
          Enter a <code>run_id</code> (or click &ldquo;Inspect Agent Trace&rdquo; from any dossier) to view its durable step journal and gateway audit log.
        </div>
      ) : activeTab === "timeline" ? (
        loadingTrace ? (
          <p className="text-sm text-slate-600">Loading step trace...</p>
        ) : (
          <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
            <div className="lg:col-span-7 bg-white border border-slate-200 rounded-xl p-5 shadow-sm space-y-2">
              {steps.length === 0 ? (
                <p className="text-xs text-slate-600">No steps found for run {runId}.</p>
              ) : (
                steps.map((s) => {
                  const pct = Math.max(8, Math.round(((s.timing_ms || 1) / maxTiming) * 100))
                  return (
                    <button
                      key={s.id}
                      type="button"
                      onClick={() => setSelectedStep(s)}
                      className={`w-full text-left border rounded-lg p-3 transition ${
                        selectedStep?.id === s.id ? "border-blue-600 bg-blue-50" : "border-slate-200 hover:bg-slate-50"
                      }`}
                    >
                      <div className="flex items-center justify-between text-xs mb-1.5">
                        <span className="font-bold text-slate-900">{s.step_name}</span>
                        <div className="flex items-center gap-2">
                          {s.cache_hit && (
                            <span className="px-1.5 py-0.5 rounded bg-emerald-100 text-emerald-900 font-semibold">
                              cache hit
                            </span>
                          )}
                          <span className="font-mono text-slate-600">
                            attempt {s.attempt} · {s.tokens} tok · ${s.cost_usd.toFixed(4)} · {s.timing_ms}ms
                          </span>
                        </div>
                      </div>
                      <div className="w-full h-2 bg-slate-100 rounded overflow-hidden">
                        <div
                          className={`h-full ${s.verifier_passed ? "bg-blue-600" : "bg-amber-600"}`}
                          style={{ width: `${pct}%` }}
                        />
                      </div>
                    </button>
                  )
                })
              )}
            </div>

            <div className="lg:col-span-5 bg-white border border-slate-200 rounded-xl p-5 shadow-sm">
              <h2 className="text-sm font-bold text-slate-900 mb-3">Step Payload Inspector</h2>
              {!selectedStep ? (
                <p className="text-xs text-slate-600">Click any step on the left to inspect its validated JSON output and verifier status.</p>
              ) : (
                <div className="space-y-3 text-xs">
                  <div className="font-mono text-slate-700">
                    <div>input_hash: {selectedStep.input_hash}</div>
                    <div>model_id: {selectedStep.model_id || "deterministic"}</div>
                    <div>verifier_passed: {String(selectedStep.verifier_passed)}</div>
                  </div>
                  <pre className="bg-slate-950 text-slate-100 p-3 rounded-lg overflow-auto max-h-96 text-[11px]">
                    {JSON.stringify(selectedStep.output, null, 2)}
                  </pre>
                </div>
              )}
            </div>
          </div>
        )
      ) : loadingAudit ? (
        <p className="text-sm text-slate-600">Loading audit log...</p>
      ) : (
        <div className="bg-white border border-slate-200 rounded-xl p-5 shadow-sm overflow-x-auto">
          <table className="w-full text-xs text-left">
            <thead className="border-b border-slate-200">
              <tr>
                <th className="py-2 pr-3">Step</th>
                <th className="py-2 pr-3">Tool</th>
                <th className="py-2 pr-3">as_of</th>
                <th className="py-2 pr-3">Returned</th>
                <th className="py-2 pr-3">Dropped Future</th>
                <th className="py-2">Reason</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {(auditData?.audit ?? []).map((a, idx) => (
                <tr key={idx}>
                  <td className="py-2 pr-3 font-mono">{a.step}</td>
                  <td className="py-2 pr-3 font-semibold">{a.tool}</td>
                  <td className="py-2 pr-3 font-mono">{a.as_of}</td>
                  <td className="py-2 pr-3">{a.items_returned}</td>
                  <td className="py-2 pr-3 font-bold text-rose-800">{a.items_dropped}</td>
                  <td className="py-2 text-slate-600">{a.reason || "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  )
}

export default function AgentTrace() {
  return (
    <Suspense fallback={<p className="text-sm text-slate-600">Loading trace...</p>}>
      <AgentTraceInner />
    </Suspense>
  )
}
