import type { Metadata } from "next"

const API_BASE = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000"

export interface PaginationMeta {
  total: number
  limit: number
  offset: number
}

export interface DrugItem {
  drug_id?: string
  ingredient: string
  brand?: string
  application_number?: string
  approval_date?: string
  drug_class?: string
  split?: string
}

export interface TimelineSignal {
  dossier_id: string | null
  event: string
  decision: string
  confidence: string
  ic025?: number | null
  prr?: number | null
  a?: number | null
}

export interface TimelinePoint {
  as_of: string
  signals: TimelineSignal[]
  top_ic025: number | null
  evidence_count: number
}

export interface TimelineResponse {
  drug_id: string
  approval_date: string
  replay_dates: string[]
  flags: TimelinePoint[]
  label_change_dates: Array<{ label_date: string; section: string; pt_set: string[] }>
  reveal: boolean
  signals_source?: "journal" | "pilot_v2" | "none"
}

export interface DossierItem {
  dossier_id: string
  run_id: string
  drug: string
  event: string
  as_of: string
  decision: string
  verdict_raw?: string
  verdict_enforced?: string
  override_attempt?: boolean
  enforced_cap?: string | null
  commitments?: Array<{
    commitment?: Record<string, unknown>
    commitment_sha256?: string
    locked_at?: string
    status?: string
    observed?: unknown
    reason?: string
    test_result?: Record<string, unknown> | null
  }>
  confidence: string
  stats?: Record<string, unknown>
  quarterly_counts?: Array<{ quarter: string; a: number }>
  features?: Record<string, unknown>
  label?: Record<string, unknown>
  literature?: Record<string, unknown>
  mechanism?: Record<string, unknown>
  skeptic?: Record<string, unknown>
  advocate?: Record<string, unknown>
  judge?: Record<string, unknown>
  verifier_summary?: Record<string, unknown>
  time_lock_receipt?: Record<string, unknown>
  evidence_ids?: string[]
  markdown?: string
}

export interface TraceStep {
  id: number
  step_name: string
  status: string
  attempt: number
  model_id: string
  tokens: number
  cost_usd: number
  timing_ms: number
  cache_hit: boolean
  input_hash: string
  output: unknown
  verifier_passed: boolean
  verifier_failures: string[]
  error?: string | null
}

export interface AuditEntry {
  run_id: string
  step: string
  tool: string
  parameters: string
  as_of: string
  items_returned: number
  items_dropped: number
  reason: string
}

export interface ArmMetrics {
  arm: string
  k: number
  sensitivity: number
  sensitivity_ci: [number, number]
  lead_time_median_days: number
  lead_time_iqr_days: [number, number]
  precision_at_k_lower_bound: number
  cost_per_dossier_usd: number
  latency_per_replay_s: number
  verifier_rejections: number
  n_replays: number
  n_dossiers: number
  probe_known?: Record<string, unknown>
  probe_unknown?: Record<string, unknown>
}

export interface EvalResponse {
  protocol_id: string
  manifest: Record<string, unknown>
  arms: Record<string, ArmMetrics>
  scalability?: { runs: Array<Record<string, unknown>> } | null
  curated_cases?: Array<{ category: string; title: string; dossier_id: string; summary: string }>
}

export interface PilotArm {
  arm: string
  label: string
  signals: number
  decisions: Record<string, number>
  n_replays: number
  n_dossiers: number
  total_cost_usd: number
  cost_per_dossier_usd: number
  latency_p50_s: number
  latency_p95_s: number
  tests_per_dossier: number
  verifier_rejections: number
}

export interface PilotItem {
  drug: string
  event: string
  as_of: string
  ic025: number | null
  prr: number | null
  a: number | null
  decisions: Record<string, string>
  confidence: Record<string, string>
}

export interface PilotResponse {
  available: boolean
  note: string
  split: string | null
  generated_at: string | null
  served_models: string[]
  source: string
  arms: PilotArm[]
  items: PilotItem[]
}

export interface RunFunnel {
  run_id: string
  arm: string
  as_of: string
  status: string
  alerts_found: number
  already_labeled: number
  dismissed: number
  dismissed_by_reason: Record<string, number>
  monitored: number
  sent_to_human: number
  failed: number
  not_reviewed_budget_cap: number
  work_saved_count: number
  work_saved_note: string
  invariant_ok: boolean
}

export interface AggregateFunnelResponse {
  run_count: number
  run_ids: string[]
  alerts_found: number
  already_labeled: number
  dismissed: number
  dismissed_by_reason: Record<string, number>
  monitored: number
  sent_to_human: number
  failed: number
  not_reviewed_budget_cap: number
  work_saved_count: number
  work_saved_note: string
  invariant_ok: boolean
  runs: RunFunnel[]
}

export async function apiFetch<T = unknown>(path: string): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, { cache: "no-store" })
  if (!res.ok) {
    throw new Error(`API ${res.status}: ${await res.text()}`)
  }
  return res.json() as Promise<T>
}

export function bundleDownloadUrl(dossierId: string): string {
  return `${API_BASE}/dossiers/${encodeURIComponent(dossierId)}/bundle`
}

export function signalRecordDownloadUrl(dossierId: string, format: "json" | "md"): string {
  return `${API_BASE}/dossiers/${encodeURIComponent(dossierId)}/signal-record?format=${format}`
}

export const _meta: Metadata | null = null
