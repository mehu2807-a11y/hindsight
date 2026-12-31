"use client"

import React from "react"
import { useQuery } from "@tanstack/react-query"
import { apiFetch, PilotResponse } from "../lib/api"

const DECISIONS = ["INVESTIGATE", "MONITOR", "DISMISS", "ALREADY_LABELED"] as const

const CHIP: Record<string, string> = {
  INVESTIGATE: "bg-red-100 text-red-900 border-red-300",
  MONITOR: "bg-amber-100 text-amber-900 border-amber-300",
  DISMISS: "bg-slate-100 text-slate-800 border-slate-300",
  ALREADY_LABELED: "bg-blue-100 text-blue-900 border-blue-300",
}

export function usePilot() {
  return useQuery<PilotResponse>({ queryKey: ["pilot"], queryFn: () => apiFetch<PilotResponse>("/pilot") })
}

export function DecisionChip({ decision }: { decision?: string }) {
  if (!decision) return <span className="text-slate-500">Not flagged</span>
  return (
    <span className={`inline-block whitespace-nowrap text-[11px] font-bold px-2 py-0.5 rounded-full border ${CHIP[decision] || CHIP.DISMISS}`}>
      {decision.replace("_", " ")}
    </span>
  )
}

function PilotState({ loading }: { loading: boolean }) {
  return (
    <p className="text-sm text-slate-700 py-4">
      {loading ? "Loading pilot results..." : "Pilot results are unavailable. Check that the API is running."}
    </p>
  )
}

export function PilotSummary() {
  const { data, isLoading } = usePilot()
  if (!data?.available) return <PilotState loading={isLoading} />
  return (
    <div className="space-y-3">
      <div className="overflow-x-auto">
        <table className="w-full text-xs text-left">
          <thead className="border-b border-slate-200 text-slate-700">
            <tr>
              <th className="py-2 pr-2 font-semibold">Setup</th>
              {DECISIONS.map((d) => (
                <th key={d} className="py-2 pr-2 font-semibold capitalize">
                  {d.replace("_", " ").toLowerCase()}
                </th>
              ))}
              <th className="py-2 pr-2 font-semibold">Claims rejected</th>
              <th className="py-2 font-semibold">Cost</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {data.arms.map((a) => (
              <tr key={a.arm}>
                <td className="py-2 pr-2">
                  <span className="font-bold text-slate-900">{a.arm}</span>
                  <span className="block text-slate-600">{a.label}</span>
                </td>
                {DECISIONS.map((d) => (
                  <td key={d} className="py-2 pr-2">
                    {a.decisions[d] ?? 0}
                  </td>
                ))}
                <td className="py-2 pr-2">{a.verifier_rejections}</td>
                <td className="py-2">${a.total_cost_usd.toFixed(3)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="text-xs text-amber-900 bg-amber-50 border border-amber-200 rounded p-2">{data.note}</p>
    </div>
  )
}

export function PilotExamples() {
  const { data, isLoading } = usePilot()
  if (!data?.available) return <PilotState loading={isLoading} />
  const rows = data.items.filter(
    (i) => i.decisions.B1 === "INVESTIGATE" && ["DISMISS", "ALREADY_LABELED"].includes(i.decisions.B3F)
  )
  return (
    <div className="space-y-3">
      <p className="text-xs text-slate-700">
        Every pilot signal that statistics alone would investigate, but the agents with binding tests dismissed or found
        already on the label. Whether each call was right has not been scored.
      </p>
      <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3">
        {rows.map((r) => (
          <div key={`${r.drug}-${r.event}-${r.as_of}`} className="border border-slate-200 rounded-lg p-3 bg-slate-50 text-xs space-y-1">
            <DecisionChip decision={r.decisions.B3F} />
            <span className="font-semibold text-slate-900 block">
              {r.drug} + {r.event}
            </span>
            <span className="text-slate-600 block">
              As of {r.as_of} · {r.a ?? "—"} reports · IC025 {r.ic025?.toFixed(2) ?? "—"}
            </span>
          </div>
        ))}
      </div>
    </div>
  )
}
