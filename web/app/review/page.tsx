"use client"

import React, { useMemo, useState } from "react"
import { useQuery } from "@tanstack/react-query"
import { apiFetch } from "../../lib/api"

interface Candidate {
  index: number
  drug: string
  event_term: string
  section: string
  label_date: string
  source_id: string
  underlined_text: string
  status: string
}

function suggestTerms(c: Candidate): string[] {
  const raw = (c.underlined_text || "")
    .split("|")
    .map((s) => s.trim())
    .filter(Boolean)
  const nonHeadings = raw.filter((s) => !s.endsWith(":"))
  const headings = raw.filter((s) => s.endsWith(":"))
  return Array.from(new Set([...nonHeadings, ...headings])).slice(0, 6)
}

export default function ReviewQueue() {
  const [adminToken, setAdminToken] = useState("")
  const [msg, setMsg] = useState("")
  const [statusFilter, setStatusFilter] = useState<"all" | "pending" | "approved" | "rejected">("pending")
  const [queryText, setQueryText] = useState("")
  const [page, setPage] = useState(0)
  const [editedTerms, setEditedTerms] = useState<Record<number, string>>({})

  const { data, isLoading, refetch } = useQuery<{ candidates: Candidate[] }>({
    queryKey: ["srlc-review"],
    queryFn: () => apiFetch("/review/srlc"),
  })

  async function decide(index: number, status: "approved" | "rejected" | "pending") {
    setMsg("")
    const apiBase = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000"
    const edited = editedTerms[index]?.trim()
    const payload: Record<string, unknown> = { status }
    if (edited) {
      payload.event_term = edited
    }
    const res = await fetch(`${apiBase}/review/srlc/${index}`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Admin-Token": adminToken,
      },
      body: JSON.stringify(payload),
    })
    if (!res.ok) {
      setMsg(`Error ${res.status}: ${await res.text()}`)
      return
    }
    const json = (await res.json()) as { approved_total: number }
    setMsg(`Updated item #${index} -> ${status}. Approved total in reference_set.parquet: ${json.approved_total}`)
    await refetch()
  }

  const candidates = useMemo(() => data?.candidates ?? [], [data])
  const counts = useMemo(() => {
    const c = { all: candidates.length, pending: 0, approved: 0, rejected: 0 }
    for (const row of candidates) {
      if (row.status === "approved") c.approved += 1
      else if (row.status === "rejected") c.rejected += 1
      else c.pending += 1
    }
    return c
  }, [candidates])

  const filtered = useMemo(() => {
    const q = queryText.trim().toLowerCase()
    return candidates.filter((row) => {
      if (statusFilter !== "all" && row.status !== statusFilter) return false
      if (!q) return true
      return (
        row.drug.toLowerCase().includes(q) ||
        row.event_term.toLowerCase().includes(q) ||
        row.section.toLowerCase().includes(q) ||
        row.underlined_text.toLowerCase().includes(q)
      )
    })
  }, [candidates, statusFilter, queryText])

  const pageSize = 25
  const maxPage = Math.max(0, Math.ceil(filtered.length / pageSize) - 1)
  const currentPage = Math.min(page, maxPage)
  const visible = filtered.slice(currentPage * pageSize, (currentPage + 1) * pageSize)

  return (
    <div className="space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-slate-950">SrLC Ground-Truth Review Queue</h1>
          <p className="text-sm text-slate-700">
            Human verification queue for FDA SrLC underlined additions/revisions. Only human-approved rows enter <code>reference_set.parquet</code>.
          </p>
        </div>
        <input
          type="password"
          value={adminToken}
          onChange={(e) => setAdminToken(e.target.value)}
          placeholder="Admin token for updates..."
          aria-label="Admin token"
          className="border border-slate-300 rounded-lg px-3 py-2 text-sm bg-white w-64"
        />
      </div>

      {/* Filters & search */}
      <div className="bg-white border border-slate-200 rounded-xl p-4 shadow-sm flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap gap-2 text-xs">
          {(["pending", "approved", "rejected", "all"] as const).map((tab) => (
            <button
              key={tab}
              type="button"
              onClick={() => {
                setStatusFilter(tab)
                setPage(0)
              }}
              className={`px-3 py-1.5 rounded-lg font-semibold border ${
                statusFilter === tab
                  ? "bg-slate-900 text-white border-slate-900"
                  : "bg-slate-50 text-slate-800 border-slate-200 hover:bg-slate-100"
              }`}
            >
              {tab.toUpperCase()} ({counts[tab]})
            </button>
          ))}
        </div>
        <input
          type="text"
          value={queryText}
          onChange={(e) => {
            setQueryText(e.target.value)
            setPage(0)
          }}
          placeholder="Filter by drug, event term, section..."
          aria-label="Filter candidates"
          className="border border-slate-300 rounded-lg px-3 py-1.5 text-xs bg-white w-64"
        />
      </div>

      {msg && <div className="text-xs bg-blue-50 border border-blue-200 text-blue-900 rounded-lg p-3">{msg}</div>}

      {isLoading ? (
        <p className="text-sm text-slate-600">Loading SrLC candidates...</p>
      ) : visible.length === 0 ? (
        <div className="bg-white border border-slate-200 rounded-xl p-6 text-sm text-slate-700">
          {candidates.length === 0 ? (
            <span>No SrLC candidates queued yet. Run <code>make data</code> to extract candidates from FDA SrLC.</span>
          ) : (
            <span>No candidates match current filter ({filtered.length} filtered of {candidates.length}).</span>
          )}
        </div>
      ) : (
        <div className="bg-white border border-slate-200 rounded-xl p-4 shadow-sm space-y-3 overflow-x-auto">
          <div className="flex items-center justify-between text-xs text-slate-600">
            <span>
              Showing {currentPage * pageSize + 1}–{Math.min((currentPage + 1) * pageSize, filtered.length)} of {filtered.length}
            </span>
            <div className="space-x-2">
              <button
                type="button"
                disabled={currentPage === 0}
                onClick={() => setPage((p) => Math.max(0, p - 1))}
                className="px-2.5 py-1 rounded border border-slate-300 disabled:opacity-40"
              >
                Prev
              </button>
              <button
                type="button"
                disabled={currentPage >= maxPage}
                onClick={() => setPage((p) => Math.min(maxPage, p + 1))}
                className="px-2.5 py-1 rounded border border-slate-300 disabled:opacity-40"
              >
                Next
              </button>
            </div>
          </div>

          <table className="w-full text-xs text-left">
            <thead className="border-b border-slate-200">
              <tr>
                <th className="py-2 pr-3">Drug</th>
                <th className="py-2 pr-3">Event Term (editable)</th>
                <th className="py-2 pr-3">Section</th>
                <th className="py-2 pr-3">Date</th>
                <th className="py-2 pr-3">Underlined Span</th>
                <th className="py-2 pr-3">Status</th>
                <th className="py-2">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {visible.map((c) => {
                const val = editedTerms[c.index] ?? c.event_term
                const chips = suggestTerms(c)
                const isSocHeading = val.trim().endsWith(":")
                return (
                  <tr key={c.index} className="align-top">
                    <td className="py-2 pr-3 font-bold whitespace-nowrap">{c.drug}</td>
                    <td className="py-2 pr-3 min-w-[220px] space-y-1">
                      <input
                        type="text"
                        value={val}
                        onChange={(e) =>
                          setEditedTerms((prev) => ({ ...prev, [c.index]: e.target.value }))
                        }
                        aria-label={`Event term for row ${c.index}`}
                        className={`w-full border rounded px-2 py-1 text-xs ${
                          isSocHeading ? "border-amber-400 bg-amber-50" : "border-slate-300 bg-white"
                        }`}
                      />
                      {chips.length > 0 && (
                        <div className="flex flex-wrap gap-1">
                          {chips.map((ch) => (
                            <button
                              key={ch}
                              type="button"
                              onClick={() =>
                                setEditedTerms((prev) => ({ ...prev, [c.index]: ch.slice(0, 120) }))
                              }
                              className="px-1.5 py-0.5 rounded bg-slate-100 hover:bg-blue-100 text-[10px] text-slate-800 border border-slate-200 truncate max-w-[180px]"
                              title={ch}
                            >
                              {ch}
                            </button>
                          ))}
                        </div>
                      )}
                    </td>
                    <td className="py-2 pr-3 whitespace-nowrap">{c.section}</td>
                    <td className="py-2 pr-3 font-mono whitespace-nowrap">{c.label_date}</td>
                    <td className="py-2 pr-3 max-w-md text-slate-700">{c.underlined_text || "—"}</td>
                    <td className="py-2 pr-3 font-semibold">{c.status}</td>
                    <td className="py-2 space-x-1 whitespace-nowrap">
                      <button
                        type="button"
                        onClick={() => decide(c.index, "approved")}
                        className="px-2 py-1 rounded bg-emerald-700 text-white font-semibold"
                      >
                        Approve
                      </button>
                      <button
                        type="button"
                        onClick={() => decide(c.index, "rejected")}
                        className="px-2 py-1 rounded bg-rose-700 text-white font-semibold"
                      >
                        Reject
                      </button>
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  )
}
