"use client"

import React, { useState } from "react"
import { DecisionChip, PilotSummary, usePilot } from "../../components/PilotResults"

export default function PilotPage() {
  const { data } = usePilot()
  const [drug, setDrug] = useState("")
  const [onlyDifferent, setOnlyDifferent] = useState(false)

  const items = data?.items ?? []
  const arms = data?.arms ?? []
  const drugs = [...new Set(items.map((i) => i.drug))]
  const rows = items.filter(
    (i) => (!drug || i.drug === drug) && (!onlyDifferent || i.decisions.B3F !== i.decisions.B3F_RAND)
  )

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold text-slate-950">Pilot Results</h1>
        <p className="text-sm text-slate-700">
          Real decisions on real FDA reports for three development drugs at two past dates
          {data?.served_models?.length ? `, made with ${data.served_models.join(", ")}` : ""}.
        </p>
      </div>

      <section className="bg-white border border-slate-200 rounded-xl p-5 shadow-sm">
        <h2 className="text-sm font-bold text-slate-900 mb-3">Decisions by setup</h2>
        <PilotSummary />
      </section>

      <section className="bg-white border border-slate-200 rounded-xl p-5 shadow-sm space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h2 className="text-sm font-bold text-slate-900">Every signal ({rows.length})</h2>
          <div className="flex flex-wrap items-center gap-3 text-sm">
            <label className="flex items-center gap-2">
              <input type="checkbox" checked={onlyDifferent} onChange={(e) => setOnlyDifferent(e.target.checked)} />
              Chosen tests vs random tests differ
            </label>
            <select
              aria-label="Filter by drug"
              value={drug}
              onChange={(e) => setDrug(e.target.value)}
              className="border border-slate-300 rounded-lg px-3 py-1.5 bg-white"
            >
              <option value="">All drugs</option>
              {drugs.map((d) => (
                <option key={d}>{d}</option>
              ))}
            </select>
          </div>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full text-xs text-left">
            <thead className="border-b border-slate-200 text-slate-700">
              <tr>
                <th className="py-2 pr-3 font-semibold">Drug and event</th>
                <th className="py-2 pr-3 font-semibold">As of</th>
                <th className="py-2 pr-3 font-semibold">Reports</th>
                <th className="py-2 pr-3 font-semibold">IC025</th>
                {arms.map((a) => (
                  <th key={a.arm} className="py-2 pr-3 font-semibold" title={a.label}>
                    {a.arm}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {rows.map((r) => (
                <tr key={`${r.drug}-${r.event}-${r.as_of}`}>
                  <td className="py-2 pr-3">
                    <span className="font-semibold text-slate-900">{r.event}</span>
                    <span className="block text-slate-600">{r.drug}</span>
                  </td>
                  <td className="py-2 pr-3 font-mono whitespace-nowrap">{r.as_of}</td>
                  <td className="py-2 pr-3">{r.a ?? "—"}</td>
                  <td className="py-2 pr-3">{r.ic025?.toFixed(2) ?? "—"}</td>
                  {arms.map((a) => (
                    <td key={a.arm} className="py-2 pr-3">
                      <DecisionChip decision={r.decisions[a.arm]} />
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  )
}
