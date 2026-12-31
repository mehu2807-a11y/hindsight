"use client"

import React, { useState } from "react"
import Link from "next/link"
import { useQuery } from "@tanstack/react-query"
import { apiFetch, DossierItem } from "../../lib/api"
import { GlossaryTip } from "../../components/GlossaryTip"

export default function Dossiers() {
  const [decisionFilter, setDecisionFilter] = useState<string>("")
  const { data, isLoading, error } = useQuery<{ dossiers: DossierItem[]; demo_snapshot?: boolean; pagination: { total: number } }>({
    queryKey: ["dossiers", decisionFilter],
    queryFn: () =>
      apiFetch(`/dossiers?limit=100${decisionFilter ? `&decision=${encodeURIComponent(decisionFilter)}` : ""}`),
  })

  const dossiers = data?.dossiers ?? []

  return (
    <div className="space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-slate-950">Signal Dossiers</h1>
          <p className="text-sm text-slate-700">
            Ranked <GlossaryTip term="dossier" label="dossiers" /> containing deterministic stats, case profiles, label
            status, literature, Skeptic vs Advocate debate, and Judge verdicts.
          </p>
        </div>
        <select
          aria-label="Filter by Judge decision"
          value={decisionFilter}
          onChange={(e) => setDecisionFilter(e.target.value)}
          className="border border-slate-300 rounded-lg px-3 py-2 text-sm bg-white text-slate-900"
        >
          <option value="">All decisions</option>
          <option value="INVESTIGATE">INVESTIGATE</option>
          <option value="MONITOR">MONITOR</option>
          <option value="DISMISS">DISMISS</option>
          <option value="ALREADY_LABELED">ALREADY_LABELED</option>
        </select>
      </div>

      {data?.demo_snapshot && (
        <p className="text-sm text-amber-900 bg-amber-50 border border-amber-200 rounded-lg p-4">
          One real run from 31 December 2026: panobinostat as of 2016-03-31, separate from the pilot. It found the
          same 10 signals as the pilot, but only 5 got the same decision. It found no label or PubMed records, and none of
          its binding tests could be evaluated. Treat it as a worked example, not proof of accuracy.
        </p>
      )}

      {isLoading ? (
        <p className="text-sm text-slate-600">Loading dossiers...</p>
      ) : error ? (
        <p className="text-sm text-red-800 bg-red-50 border border-red-200 rounded-lg p-4">
          Failed to fetch dossiers from API.
        </p>
      ) : dossiers.length === 0 ? (
        <div className="bg-white border border-slate-200 rounded-xl p-6 text-sm text-slate-700">
          Full dossiers live in the run database, which is not part of the public repo.{" "}
          <Link href="/pilot" className="font-semibold text-blue-700 hover:underline">
            See the real pilot decisions
          </Link>{" "}
          or run <code>make eval</code> with an API key to generate dossiers.
        </div>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          {dossiers.map((d) => {
            const ic025 = typeof d.stats?.ic025 === "number" ? d.stats.ic025.toFixed(2) : "—"
            const prr = typeof d.stats?.prr === "number" ? d.stats.prr.toFixed(2) : "—"
            return (
              <Link
                key={d.dossier_id}
                href={`/dossiers/${encodeURIComponent(d.dossier_id)}`}
                className="bg-white border border-slate-200 hover:border-blue-400 rounded-xl p-5 shadow-sm block space-y-2"
              >
                <div className="flex items-start justify-between gap-2">
                  <span className="font-bold text-slate-950">
                    {d.drug} + <span className="capitalize">{d.event}</span>
                  </span>
                  <span className="text-xs font-bold px-2.5 py-0.5 rounded-full bg-slate-100 border border-slate-300 whitespace-nowrap shrink-0">
                    {d.decision} ({d.confidence})
                  </span>
                </div>
                <div className="text-xs text-slate-600 flex flex-wrap gap-4">
                  <span>
                    as_of: <strong>{d.as_of}</strong>
                  </span>
                  <span>
                    IC025: <strong>{ic025}</strong>
                  </span>
                  <span>
                    PRR: <strong>{prr}</strong>
                  </span>
                  <span>
                    Evidence IDs: <strong>{d.evidence_ids?.length ?? 0}</strong>
                  </span>
                </div>
              </Link>
            )
          })}
        </div>
      )}
    </div>
  )
}
