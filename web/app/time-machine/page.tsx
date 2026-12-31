"use client"

import React, { useMemo, useState } from "react"
import Link from "next/link"
import { useQuery } from "@tanstack/react-query"
import { Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts"
import { Eye, EyeOff, Calendar } from "lucide-react"
import { apiFetch, DrugItem, TimelineResponse } from "../../lib/api"
import { GlossaryTip } from "../../components/GlossaryTip"

const CHIP_STYLE: Record<string, string> = {
  INVESTIGATE: "bg-red-100 text-red-900 border-red-300",
  MONITOR: "bg-amber-100 text-amber-900 border-amber-300",
  ALREADY_LABELED: "bg-blue-100 text-blue-900 border-blue-300",
  DISMISS: "bg-slate-100 text-slate-800 border-slate-300",
}

function SignalRow({ dossierId, children }: { dossierId: string | null; children: React.ReactNode }) {
  const base = "flex items-center justify-between border border-slate-200 rounded-lg p-3 bg-slate-50"
  if (!dossierId) return <div className={base}>{children}</div>
  return (
    <Link href={`/dossiers/${encodeURIComponent(dossierId)}`} className={`${base} hover:border-blue-400`}>
      {children}
    </Link>
  )
}

// Real pilot decisions ship with the repo for this drug, so a fresh clone opens on content.
const DEFAULT_DRUG = "PANOBINOSTAT LACTATE"

export default function TimeMachine() {
  const { data: drugsResp, isLoading: loadingDrugs } = useQuery<{ drugs: DrugItem[] }>({
    queryKey: ["drugs-list"],
    queryFn: () => apiFetch<{ drugs: DrugItem[] }>("/drugs?limit=200"),
  })

  const drugs = useMemo(() => drugsResp?.drugs ?? [], [drugsResp])
  const [selectedDrug, setSelectedDrug] = useState<string>("")
  const [revealFuture, setRevealFuture] = useState<boolean>(false)
  const [sliderIdx, setSliderIdx] = useState<number | null>(null)

  const activeDrug = selectedDrug || drugs.find((d) => d.ingredient === DEFAULT_DRUG)?.ingredient || drugs[0]?.ingredient || ""

  const {
    data: timeline,
    isLoading: loadingTl,
    error: tlError,
  } = useQuery<TimelineResponse>({
    queryKey: ["timeline", activeDrug, revealFuture],
    queryFn: () =>
      apiFetch<TimelineResponse>(`/drugs/${encodeURIComponent(activeDrug)}/timeline?reveal=${revealFuture}`),
    enabled: Boolean(activeDrug),
  })

  const points = timeline?.flags ?? []
  const firstWithSignals = Math.max(0, points.findIndex((p) => p.signals.length > 0))
  const clampedIdx = Math.min(sliderIdx ?? firstWithSignals, Math.max(0, points.length - 1))
  const currentPoint = points[clampedIdx]

  return (
    <div className="space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-slate-950">Time Machine</h1>
          <p className="text-sm text-slate-700">
            Pick a cohort drug and drag the quarter-end slider to inspect what Hindsight knew under{" "}
            <GlossaryTip term="time lock" />.
          </p>
        </div>
        <button
          type="button"
          onClick={() => setRevealFuture((r) => !r)}
          className={`inline-flex items-center gap-2 px-4 py-2 rounded-lg text-sm font-semibold border ${
            revealFuture
              ? "bg-slate-900 text-white border-slate-900"
              : "bg-white text-slate-900 border-slate-300 hover:bg-slate-100"
          }`}
        >
          {revealFuture ? <Eye className="w-4 h-4" /> : <EyeOff className="w-4 h-4" />}
          <span>{revealFuture ? "Hide future FDA labels" : "Reveal the future"}</span>
        </button>
      </div>

      {/* Controls */}
      <div className="bg-white border border-slate-200 rounded-xl p-5 shadow-sm grid grid-cols-1 md:grid-cols-2 gap-6">
        <div>
          <label htmlFor="drug-select" className="block text-xs font-bold uppercase tracking-wider text-slate-700 mb-2">
            Cohort Drug (2015–2016 FDA Novel Approvals)
          </label>
          {loadingDrugs ? (
            <p className="text-sm text-slate-600">Loading cohort drugs...</p>
          ) : drugs.length === 0 ? (
            <div className="text-xs text-slate-700 bg-slate-50 border border-slate-200 rounded p-3">
              No cohort drugs loaded yet. Run <code>make data</code> to populate the FDA 2015–2016 cohort.
            </div>
          ) : (
            <select
              id="drug-select"
              value={activeDrug}
              onChange={(e) => {
                setSelectedDrug(e.target.value)
                setSliderIdx(null)
              }}
              className="w-full border border-slate-300 rounded-lg px-3 py-2 text-sm bg-white text-slate-900"
            >
              {drugs.map((d) => (
                <option key={`${d.application_number}-${d.ingredient}`} value={d.ingredient}>
                  {d.ingredient} {d.brand ? `(${d.brand})` : ""} — {d.approval_date || ""} [{d.split || "unassigned"}]
                </option>
              ))}
            </select>
          )}
        </div>

        <div>
          <div className="flex items-center justify-between mb-2">
            <label htmlFor="asof-slider" className="text-xs font-bold uppercase tracking-wider text-slate-700 flex items-center gap-1.5">
              <Calendar className="w-3.5 h-3.5" aria-hidden="true" />
              <span>as_of Quarter End:</span>
            </label>
            <span className="font-mono text-sm font-bold text-blue-800">{currentPoint?.as_of || "—"}</span>
          </div>
          <input
            id="asof-slider"
            type="range"
            min={0}
            max={Math.max(0, points.length - 1)}
            value={clampedIdx}
            disabled={points.length === 0}
            onChange={(e) => setSliderIdx(Number(e.target.value))}
            className="w-full accent-blue-700"
          />
          <div className="flex justify-between text-[11px] font-mono text-slate-600 mt-1">
            <span>{points[0]?.as_of || "—"}</span>
            <span>{points[points.length - 1]?.as_of || "—"}</span>
          </div>
        </div>
      </div>

      {/* Sparkline + Snapshot */}
      {loadingTl ? (
        <p className="text-sm text-slate-600">Loading timeline...</p>
      ) : tlError ? (
        <p className="text-sm text-red-800 bg-red-50 border border-red-200 rounded-lg p-4">
          Unable to load timeline for {selectedDrug}. Ensure the FastAPI service is running.
        </p>
      ) : (
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
          <div className="lg:col-span-5 bg-white border border-slate-200 rounded-xl p-5 shadow-sm">
            <h2 className="text-sm font-bold text-slate-900 mb-3">
              Max <GlossaryTip term="IC025" /> Over Time
            </h2>
            {points.length === 0 ? (
              <p className="text-xs text-slate-600 py-8">No replay points recorded for this drug yet.</p>
            ) : (
              <div className="h-52 w-full">
                <ResponsiveContainer width="100%" height="100%">
                  <LineChart data={points}>
                    <XAxis dataKey="as_of" tick={{ fontSize: 10 }} />
                    <YAxis tick={{ fontSize: 10 }} />
                    <Tooltip />
                    <Line type="monotone" dataKey="top_ic025" stroke="#1d4ed8" strokeWidth={2} dot />
                  </LineChart>
                </ResponsiveContainer>
              </div>
            )}
          </div>

          <div className="lg:col-span-7 bg-white border border-slate-200 rounded-xl p-5 shadow-sm space-y-4">
            <div className="flex items-center justify-between">
              <h2 className="text-sm font-bold text-slate-900">
                Signals Flagged as of <span className="font-mono">{currentPoint?.as_of || "—"}</span>
              </h2>
              <span className="text-xs font-medium text-slate-700 bg-slate-100 px-2.5 py-1 rounded-full">
                Evidence items: {currentPoint?.evidence_count ?? 0}
              </span>
            </div>

            {!currentPoint || currentPoint.signals.length === 0 ? (
              <p className="text-sm text-slate-600 py-4">
                No agent decisions recorded at this quarter-end. The committed pilot covers dinutuximab, panobinostat and
                parathyroid hormone at 2016-03-31 and 2016-06-30.
              </p>
            ) : (
              <div className="space-y-2">
                {timeline?.signals_source === "pilot_v2" && (
                  <p className="text-xs text-slate-700">
                    Real multi-agent decisions from the development pilot.{" "}
                    <Link href="/pilot" className="font-semibold text-blue-700 hover:underline">
                      Compare all setups
                    </Link>
                  </p>
                )}
                {currentPoint.signals.map((sig) => (
                  <SignalRow key={sig.dossier_id ?? sig.event} dossierId={sig.dossier_id}>
                    <div>
                      <span className="font-semibold text-sm text-slate-900 capitalize">{sig.event}</span>
                      <span className="block text-xs text-slate-600">
                        IC025: {sig.ic025?.toFixed(2) ?? "—"} · PRR: {sig.prr?.toFixed(2) ?? "—"} · a={sig.a ?? "—"}
                      </span>
                    </div>
                    <span
                      className={`text-xs font-bold px-2.5 py-1 rounded-full border ${
                        CHIP_STYLE[sig.decision] || CHIP_STYLE.DISMISS
                      }`}
                    >
                      {sig.decision} ({sig.confidence})
                    </span>
                  </SignalRow>
                ))}
              </div>
            )}

            {revealFuture && (
              <div className="border-t border-slate-200 pt-4">
                <h3 className="text-xs font-bold uppercase tracking-wider text-slate-900 mb-2">
                  Actual Later FDA SrLC Label Changes (Ground Truth)
                </h3>
                {!timeline?.label_change_dates || timeline.label_change_dates.length === 0 ? (
                  <p className="text-xs text-slate-600">
                    No human-approved SrLC positives in <code>reference_set.parquet</code> for this drug yet.
                  </p>
                ) : (
                  <ul className="space-y-1.5 text-xs">
                    {timeline.label_change_dates.map((lc, i) => {
                      const caughtEarlier = points.some(
                        (pt) =>
                          pt.as_of < lc.label_date &&
                          pt.signals.some(
                            (s) =>
                              s.decision === "INVESTIGATE" &&
                              lc.pt_set.some((p) => p.toLowerCase() === s.event.toLowerCase())
                          )
                      )
                      return (
                        <li key={i} className="flex items-center justify-between bg-slate-50 border border-slate-200 rounded p-2">
                          <span>
                            <strong>{lc.label_date}</strong> · {lc.section}: {lc.pt_set.join(", ")}
                          </span>
                          <span
                            className={`font-bold px-2 py-0.5 rounded ${
                              caughtEarlier ? "bg-emerald-100 text-emerald-900" : "bg-rose-100 text-rose-900"
                            }`}
                          >
                            {caughtEarlier ? "Caught before D" : "Missed before D"}
                          </span>
                        </li>
                      )
                    })}
                  </ul>
                )}
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  )
}
