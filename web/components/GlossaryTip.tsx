"use client"

import React, { useState } from "react"
import { HelpCircle } from "lucide-react"

const GLOSSARY: Record<string, string> = {
  FAERS: "FDA Adverse Event Reporting System — a public database of spontaneous adverse-event reports.",
  signal: "A drug–event pair reported disproportionately more often than expected by chance; a hypothesis, not proof of causality.",
  PRR: "Proportional Reporting Ratio — compares the share of reports mentioning an event for a drug versus all other drugs.",
  IC025: "Lower 95% credibility bound of the Information Component (Bayesian shrinkage disproportionality metric); IC025 > 0 is a standard threshold.",
  "label change": "An FDA safety-related update adding or revising a warning or adverse reaction on a drug label (SrLC).",
  "time lock": "Every tool call carries an as_of date; the gateway refuses and logs any record dated after it.",
  "leak probe": "Asks the model without tools or context if it already knows an answer, separating memorized from unknown signals.",
  "evidence ID": "SHA-256 hash of a deterministic or gateway-verified record; every agent claim must cite one.",
  Verifier: "Deterministic code that mechanically checks every evidence ID, verbatim quote, number, and date, rejecting unverified claims.",
  dossier: "Structured case file for one signal containing deterministic stats, case profile, label status, literature, debate, and Judge verdict.",
  ledger: "Sealed predictions published on the latest data with a SHA-256 hash; these cannot be evaluated until future label changes occur.",
}

export function GlossaryTip({ term, label }: { term: keyof typeof GLOSSARY | string; label?: string }) {
  const [open, setOpen] = useState(false)
  const def = GLOSSARY[term] || GLOSSARY[term.toLowerCase()] || "Pharmacovigilance domain term (see GLOSSARY.md)."

  return (
    <span className="relative inline-flex items-center gap-1 group">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        onMouseEnter={() => setOpen(true)}
        onMouseLeave={() => setOpen(false)}
        className="inline-flex items-center gap-0.5 underline decoration-dotted decoration-slate-500 text-slate-900 font-medium focus:outline-none focus:ring-2 focus:ring-blue-600 rounded"
        aria-label={`Glossary definition for ${term}`}
      >
        <span>{label || term}</span>
        <HelpCircle className="w-3.5 h-3.5 text-slate-500" aria-hidden="true" />
      </button>
      {open && (
        <span
          role="tooltip"
          className="absolute left-0 top-full mt-1.5 z-50 w-72 p-2.5 rounded-md bg-slate-900 text-white text-xs font-normal shadow-lg leading-relaxed"
        >
          <strong className="block mb-0.5">{term}</strong>
          {def}
        </span>
      )}
    </span>
  )
}
