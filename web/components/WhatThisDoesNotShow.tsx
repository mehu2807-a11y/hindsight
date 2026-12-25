"use client"

import React, { useState } from "react"
import Link from "next/link"
import { Info, X } from "lucide-react"

export function WhatThisDoesNotShow({
  metricName,
  shows,
  doesNotShow,
  biases,
}: {
  metricName: string
  shows: string
  doesNotShow: string
  biases: string
}) {
  const [open, setOpen] = useState(false)

  return (
    <div className="inline-block">
      <button
        type="button"
        onClick={() => setOpen(true)}
        className="inline-flex items-center gap-1 text-xs font-medium text-blue-800 bg-blue-50 hover:bg-blue-100 border border-blue-200 px-2.5 py-1 rounded-md"
      >
        <Info className="w-3.5 h-3.5" aria-hidden="true" />
        What this does not show
      </button>
      {open && (
        <div
          role="dialog"
          aria-label={`Limitations for ${metricName}`}
          className="fixed inset-0 z-50 bg-slate-900/50 flex items-center justify-center p-4"
        >
          <div className="bg-white rounded-xl max-w-lg w-full p-5 shadow-xl border border-slate-200">
            <div className="flex items-center justify-between mb-3">
              <h3 className="font-bold text-slate-900">{metricName} — EVIDENCE.md</h3>
              <button
                type="button"
                onClick={() => setOpen(false)}
                aria-label="Close limitations dialog"
                className="p-1 rounded hover:bg-slate-100"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
            <div className="space-y-3 text-sm text-slate-700">
              <div>
                <strong className="text-slate-900 block">What it shows:</strong>
                <p>{shows}</p>
              </div>
              <div>
                <strong className="text-slate-900 block">What it does not show:</strong>
                <p>{doesNotShow}</p>
              </div>
              <div>
                <strong className="text-slate-900 block">Known biases:</strong>
                <p>{biases}</p>
              </div>
            </div>
            <div className="mt-4 pt-3 border-t border-slate-200 flex justify-between items-center text-xs text-slate-600">
              <span>See repository EVIDENCE.md for full protocol details.</span>
              <Link href="/evaluation" onClick={() => setOpen(false)} className="text-blue-700 font-semibold hover:underline">
                Close
              </Link>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
