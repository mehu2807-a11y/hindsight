"use client"

import React, { useMemo, useState } from "react"
import { useQuery } from "@tanstack/react-query"
import { apiFetch } from "../../lib/api"

interface Candidate {
  index: number
  drug: string
  term?: string
  event_term: string
  section: string
  label_date: string
  source_id: string
  source_sentence?: string
  source_url?: string
  already_on_prior_label?: string
  window?: string
  split?: string
  underlined_text: string
  status: string
  reviewer_1?: string
  reviewer_1_status?: string
  reviewer_2?: string
  reviewer_2_status?: string
  disagreement?: boolean
}

function safeUrl(raw: string | undefined): string {
  const s = (raw || "").trim()
  if (s.startsWith("https://") || s.startsWith("http://")) return s
  return ""
}

export default function ReviewQueue() {
  const [adminToken, setAdminToken] = useState("")
  const [reviewerSlot, setReviewerSlot] = useState<"" | "1" | "2">("1")
  const [reviewerId, setReviewerId] = useState("")
  const [msg, setMsg] = useState("")
  const [statusFilter, setStatusFilter] = useState<
    "all" | "pending" | "approved" | "rejected" | "disagreements"
  >("pending")
  const [queryText, setQueryText] = useState("")
  const [page, setPage] = useState(0)
  const [editedTerms, setEditedTerms] = useState<Record<number, string>>({})

  const { data, isLoading, refetch } = useQuery<{
    queue_file?: string
    disagreement_count?: number
    candidates: Candidate[]
  }>({
    queryKey: ["srlc-review"],
    queryFn: () => apiFetch("/review/srlc"),
  })

  async function decide(index: number, status: "approved" | "rejected" | "pending") {
    setMsg("")
    const apiBase = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000"
    const edited = editedTerms[index]?.trim()
    const payload: Record<string, unknown> = { status }
    if (edited) {
      payload.term = edited
      payload.event_term = edited
    }
    if (reviewerSlot === "1" || reviewerSlot === "2") {
      payload.reviewer_slot = Number(reviewerSlot)
      if (reviewerId.trim()) payload.reviewer_id = reviewerId.trim()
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
    const json = (await res.json()) as {
      status: string
      disagreement: boolean
      approved_total: number
    }
    const disNote = json.disagreement ? " [DISAGREEMENT flagged — kept pending]" : ""
    setMsg(
      `Updated item #${index} -> ${json.status}${disNote}. Approved total in reference_set.parquet: ${json.approved_total}`
    )
    await refetch()
  }

  const candidates = useMemo(() => data?.candidates ?? [], [data])
  const counts = useMemo(() => {
    const c = { all: candidates.length, pending: 0, approved: 0, rejected: 0, disagreements: 0 }
    for (const row of candidates) {
      if (row.status === "approved") c.approved += 1
      else if (row.status === "rejected") c.rejected += 1
      else c.pending += 1
      if (row.disagreement) c.disagreements += 1
    }
    return c
  }, [candidates])

  const filtered = useMemo(() => {
    const q = queryText.trim().toLowerCase()
    return candidates.filter((row) => {
      if (statusFilter === "disagreements" && !row.disagreement) return false
      if (statusFilter !== "all" && statusFilter !== "disagreements" && row.status !== statusFilter)
        return false
      if (!q) return true
      const termVal = row.term ?? row.event_term ?? ""
      return (
        row.drug.toLowerCase().includes(q) ||
        termVal.toLowerCase().includes(q) ||
        row.section.toLowerCase().includes(q) ||
        (row.source_sentence || row.underlined_text || "").toLowerCase().includes(q) ||
        (row.already_on_prior_label || "").toLowerCase().includes(q) ||
        (row.window || "").toLowerCase().includes(q)
      )
    })
  }, [candidates, statusFilter, queryText])

  const pageSize = 25
  const maxPage = Math.max(0, Math.ceil(filtered.length / pageSize) - 1)
  const currentPage = Math.min(page, maxPage)
  const visible = filtered.slice(currentPage * pageSize, (currentPage + 1) * pageSize)

  return (
    <div className="space-y-6">
      <div className="flex flex-col lg:flex-row lg:items-center lg:justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-slate-950">SrLC Ground-Truth Review Queue</h1>
          <p className="text-sm text-slate-700">
            Queue file: <code>{data?.queue_file || "srlc_candidate_queue_v3.csv"}</code>. Two
            independent reviewers supported; disagreements stay pending and never enter{" "}
            <code>reference_set.parquet</code>.
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <select
            value={reviewerSlot}
            onChange={(e) => setReviewerSlot(e.target.value as "" | "1" | "2")}
            aria-label="Reviewer slot"
            className="border border-slate-300 rounded-lg px-2 py-2 text-xs bg-white"
          >
            <option value="1">Reviewer 1</option>
            <option value="2">Reviewer 2</option>
            <option value="">Direct (single)</option>
          </select>
          <input
            type="text"
            value={reviewerId}
            onChange={(e) => setReviewerId(e.target.value)}
            placeholder="Reviewer ID (optional)"
            aria-label="Reviewer ID"
            className="border border-slate-300 rounded-lg px-3 py-2 text-xs bg-white w-40"
          />
          <input
            type="password"
            value={adminToken}
            onChange={(e) => setAdminToken(e.target.value)}
            placeholder="Admin token..."
            aria-label="Admin token"
            className="border border-slate-300 rounded-lg px-3 py-2 text-xs bg-white w-44"
          />
        </div>
      </div>

      <div className="bg-white border border-slate-200 rounded-xl p-4 shadow-sm flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap gap-2 text-xs">
          {(["pending", "disagreements", "approved", "rejected", "all"] as const).map((tab) => (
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
                  : tab === "disagreements" && counts.disagreements > 0
                    ? "bg-amber-50 text-amber-900 border-amber-400 hover:bg-amber-100"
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
          placeholder="Filter by drug, term, sentence, prior label, window..."
          aria-label="Filter candidates"
          className="border border-slate-300 rounded-lg px-3 py-1.5 text-xs bg-white w-72"
        />
      </div>

      {msg && (
        <div className="text-xs bg-blue-50 border border-blue-200 text-blue-900 rounded-lg p-3">
          {msg}
        </div>
      )}

      {isLoading ? (
        <p className="text-sm text-slate-600">Loading SrLC candidates...</p>
      ) : visible.length === 0 ? (
        <div className="bg-white border border-slate-200 rounded-xl p-6 text-sm text-slate-700">
          {candidates.length === 0 ? (
            <span>
              No SrLC candidates queued yet. Run <code>scripts/rebuild_srlc_candidates.py</code>.
            </span>
          ) : (
            <span>
              No candidates match current filter ({filtered.length} filtered of {candidates.length}).
            </span>
          )}
        </div>
      ) : (
        <div className="bg-white border border-slate-200 rounded-xl p-4 shadow-sm space-y-3 overflow-x-auto">
          <div className="flex items-center justify-between text-xs text-slate-600">
            <span>
              Showing {currentPage * pageSize + 1}–
              {Math.min((currentPage + 1) * pageSize, filtered.length)} of {filtered.length}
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
                <th className="py-2 pr-3">Term (editable)</th>
                <th className="py-2 pr-3">Section &amp; Date</th>
                <th className="py-2 pr-3">Source Sentence &amp; URL</th>
                <th className="py-2 pr-3">Prior Label</th>
                <th className="py-2 pr-3">Window</th>
                <th className="py-2 pr-3">Reviewers / Status</th>
                <th className="py-2">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {visible.map((c) => {
                const baseTerm = c.term ?? c.event_term ?? ""
                const val = editedTerms[c.index] ?? baseTerm
                const href = safeUrl(c.source_url)
                const sent = c.source_sentence || c.underlined_text || "—"
                return (
                  <tr
                    key={c.index}
                    className={`align-top ${c.disagreement ? "bg-amber-50/60" : ""}`}
                  >
                    <td className="py-2 pr-3 font-bold whitespace-nowrap">{c.drug}</td>
                    <td className="py-2 pr-3 min-w-[180px]">
                      <input
                        type="text"
                        value={val}
                        onChange={(e) =>
                          setEditedTerms((prev) => ({ ...prev, [c.index]: e.target.value }))
                        }
                        aria-label={`Term for row ${c.index}`}
                        className="w-full border border-slate-300 rounded px-2 py-1 text-xs bg-white"
                      />
                    </td>
                    <td className="py-2 pr-3 whitespace-nowrap">
                      <div className="font-semibold">{c.section}</div>
                      <div className="font-mono text-slate-600">{c.label_date}</div>
                    </td>
                    <td className="py-2 pr-3 max-w-md text-slate-700 space-y-1">
                      <div>{sent}</div>
                      {href && (
                        <a
                          href={href}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="text-blue-700 underline break-all"
                        >
                          Source PDF
                        </a>
                      )}
                    </td>
                    <td className="py-2 pr-3 whitespace-nowrap font-mono">
                      {c.already_on_prior_label || "unknown"}
                    </td>
                    <td className="py-2 pr-3 whitespace-nowrap font-mono">{c.window || "—"}</td>
                    <td className="py-2 pr-3 whitespace-nowrap space-y-0.5">
                      <div className="font-semibold">
                        {c.status}
                        {c.disagreement ? " (DISAGREE)" : ""}
                      </div>
                      <div className="text-[10px] text-slate-600">
                        R1: {c.reviewer_1_status || "—"} | R2: {c.reviewer_2_status || "—"}
                      </div>
                    </td>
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
