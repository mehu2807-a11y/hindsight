"use client"

import React, { useState } from "react"
import Link from "next/link"
import { QueryClient, QueryClientProvider, useQuery } from "@tanstack/react-query"
import { ShieldCheck } from "lucide-react"
import { apiFetch } from "../lib/api"

const NAV_LINKS = [
  { href: "/", label: "Overview" },
  { href: "/time-machine", label: "Time Machine" },
  { href: "/pilot", label: "Pilot Results" },
  { href: "/dossiers", label: "Dossiers" },
  { href: "/agent-trace", label: "Agent Trace" },
  { href: "/evaluation", label: "Evaluation" },
  { href: "/ledger", label: "Ledger" },
  { href: "/architecture", label: "Architecture" },
  // Internal reviewer tool: hidden on public deployments unless explicitly enabled.
  ...(process.env.NEXT_PUBLIC_ENABLE_REVIEW === "true" ? [{ href: "/review", label: "SrLC Review" }] : []),
]

function RuntimeModeBadge() {
  const { data, isError } = useQuery<{ replay_mode?: boolean }>({
    queryKey: ["health"],
    queryFn: () => apiFetch("/health"),
    staleTime: 30_000,
    retry: 1,
  })

  if (isError) {
    return (
      <span className="inline-block whitespace-nowrap shrink-0 text-[10px] sm:text-[11px] font-medium px-2 py-0.5 rounded-full bg-red-50 text-red-700 border border-red-200">
        API Offline
      </span>
    )
  }
  if (!data) {
    return (
      <span className="inline-block whitespace-nowrap shrink-0 text-[10px] sm:text-[11px] font-normal px-2 py-0.5 rounded-full bg-slate-100 text-slate-600 border border-slate-200">
        Connecting…
      </span>
    )
  }
  if (data.replay_mode) {
    return (
      <span className="inline-block whitespace-nowrap shrink-0 text-[10px] sm:text-[11px] font-medium px-2 py-0.5 rounded-full bg-blue-50 text-blue-700 border border-blue-200">
        Replay Mode
      </span>
    )
  }
  return (
    <span className="inline-block whitespace-nowrap shrink-0 text-[10px] sm:text-[11px] font-medium px-2 py-0.5 rounded-full bg-emerald-50 text-emerald-700 border border-emerald-200">
      Live Gemini
    </span>
  )
}

export function AppShell({ children }: { children: React.ReactNode }) {
  const [queryClient] = useState(
    () =>
      new QueryClient({
        defaultOptions: {
          queries: {
            staleTime: 10_000,
            retry: 1,
          },
        },
      })
  )

  return (
    <QueryClientProvider client={queryClient}>
      <div className="min-h-screen flex flex-col bg-slate-50 text-slate-900">
        <div role="alert" className="banner px-4 py-2 text-xs sm:text-sm font-medium text-center">
          Research tool. Signals are hypotheses, not causal findings. Not medical advice.
        </div>
        <header className="bg-white border-b border-slate-200 sticky top-0 z-30">
          <div className="max-w-7xl mx-auto px-4 sm:px-6 min-h-14 py-2 md:py-0 flex flex-wrap md:flex-nowrap items-center justify-between gap-2 md:gap-4">
            <Link href="/" className="flex items-center gap-2 font-bold text-slate-900 tracking-tight shrink-0">
              <ShieldCheck className="w-5 h-5 text-blue-700" aria-hidden="true" />
              <span>Hindsight</span>
              <RuntimeModeBadge />
            </Link>
            <nav aria-label="Primary" className="w-full md:w-auto flex items-center gap-1 sm:gap-2 overflow-x-auto text-xs sm:text-sm">
              {NAV_LINKS.map((item) => (
                <Link
                  key={item.href}
                  href={item.href}
                  className="px-2.5 py-1.5 rounded-md font-medium text-slate-700 hover:text-slate-950 hover:bg-slate-100 whitespace-nowrap"
                >
                  {item.label}
                </Link>
              ))}
            </nav>
          </div>
        </header>
        <main className="flex-1 max-w-7xl w-full mx-auto px-4 sm:px-6 py-6">{children}</main>
        <footer className="border-t border-slate-200 bg-white py-4 px-4 text-xs text-slate-600 text-center">
          Hindsight Pharmacovigilance Replay System · Time-locked · Evidence-locked · Memorization-checked · Not medical advice.
        </footer>
      </div>
    </QueryClientProvider>
  )
}
