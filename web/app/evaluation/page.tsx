"use client"

import React from "react"
import { useQuery } from "@tanstack/react-query"
import { Bar, BarChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts"
import { ShieldCheck } from "lucide-react"
import { AggregateFunnelResponse, apiFetch, EvalResponse } from "../../lib/api"
import { WhatThisDoesNotShow } from "../../components/WhatThisDoesNotShow"

export default function Evaluation() {
  const { data, isLoading, error } = useQuery<EvalResponse>({
    queryKey: ["eval-full"],
    queryFn: () => apiFetch<EvalResponse>("/eval/hindsight_v1"),
  })
  const { data: funnel } = useQuery<AggregateFunnelResponse>({
    queryKey: ["workload-funnel"],
    queryFn: () => apiFetch<AggregateFunnelResponse>("/funnel?limit=25"),
  })

  const arms = data?.arms ? Object.values(data.arms) : []
  const manifest = data?.manifest || {}
  const totalRejections = arms.reduce((acc, a) => acc + (a.verifier_rejections || 0), 0)
  const scalRuns = data?.scalability?.runs || []

  return (
    <div className="space-y-6">
      <div className="flex flex-col md:flex-row md:items-center md:justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-slate-950">Evaluation Harness</h1>
          <p className="text-sm text-slate-700">
            Pre-registered arms (B0, B1, B2, B3, A1, A2, P, M), 2,000-resample drug bootstrap 95% CIs, leak-probe splits, and scalability benchmarks.
          </p>
        </div>
        <div className="flex items-center gap-3">
          <div className="bg-emerald-50 border border-emerald-200 rounded-lg px-3 py-2 text-xs">
            <span className="flex items-center gap-1 font-bold text-emerald-900">
              <ShieldCheck className="w-4 h-4" />
              {arms.length > 0 ? `Verifier Rejections: ${totalRejections}` : "Verifier Rejections: see Pilot Results"}
            </span>
          </div>
          <div className="bg-slate-100 border border-slate-300 rounded-lg px-3 py-2 text-xs font-mono">
            Protocol commit: {String(manifest.protocol_commit || "unfrozen")}
          </div>
        </div>
      </div>

      {isLoading ? (
        <p className="text-sm text-slate-600">Loading evaluation metrics...</p>
      ) : error ? (
        <p className="text-sm text-red-800 bg-red-50 border border-red-200 rounded-lg p-4">
          Unable to load evaluation metrics from API.
        </p>
      ) : (
        <>
          {/* Arms Comparison */}
          <div className="bg-white border border-slate-200 rounded-xl p-5 shadow-sm space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="text-base font-bold text-slate-900">Arms Comparison Table (Sensitivity, Lead Time, Precision@K Lower Bound)</h2>
              <WhatThisDoesNotShow
                metricName="Arms Sensitivity & Precision@K Lower Bound"
                shows="Sensitivity before FDA label-change date D at fixed budget K=10, median lead time (days), and lower-bound precision@K."
                doesNotShow="Causality, clinical severity, or true false-positive rate (unlabeled signals may still be genuine risks)."
                biases="Spontaneous FAERS reporting biases (stimulated reporting, Weber effect) and SrLC reference-set incompleteness."
              />
            </div>
            {arms.length === 0 ? (
              <p className="text-sm text-slate-600">
                No arms computed yet. Run <code>make eval</code> after preparing data.
              </p>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full text-xs text-left">
                  <thead className="border-b border-slate-200 text-slate-700">
                    <tr>
                      <th className="py-2 pr-3">Arm</th>
                      <th className="py-2 pr-3">Sensitivity (95% CI)</th>
                      <th className="py-2 pr-3">Lead Time Median (IQR)</th>
                      <th className="py-2 pr-3">Precision@K (Lower Bound)</th>
                      <th className="py-2 pr-3">Cost / Dossier</th>
                      <th className="py-2 pr-3">Latency / Replay</th>
                      <th className="py-2">Verifier Rejections</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {arms.map((m) => (
                      <tr key={m.arm}>
                        <td className="py-2 pr-3 font-bold">{m.arm}</td>
                        <td className="py-2 pr-3">
                          {m.sensitivity.toFixed(3)} ({m.sensitivity_ci[0].toFixed(3)}–{m.sensitivity_ci[1].toFixed(3)})
                        </td>
                        <td className="py-2 pr-3">
                          {m.lead_time_median_days.toFixed(1)}d ({m.lead_time_iqr_days[0].toFixed(1)}–{m.lead_time_iqr_days[1].toFixed(1)})
                        </td>
                        <td className="py-2 pr-3">{m.precision_at_k_lower_bound.toFixed(3)}</td>
                        <td className="py-2 pr-3">${m.cost_per_dossier_usd.toFixed(4)}</td>
                        <td className="py-2 pr-3">{m.latency_per_replay_s.toFixed(2)}s</td>
                        <td className="py-2">{m.verifier_rejections}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>

          {/* Lead Time Chart */}
          <div className="bg-white border border-slate-200 rounded-xl p-5 shadow-sm space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="text-base font-bold text-slate-900">Lead Time Distribution Across Arms (Days Before Label Change)</h2>
              <WhatThisDoesNotShow
                metricName="Lead Time (D - first flag date)"
                shows="Median days before FDA SrLC label change D that each arm first flagged the signal."
                doesNotShow="Does not include missed positives (false negatives) and quantizes dates to quarterly intervals."
                biases="Conditioned on detected positives only."
              />
            </div>
            {arms.length === 0 ? (
              <p className="text-xs text-slate-600">Pending evaluation run.</p>
            ) : (
              <div className="h-56 w-full">
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart data={arms}>
                    <XAxis dataKey="arm" tick={{ fontSize: 11 }} />
                    <YAxis tick={{ fontSize: 11 }} />
                    <Tooltip />
                    <Bar dataKey="lead_time_median_days" fill="#1d4ed8" radius={[4, 4, 0, 0]} />
                  </BarChart>
                </ResponsiveContainer>
              </div>
            )}
          </div>

          {/* Workload Funnel */}
          <div className="bg-white border border-slate-200 rounded-xl p-5 shadow-sm space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="text-base font-bold text-slate-900">Workload Funnel (Stored Runs)</h2>
              <span className="text-[11px] font-mono text-slate-600">
                Runs counted: {funnel?.run_count ?? 0} · sum invariant:{" "}
                {funnel?.invariant_ok ? "OK" : "CHECK"}
              </span>
            </div>
            <p className="text-xs text-slate-700">
              Every alert lands in exactly one bucket totaling <strong>{funnel?.alerts_found ?? 0}</strong>.{" "}
              Work saved counts <strong>only</strong> already-labeled + dismissed ({funnel?.work_saved_count ?? 0});{" "}
              failed and budget-capped items are never counted as work saved.
            </p>
            {funnel && funnel.run_count > 0 ? (
              <>
                <div className="grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-7 gap-2 text-xs">
                  {[
                    ["Alerts Found", funnel.alerts_found, "bg-slate-100"],
                    ["Already Labeled", funnel.already_labeled, "bg-emerald-50"],
                    ["Dismissed", funnel.dismissed, "bg-emerald-50"],
                    ["Monitored", funnel.monitored, "bg-blue-50"],
                    ["Sent to Human", funnel.sent_to_human, "bg-indigo-50"],
                    ["Failed", funnel.failed, "bg-rose-50"],
                    ["Not Reviewed (Cap)", funnel.not_reviewed_budget_cap, "bg-amber-50"],
                  ].map(([lbl, val, cls]) => (
                    <div key={String(lbl)} className={`${String(cls)} border border-slate-200 rounded-lg p-2.5`}>
                      <div className="text-[11px] text-slate-600">{String(lbl)}</div>
                      <div className="text-lg font-bold text-slate-950">{String(val)}</div>
                    </div>
                  ))}
                </div>
                {Object.keys(funnel.dismissed_by_reason || {}).length > 0 && (
                  <p className="text-xs text-slate-700">
                    Dismissed by reason:{" "}
                    {Object.entries(funnel.dismissed_by_reason)
                      .map(([k, v]) => `${k}=${v}`)
                      .join(", ")}
                  </p>
                )}
                <div className="text-[11px] font-mono text-slate-600 break-all">
                  Run IDs: {funnel.run_ids.join(", ")}
                </div>
              </>
            ) : (
              <p className="text-xs text-slate-600">No stored runs found yet.</p>
            )}
          </div>

          {/* Scalability Benchmark */}
          <div className="bg-white border border-slate-200 rounded-xl p-5 shadow-sm space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="text-base font-bold text-slate-900">Worker Scalability Benchmark (1 / 2 / 4 / 8 Workers)</h2>
              <WhatThisDoesNotShow
                metricName="Worker Scalability Benchmark"
                shows="Throughput, p50/p95 latency, cache hit rate, and induced failure resume counts under controlled replay concurrency."
                doesNotShow="Upstream provider API rate-limit variability when running uncached live completions."
                biases="Cached LLM responses accelerate cache-hit runs relative to cold-cache runs."
              />
            </div>
            {scalRuns.length === 0 ? (
              <p className="text-xs text-slate-600">Run <code>make benchmark</code> to populate 1/2/4/8 worker throughput results.</p>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full text-xs text-left">
                  <thead className="border-b border-slate-200">
                    <tr>
                      <th className="py-2 pr-3">Workers</th>
                      <th className="py-2 pr-3">Throughput (dossiers/s)</th>
                      <th className="py-2 pr-3">p50 Latency</th>
                      <th className="py-2 pr-3">p95 Latency</th>
                      <th className="py-2 pr-3">Cache Hit Rate</th>
                      <th className="py-2">Resumed After Kill</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {scalRuns.map((r, i) => (
                      <tr key={i}>
                        <td className="py-2 pr-3 font-bold">{String(r.workers)}</td>
                        <td className="py-2 pr-3">{String(r.throughput_dps)}</td>
                        <td className="py-2 pr-3">{String(r.p50_ms)} ms</td>
                        <td className="py-2 pr-3">{String(r.p95_ms)} ms</td>
                        <td className="py-2 pr-3">{(Number(r.cache_hit_rate || 0) * 100).toFixed(1)}%</td>
                        <td className="py-2">{String(r.resumed_runs)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </>
      )}
    </div>
  )
}
