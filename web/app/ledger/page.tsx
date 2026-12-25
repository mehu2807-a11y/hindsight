"use client"

import React from "react"
import { useQuery } from "@tanstack/react-query"
import { apiFetch } from "../../lib/api"

interface LedgerEntry {
  date: string
  as_of?: string
  sha256: string
  disclaimer: string
  predictions: Array<Record<string, unknown>>
}

export default function Ledger() {
  const { data, isLoading, error } = useQuery<{ note: string; ledger: LedgerEntry[] }>({
    queryKey: ["ledger"],
    queryFn: () => apiFetch("/ledger"),
  })

  const entries = data?.ledger ?? []

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold text-slate-950">Sealed Prediction Ledger</h1>
        <p className="text-sm text-slate-700 mt-1">
          Top signals predicted on the latest FAERS quarter, committed with a SHA-256 digest before future FDA actions.
        </p>
      </div>

      <div className="bg-amber-50 border border-amber-300 rounded-xl p-4 text-sm font-medium text-amber-950">
        {data?.note || "These cannot be evaluated until future label changes occur."}
      </div>

      {isLoading ? (
        <p className="text-sm text-slate-600">Loading sealed ledger...</p>
      ) : error ? (
        <p className="text-sm text-red-800 bg-red-50 border border-red-200 rounded-lg p-4">Failed to load ledger.</p>
      ) : entries.length === 0 ? (
        <div className="bg-white border border-slate-200 rounded-xl p-6 text-sm text-slate-700">
          No sealed predictions committed yet. Predictions appear here with their SHA-256 digest once sealed on the latest FAERS quarter.
        </div>
      ) : (
        entries.map((entry, idx) => (
          <div key={idx} className="bg-white border border-slate-200 rounded-xl p-5 shadow-sm space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
              <span className="font-bold text-slate-900">Sealed Date: {entry.date} (as_of: {entry.as_of})</span>
              <span className="font-mono bg-slate-100 px-2.5 py-1 rounded border border-slate-200">
                SHA-256: {entry.sha256}
              </span>
            </div>
            <div className="overflow-x-auto">
              <table className="w-full text-xs text-left">
                <thead className="border-b border-slate-200">
                  <tr>
                    <th className="py-2 pr-3">Drug</th>
                    <th className="py-2 pr-3">Event PT</th>
                    <th className="py-2 pr-3">Decision</th>
                    <th className="py-2 pr-3">Confidence</th>
                    <th className="py-2">Evidence IDs</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {entry.predictions.map((p, i) => (
                    <tr key={i}>
                      <td className="py-2 pr-3 font-bold">{String(p.drug || "")}</td>
                      <td className="py-2 pr-3 capitalize">{String(p.pt || p.event || "")}</td>
                      <td className="py-2 pr-3">{String(p.decision || "")}</td>
                      <td className="py-2 pr-3">{String(p.confidence || "")}</td>
                      <td className="py-2 font-mono">
                        {(() => {
                          const ids = Array.isArray(p.evidence_ids) ? (p.evidence_ids as string[]) : []
                          return (
                            <span className="inline-flex flex-wrap gap-1" title={ids.join(", ")}>
                              <span className="text-slate-600">{ids.length} IDs:</span>
                              {ids.slice(0, 2).map((id) => (
                                <span key={id} className="bg-slate-100 px-1.5 py-0.5 rounded border border-slate-200 text-[10px]">
                                  {String(id).slice(0, 12)}…
                                </span>
                              ))}
                              {ids.length > 2 ? <span className="text-slate-500">+{ids.length - 2}</span> : null}
                            </span>
                          )
                        })()}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        ))
      )}
    </div>
  )
}
