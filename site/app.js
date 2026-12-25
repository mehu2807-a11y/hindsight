/* Hindsight customer portal — vanilla ES6+ JavaScript, zero build step. */
(() => {
  "use strict";

  const DEFAULT_API = window.location.pathname.startsWith("/portal")
    ? window.location.origin
    : "http://127.0.0.1:8000";

  const urlParams = new URLSearchParams(window.location.search);
  let apiBase = (
    urlParams.get("api") ||
    sessionStorage.getItem("hindsight_api_base") ||
    DEFAULT_API
  ).replace(/\/+$/, "");

  const state = {
    route: "overview",
    drugs: [],
    cohortSplit: "",
    cohortQuery: "",
    tmDrug: "",
    tmTimeline: null,
    tmIndex: 0,
    reviewAll: [],
    reviewStatus: "pending",
    reviewQuery: "",
    reviewPage: 0,
    editedTerms: {},
    traceRunId: "",
    traceTab: "steps",
  };

  const nf = new Intl.NumberFormat("en-US");
  const cf = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" });

  function esc(val) {
    return String(val ?? "")
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;")
      .replaceAll("'", "&#39;");
  }

  function $(id) {
    return document.getElementById(id);
  }

  function toast(msg, kind = "info") {
    const region = $("toast-region");
    const el = document.createElement("div");
    el.className = `toast ${kind}`;
    el.textContent = msg;
    region.appendChild(el);
    window.setTimeout(() => el.remove(), 4200);
  }

  async function apiGet(path) {
    const res = await fetch(`${apiBase}${path}`, {
      headers: { Accept: "application/json" },
    });
    if (!res.ok) {
      throw new Error(`HTTP ${res.status} on ${path}`);
    }
    return res.json();
  }

  function setStatusPill(text, cls) {
    const pill = $("live-status-pill");
    pill.textContent = text;
    pill.className = `status-pill ${cls}`;
  }

  /* ---------- Interactive Hero Time-Lock Scrubber ---------- */
  const QUARTERS = [
    "2016-03-31", "2016-06-30", "2016-09-30", "2016-12-31",
    "2017-03-31", "2017-06-30", "2017-09-30", "2017-12-31",
    "2018-03-31", "2018-06-30", "2018-09-30", "2018-12-31",
    "2019-03-31", "2019-06-30", "2019-09-30", "2019-12-31",
  ];
  const DEMO_ITEMS = [
    { source: "FAERS DEMO", title: "Case v1 received (FDA receipt date)", date: "2016-08-14" },
    { source: "DailyMed SPL", title: "Initial approved label XML v2", date: "2017-02-09" },
    { source: "PubMed edat", title: "Observational cohort abstract", date: "2018-05-22" },
    { source: "PubMed edat", title: "Post-cutoff case series abstract", date: "2019-01-18" },
    { source: "FDA SrLC", title: "Future label revision (always blocked for agents)", date: "2019-10-03", alwaysBlock: true },
  ];

  function renderHeroGate() {
    const idx = Number($("hero-scrubber").value);
    const asOf = QUARTERS[idx] || "2018-06-30";
    $("hero-cutoff-badge").textContent = `T = ${asOf}`;
    let allowed = 0;
    let blocked = 0;
    const html = DEMO_ITEMS.map((item) => {
      const ok = !item.alwaysBlock && item.date <= asOf;
      if (ok) allowed += 1;
      else blocked += 1;
      const reason = item.alwaysBlock
        ? "Ground truth blocked from agents"
        : ok
          ? "source_date <= T"
          : `Dropped: ${item.date} > ${asOf}`;
      return `
        <div class="gate-item ${ok ? "is-allowed" : "is-blocked"}">
          <span class="gate-date tabular-nums">${esc(item.date)}</span>
          <div class="gate-text">
            <strong>${esc(item.source)} · ${esc(item.title)}</strong>
            <span>${esc(reason)}</span>
          </div>
          <span class="gate-verdict">${ok ? "SERVED" : "DROPPED"}</span>
        </div>`;
    }).join("");
    $("hero-gate-feed").innerHTML = html;
    $("hero-gate-summary").textContent = `${allowed} served · ${blocked} quarantined at T = ${asOf}`;
  }

  /* ---------- Interactive Architecture Diagram ---------- */
  const ARCH_NODES = {
    faers: {
      title: "FAERS Quarterly Extracts & DuckDB Views",
      desc: "Defensive $-delimited ASCII ingestion with SHA-256 manifests, deleted-case exclusion, atomic Parquet writes, and DuckDB as_of_cases(T) deduplication across highest caseversion and primaryid.",
      meta: "backend/hindsight/data/faers/asof.py",
    },
    gateway: {
      title: "Time-Lock Gateway",
      desc: "Single capability-separated entry point requiring as_of on every method. Stores full text in SHA-256 evidence records, drops missing or future-dated records, and records every request in an audit table.",
      meta: "backend/hindsight/gateway/time_lock.py",
    },
    stats: {
      title: "Signal Miner & Case Profiler (Deterministic)",
      desc: "Single-pass PRR, ROR, Yates chi-square, Norén (2013) IC/IC025, Poisson CUSUM spike flags, reporter mix, co-suspect confounding PRR, indication overlap, and duplicate cluster counts. Zero LLM math.",
      meta: "backend/hindsight/stats/batch.py",
    },
    agents: {
      title: "Eight-Agent Pharmacovigilance Team",
      desc: "Triage, Label (deterministic HL7 match first), Literature (PubMed edat <= T), Mechanism (UMLS MED-RT + class), Skeptic, Advocate rebuttal, Judge, and Dossier Writer — behind a multi-provider ModelGateway with caching and budgets.",
      meta: "backend/hindsight/agents/",
    },
    verifier: {
      title: "Mechanical Verifier & Durable Step Journal",
      desc: "Checks every evidence ID, whitespace-normalized verbatim quote, number, and PMID date before accepting claims. Custom SQLite/Postgres journal supports lease expiry, retries, and SIGKILL resume without duplicate LLM spend.",
      meta: "backend/hindsight/verifier/check.py",
    },
    outputs: {
      title: "Signal Dossiers, Time Machine & Sealed Ledger",
      desc: "Exports SHA-256 verifiable evidence-bundle zip files for offline inspection and publishes sealed current-data predictions with a disclaimer until future FDA label changes occur.",
      meta: "backend/hindsight/eval/bundle.py",
    },
  };

  function renderArchNode(key) {
    const info = ARCH_NODES[key] || ARCH_NODES.faers;
    document.querySelectorAll(".arch-node").forEach((b) => {
      b.classList.toggle("active", b.dataset.node === key);
    });
    $("arch-detail").innerHTML = `
      <div>
        <h3>${esc(info.title)}</h3>
        <p>${esc(info.desc)}</p>
      </div>
      <div>
        <span class="strip-label">Primary module</span>
        <p class="mono-inline" style="color:var(--ink);font-size:0.8rem;word-break:break-word;">${esc(info.meta)}</p>
      </div>`;
  }

  /* ---------- Interactive Cost Estimator ---------- */
  function updateCalculator() {
    const drugs = Math.max(1, Number($("calc-drugs").value) || 1);
    const quarters = Math.min(4, Math.max(1, Number($("calc-quarters").value) || 1));
    const k = Math.min(50, Math.max(1, Number($("calc-k").value) || 1));
    const cachePct = Math.min(95, Math.max(0, Number($("calc-cache").value) || 0));
    const unitCost = 0.00327;
    const unitSec = 8.42;
    const dossiers = drugs * quarters * k;
    const paidFactor = 1 - cachePct / 100;
    const estCost = dossiers * unitCost * paidFactor;
    const estHours = (dossiers * unitSec * paidFactor) / 3600;
    $("calc-dossiers").textContent = nf.format(dossiers);
    $("calc-cost").textContent = cf.format(estCost);
    $("calc-hours").textContent = `${estHours.toFixed(1)} hrs`;
  }

  /* ---------- Glossary ---------- */
  const GLOSSARY = [
    ["FAERS", "FDA Adverse Event Reporting System — public quarterly database of spontaneous adverse-event reports."],
    ["Signal", "A drug–event pair reported more frequently than expected relative to the full background database."],
    ["PRR", "Proportional Reporting Ratio comparing the event share among a drug’s reports against all other drugs."],
    ["IC025", "Lower 95% bound of the Bayesian shrinkage Information Component; values above 0 indicate disproportionality."],
    ["SrLC", "FDA Safety-related Labeling Changes database — the post-approval label-change ground truth from 2016 onward."],
    ["Time lock", "Hard enforcement ensuring every query carries as_of = T and drops any record dated after T."],
    ["Verifier", "Deterministic code that rejects any agent quote, number, or citation missing from the stored evidence."],
    ["Leak probe", "Zero-context check asking the model if it already remembers a label change prior to replay."],
    ["Sealed ledger", "SHA-256 hashed current-data predictions committed before future FDA label changes occur."],
  ];

  function renderGlossary() {
    $("glossary-list").innerHTML = GLOSSARY.map(
      ([t, d]) => `<div class="glossary-card"><dt>${esc(t)}</dt><dd>${esc(d)}</dd></div>`
    ).join("");
  }

  /* ---------- Data loaders ---------- */
  async function loadOverview() {
    try {
      const [health, ov] = await Promise.all([apiGet("/health"), apiGet("/overview")]);
      setStatusPill(
        health.replay_mode ? "API Connected · Replay Mode" : "API Connected · Live Gemini",
        health.replay_mode ? "is-replay" : "is-live"
      );
      $("ov-cohort").textContent = nf.format(ov.cohort.total);
      $("ov-cohort-note").textContent = `${ov.cohort.dev_count} dev · ${ov.cohort.test_count} test (sealed)`;
      $("ov-faers").textContent = nf.format(ov.faers.parsed_quarters_count);
      $("ov-faers-note").textContent = ov.faers.latest_quarter
        ? `${ov.faers.earliest_quarter} → ${ov.faers.latest_quarter}`
        : "No Parquet quarters found";
      $("ov-srlc").textContent = nf.format(ov.srlc_queue.total);
      $("ov-srlc-note").textContent = `${ov.srlc_queue.pending} pending · ${ov.srlc_queue.approved} approved`;
      $("trust-health-json").innerHTML = `<code>${esc(JSON.stringify({ health, overview: ov }, null, 2))}</code>`;
    } catch (err) {
      setStatusPill("API offline — start :8000", "is-err");
      $("ov-cohort-note").textContent = "Start FastAPI on :8000";
      $("trust-health-json").innerHTML = `<code>${esc(String(err))}\n\nFix: uv run uvicorn hindsight.api.app:app --host 127.0.0.1 --port 8000</code>`;
    }
  }

  async function loadDrugs() {
    try {
      const data = await apiGet("/drugs?limit=200");
      state.drugs = data.drugs || [];
      $("cohort-count-badge").textContent = `${nf.format(state.drugs.length)} FDA drugs`;
      renderCohort();
      renderTimeMachineSelect();
    } catch (err) {
      $("cohort-tbody").innerHTML = `<tr><td colspan="7"><div class="empty-state"><strong>Could not load cohort drugs</strong>${esc(String(err))}</div></td></tr>`;
    }
  }

  function renderCohort() {
    const q = state.cohortQuery.trim().toLowerCase();
    const rows = state.drugs.filter((d) => {
      if (state.cohortSplit && d.split !== state.cohortSplit) return false;
      if (!q) return true;
      const hay = [d.ingredient, d.brand, d.application_number, d.drug_class, d.nda_bla]
        .join(" ")
        .toLowerCase();
      return hay.includes(q);
    });
    if (!rows.length) {
      $("cohort-tbody").innerHTML = `<tr><td colspan="7"><div class="empty-state"><strong>No matching drugs</strong>Try clearing the search query or switching split tabs.</div></td></tr>`;
      return;
    }
    $("cohort-tbody").innerHTML = rows
      .map((d) => {
        const ing = String(d.ingredient || "").toUpperCase();
        const badgeCls = d.split === "dev" ? "status-emerald" : "status-cobalt";
        const appNo = d.application_number || d.nda_bla || "—";
        return `
          <tr>
            <td><strong>${esc(ing)}</strong></td>
            <td>${esc(d.brand || "—")}</td>
            <td class="mono-inline">${esc(appNo)}</td>
            <td class="tabular-nums">${esc(d.approval_date || "—")}</td>
            <td>${esc(d.drug_class || "—")}</td>
            <td><span class="status-tag ${badgeCls}">${esc(d.split)}</span></td>
            <td><button type="button" class="btn btn-secondary btn-sm" data-open-tm="${esc(ing)}">Time Machine</button></td>
          </tr>`;
      })
      .join("");
  }

  /* ---------- Time Machine ---------- */
  function renderTimeMachineSelect() {
    const sel = $("tm-drug-select");
    if (!state.drugs.length) return;
    sel.innerHTML = state.drugs
      .map((d) => {
        const ing = String(d.ingredient || "").toUpperCase();
        return `<option value="${esc(ing)}">${esc(ing)}${d.brand ? ` (${esc(d.brand)})` : ""} — ${esc(d.split)}</option>`;
      })
      .join("");
    if (!state.tmDrug) {
      const palbo = state.drugs.find((d) => String(d.ingredient || "").toUpperCase() === "PALBOCICLIB");
      state.tmDrug = palbo ? "PALBOCICLIB" : String(state.drugs[0].ingredient || "").toUpperCase();
    }
    sel.value = state.tmDrug;
    loadTimeline();
  }

  async function loadTimeline() {
    if (!state.tmDrug) return;
    const reveal = $("tm-reveal").checked;
    try {
      const tl = await apiGet(`/drugs/${encodeURIComponent(state.tmDrug)}/timeline?reveal=${reveal}`);
      state.tmTimeline = tl;
      const dates = tl.replay_dates || [];
      const slider = $("tm-date-slider");
      slider.max = String(Math.max(0, dates.length - 1));
      if (state.tmIndex >= dates.length) state.tmIndex = Math.max(0, dates.length - 1);
      slider.value = String(state.tmIndex);
      const matchDrug = state.drugs.find((d) => String(d.ingredient || "").toUpperCase() === state.tmDrug);
      const sp = matchDrug ? matchDrug.split : "cohort";
      const spEl = $("tm-split-badge");
      spEl.textContent = sp === "test" ? "test (sealed)" : sp;
      spEl.className = `split-pill ${sp === "dev" ? "status-emerald" : "status-cobalt"}`;
      renderTimelineState();
    } catch (err) {
      $("tm-signals").innerHTML = `<div class="empty-state"><strong>Timeline unavailable</strong>${esc(String(err))}</div>`;
    }
  }

  function renderTimelineState() {
    const tl = state.tmTimeline;
    if (!tl) return;
    const flags = tl.flags || [];
    const cur = flags[state.tmIndex];
    if (!cur) return;
    $("tm-date-label").textContent = cur.as_of;
    $("tm-evidence-count").textContent = `${nf.format(cur.evidence_count || 0)} evidence IDs`;
    $("tm-signal-count").textContent = `${(cur.signals || []).length} signals`;

    // Inline SVG sparkline (zero external chart library needed)
    const vals = flags.map((f) => Number(f.top_ic025 || 0));
    const maxV = Math.max(1, ...vals);
    const w = 540;
    const h = 160;
    const pad = 22;
    const pts = vals.map((v, i) => {
      const x = vals.length === 1 ? w / 2 : pad + (i / (vals.length - 1)) * (w - pad * 2);
      const y = h - pad - (Math.max(0, v) / maxV) * (h - pad * 2);
      return { x, y, v, dt: flags[i].as_of };
    });
    const poly = pts.map((p) => `${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(" ");
    const activePt = pts[state.tmIndex] || pts[0];
    const lblAnchor = state.tmIndex <= 1 ? "start" : state.tmIndex >= pts.length - 2 ? "end" : "middle";
    const lblX = state.tmIndex <= 1 ? pad : state.tmIndex >= pts.length - 2 ? w - pad : activePt.x;
    $("tm-chart").innerHTML = `
      <svg viewBox="0 0 ${w} ${h}" width="100%" role="img" aria-label="Quarterly top IC025 chart for ${esc(tl.drug_id)}">
        <line x1="${pad}" y1="${h - pad}" x2="${w - pad}" y2="${h - pad}" stroke="#D6E0EA" stroke-width="1.5"/>
        <line x1="${pad}" y1="${pad}" x2="${w - pad}" y2="${pad}" stroke="#EEF3F7" stroke-width="1" stroke-dasharray="4 4"/>
        <polyline fill="none" stroke="#0B6E75" stroke-width="2.5" points="${poly}"/>
        ${pts.map((p, i) => `<circle cx="${p.x.toFixed(1)}" cy="${p.y.toFixed(1)}" r="${i === state.tmIndex ? 6 : 3.2}" fill="${i === state.tmIndex ? "#0F1E2E" : "#0B6E75"}"/>`).join("")}
        <text x="${pad}" y="14" fill="#475A6E" font-size="11" font-family="IBM Plex Mono, monospace">max IC025: ${maxV.toFixed(2)}</text>
        <text x="${lblX.toFixed(1)}" y="${Math.max(28, activePt.y - 12).toFixed(1)}" text-anchor="${lblAnchor}" fill="#0F1E2E" font-size="11" font-family="IBM Plex Mono, monospace">${esc(activePt.dt)}: ${activePt.v.toFixed(2)}</text>
      </svg>`;

    const sigs = cur.signals || [];
    if (!sigs.length) {
      $("tm-signals").innerHTML = `<div class="empty-state"><strong>No persisted dossiers for ${esc(tl.drug_id)} at <span style="white-space:nowrap;">${esc(cur.as_of)}</span></strong>Launch a dev replay from the Dossiers tab or run <code class="nowrap-code">make eval --split dev</code>.</div>`;
    } else {
      $("tm-signals").innerHTML = sigs
        .map((s) => {
          const cls =
            s.decision === "INVESTIGATE"
              ? "status-emerald"
              : s.decision === "DISMISS"
                ? "status-crimson"
                : "status-amber";
          return `
            <div class="list-card">
              <div>
                <strong>${esc(s.event)}</strong>
                <p class="tabular-nums">IC025: ${Number(s.ic025 ?? 0).toFixed(2)} · PRR: ${Number(s.prr ?? 0).toFixed(2)} · a = ${esc(s.a ?? "—")}</p>
              </div>
              <div class="btn-row">
                <span class="status-tag ${cls}">${esc(s.decision)}</span>
                <button type="button" class="btn btn-secondary btn-sm" data-open-dossier="${esc(s.dossier_id)}">Inspect</button>
              </div>
            </div>`;
        })
        .join("");
    }

    const revPanel = $("tm-reveal-panel");
    if ($("tm-reveal").checked) {
      revPanel.classList.remove("hidden");
      const changes = tl.label_change_dates || [];
      if (!changes.length) {
        $("tm-label-changes").innerHTML = `<div class="empty-state"><strong>No approved SrLC entries in reference_set.parquet yet</strong>Approve candidates in the SrLC Review tab to populate ground-truth label-change overlays.</div>`;
      } else {
        $("tm-label-changes").innerHTML = changes
          .map((c) => `<div class="list-card"><strong>${esc(c.event || c.pt_set)}</strong><span class="mono-inline">${esc(c.label_date || c.date)}</span></div>`)
          .join("");
      }
    } else {
      revPanel.classList.add("hidden");
    }
  }

  /* ---------- Dossiers ---------- */
  async function loadDossiers() {
    const drug = $("dos-filter-drug").value.trim().toUpperCase();
    const dec = $("dos-filter-decision").value.trim().toUpperCase();
    const qs = new URLSearchParams({ limit: "50" });
    if (drug) qs.set("drug", drug);
    if (dec) qs.set("decision", dec);
    try {
      const data = await apiGet(`/dossiers?${qs.toString()}`);
      const items = data.dossiers || [];
      if (!items.length) {
        $("dossiers-list").innerHTML = `<div class="empty-state"><strong>No dossiers stored yet</strong>Click “Launch live replay” with your Admin Token or run <code class="nowrap-code">make eval --split dev</code> to populate real dossiers.</div>`;
        return;
      }
      $("dossiers-list").innerHTML = items
        .map((d) => {
          const st = d.stats || {};
          const cls =
            d.decision === "INVESTIGATE"
              ? "status-emerald"
              : d.decision === "DISMISS"
                ? "status-crimson"
                : "status-amber";
          return `
            <article class="list-card">
              <div>
                <h3>${esc(d.drug)} — ${esc(d.event)}</h3>
                <p class="tabular-nums">as_of: ${esc(d.as_of)} · IC025: ${Number(st.ic025 ?? 0).toFixed(2)} · PRR: ${Number(st.prr ?? 0).toFixed(2)} · a = ${esc((st.counts || {}).a ?? "—")} · ${nf.format((d.evidence_ids || []).length)} evidence IDs</p>
              </div>
              <div class="btn-row">
                <span class="status-tag ${cls}">${esc(d.decision)} (${esc(d.confidence || "low")})</span>
                <button type="button" class="btn btn-secondary btn-sm" data-open-dossier="${esc(d.dossier_id)}">Inspect dossier</button>
                <a class="btn btn-primary btn-sm" href="${esc(apiBase)}/dossiers/${encodeURIComponent(d.dossier_id)}/bundle">Download zip</a>
              </div>
            </article>`;
        })
        .join("");
    } catch (err) {
      $("dossiers-list").innerHTML = `<div class="empty-state"><strong>Could not load dossiers</strong>${esc(String(err))}</div>`;
    }
  }

  async function openDossierModal(dossierId) {
    const dlg = $("dossier-modal");
    const body = $("dossier-modal-body");
    body.innerHTML = `<p>Loading dossier ${esc(dossierId)}…</p>`;
    dlg.showModal();
    try {
      const d = await apiGet(`/dossiers/${encodeURIComponent(dossierId)}`);
      const st = d.stats || {};
      const cnt = st.counts || {};
      const lbl = d.label || {};
      const lit = d.literature || {};
      const sk = (d.skeptic || {}).objections || [];
      const adv = (d.advocate || {}).rebuttals || [];
      const rc = d.time_lock_receipt || {};
      $("dossier-modal-title").textContent = `${d.drug} — ${d.event} (${d.as_of})`;
      body.innerHTML = `
        <div class="btn-row">
          <span class="status-tag ${d.decision === "INVESTIGATE" ? "status-emerald" : d.decision === "DISMISS" ? "status-crimson" : "status-amber"}">${esc(d.decision)} (${esc(d.confidence)})</span>
          <a class="btn btn-primary btn-sm" href="${esc(apiBase)}/dossiers/${encodeURIComponent(dossierId)}/bundle">Download verifiable zip bundle</a>
          <button type="button" class="btn btn-secondary btn-sm" id="modal-trace-jump" data-run-id="${esc(d.run_id || "")}">Open Agent Trace</button>
        </div>
        <div class="two-col">
          <div class="panel">
            <h3>Deterministic statistics</h3>
            <p class="tabular-nums">a=${esc(cnt.a)} · b=${esc(cnt.b)} · c=${esc(cnt.c)} · d=${esc(cnt.d)}</p>
            <p class="tabular-nums">PRR=${Number(st.prr ?? 0).toFixed(3)} · ROR=${Number(st.ror ?? 0).toFixed(3)} · IC025=${Number(st.ic025 ?? 0).toFixed(3)} · chi2=${Number(st.chi2 ?? 0).toFixed(2)}</p>
          </div>
          <div class="panel">
            <h3>Time-lock receipt</h3>
            <p class="tabular-nums">Future items dropped: <strong>${esc(rc.dropped_future_total ?? 0)}</strong></p>
            <p class="fine-print">DailyMed label status: <strong>${esc(lbl.status || "UNKNOWN")}</strong> ${lbl.section ? `(${esc(lbl.section)})` : ""}</p>
          </div>
        </div>
        ${lbl.quote ? `<div class="panel"><h3>DailyMed verbatim quote</h3><p>${esc(lbl.quote)}</p></div>` : ""}
        <div class="panel">
          <h3>Binding predictions &amp; enforcement</h3>
          <p class="fine-print">Raw verdict: <strong>${esc(d.verdict_raw || (d.judge || {}).verdict_raw || d.decision)}</strong> · Enforced verdict: <strong>${esc(d.verdict_enforced || (d.judge || {}).verdict_enforced || d.decision)}</strong>${d.override_attempt || (d.judge || {}).override_attempt ? ` · <span class="status-tag status-amber">OVERRIDE_ATTEMPT</span>` : ""}</p>
          ${(d.commitments || []).length ? (d.commitments || []).map((ce) => {
            const c = ce.commitment || {};
            const tr = ce.test_result || {};
            return `<div class="fine-print" style="margin-top:6px;padding:6px;border:1px solid var(--border);border-radius:6px;">
              <strong>${esc(c.test_name || "test")}</strong>: if ${esc(c.field)} ${esc(c.op)} ${esc(c.value)} → cap ${esc(c.cap || "MONITOR")} · <strong>${esc(ce.status || "NOT_EVALUABLE")}</strong><br>
              <span class="mono-inline" style="font-size:0.72rem;word-break:break-all;">locked_at=${esc(ce.locked_at || "—")} · sha256=${esc(ce.commitment_sha256 || "—")}</span><br>
              Test: ${esc(tr.status || "—")} · observed=${esc(ce.observed ?? "null")} · ${esc(ce.reason || "")}
            </div>`;
          }).join("") : `<p class="fine-print">No locked pre-test commitments recorded.</p>`}
        </div>
        <div class="two-col">
          <div class="panel">
            <h3>Skeptic objections (${sk.length})</h3>
            ${sk.length ? sk.map((o) => `<p><strong>[S${esc(o.severity)}] ${esc(o.type)}:</strong> ${esc(o.description || o.explanation || o.objection || "")}</p>`).join("") : `<p class="fine-print">No objections raised.</p>`}
          </div>
          <div class="panel">
            <h3>Advocate rebuttals (${adv.length})</h3>
            ${adv.length ? adv.map((r) => `<p>${r.objection_type ? `<strong>${esc(r.objection_type)}:</strong> ` : ""}${esc(r.rebuttal || r.response || JSON.stringify(r))}</p>`).join("") : `<p class="fine-print">No rebuttals recorded.</p>`}
          </div>
        </div>
        <div class="panel">
          <h3>Literature evidence (${(lit.evidence || []).length})</h3>
          <p>${esc(lit.summary || "No literature summary available.")}</p>
        </div>`;
      const jump = $("modal-trace-jump");
      if (jump && jump.dataset.runId) {
        jump.addEventListener("click", () => {
          dlg.close();
          state.traceRunId = jump.dataset.runId;
          window.location.hash = "#trace";
          $("trace-run-input").value = state.traceRunId;
          loadTrace(state.traceRunId);
        });
      }
    } catch (err) {
      body.innerHTML = `<div class="empty-state"><strong>Could not load dossier</strong>${esc(String(err))}</div>`;
    }
  }

  /* ---------- Agent Trace ---------- */
  async function loadRuns() {
    try {
      const data = await apiGet("/runs?limit=20");
      const runs = data.runs || [];
      $("trace-runs-count").textContent = `${nf.format(runs.length)} runs`;
      if (!runs.length) {
        $("trace-runs-list").innerHTML = `<p class="fine-print">No persisted runs in this database yet. Launch a live replay from Dossiers.</p>`;
        return;
      }
      $("trace-runs-list").innerHTML = runs
        .map((r) => `<button type="button" class="chip-btn mono-inline" data-pick-run="${esc(r.run_id)}">${esc(r.arm)} · ${esc(r.as_of)} · ${esc(r.run_id.slice(0, 8))}…</button>`)
        .join("");
      if (!state.traceRunId && runs[0]) {
        state.traceRunId = runs[0].run_id;
        $("trace-run-input").value = state.traceRunId;
        loadTrace(state.traceRunId);
      }
    } catch (err) {
      $("trace-runs-list").innerHTML = `<p class="inline-error">${esc(String(err))}</p>`;
    }
  }

  async function loadTrace(runId) {
    if (!runId) return;
    state.traceRunId = runId;
    try {
      const [traceData, auditData] = await Promise.all([
        apiGet(`/runs/${encodeURIComponent(runId)}/trace`),
        apiGet(`/audit/${encodeURIComponent(runId)}`),
      ]);
      const steps = traceData.steps || [];
      const maxMs = Math.max(10, ...steps.map((s) => Number(s.timing_ms || 0)));
      $("trace-steps-panel").innerHTML = steps.length
        ? steps
            .map((s) => {
              const pct = Math.max(4, Math.min(100, (Number(s.timing_ms || 0) / maxMs) * 100));
              return `
                <details>
                  <summary class="gantt-row" style="cursor:pointer;">
                    <span><strong>${esc(s.step_name)}</strong> ${s.cache_hit ? `<span class="status-tag status-cobalt">cache</span>` : ""}</span>
                    <div class="gantt-track"><div class="gantt-bar" style="width:${pct.toFixed(1)}%"></div></div>
                    <span class="mono-inline tabular-nums">${esc(s.timing_ms)} ms · ${esc(s.tokens)} tok · $${Number(s.cost_usd || 0).toFixed(5)}</span>
                  </summary>
                  <pre class="code-slab" style="margin-top:8px;"><code>${esc(JSON.stringify(s.output, null, 2).slice(0, 3000))}</code></pre>
                </details>`;
            })
            .join("")
        : `<div class="empty-state"><strong>No steps logged for ${esc(runId)}</strong></div>`;

      const audit = auditData.audit || [];
      $("trace-audit-panel").innerHTML = audit.length
        ? `<div class="table-wrap"><table class="data-table"><thead><tr><th>Step</th><th>Tool</th><th>as_of</th><th>Returned</th><th>Dropped</th><th>Reason</th></tr></thead><tbody>${audit
            .map((a) => `<tr><td>${esc(a.step)}</td><td class="mono-inline">${esc(a.tool)}</td><td class="mono-inline">${esc(a.as_of)}</td><td class="tabular-nums">${esc(a.items_returned)}</td><td class="tabular-nums">${esc(a.items_dropped)}</td><td>${esc(a.reason || "—")}</td></tr>`)
            .join("")}</tbody></table></div>`
        : `<div class="empty-state"><strong>No audit entries for ${esc(runId)}</strong></div>`;
    } catch (err) {
      $("trace-steps-panel").innerHTML = `<div class="empty-state"><strong>Trace unavailable</strong>${esc(String(err))}</div>`;
    }
  }

  /* ---------- Evaluation ---------- */
  async function loadEvaluation() {
    try {
      const data = await apiGet("/eval/hindsight_v1");
      const m = data.manifest || {};
      const isPlaceholder = !m.status || m.status === "placeholder";
      $("eval-manifest-panel").innerHTML = `
        <div class="panel-head">
          <h2>Protocol status: ${isPlaceholder ? "Awaiting human ground truth" : esc(m.status)}</h2>
          <span class="mono-badge">commit: ${esc(m.protocol_commit || "unfrozen")}</span>
        </div>
        <p class="fine-print">${isPlaceholder
          ? `Approve the 652 FDA SrLC candidates in the SrLC Review tab to populate <code class="nowrap-code">reference_set.parquet</code>, then run <code class="nowrap-code">make eval --split dev</code>. Test-set evaluation stays sealed until <code class="nowrap-code">PROTOCOL_FROZEN_COMMIT</code> is set.`
          : `Split: ${esc(m.split)} · Generated: ${esc(m.generated_at)} · Alert budget K=${esc(m.alert_budget_k)}`}</p>`;

      const arms = data.arms ? Object.values(data.arms) : [];
      if (!arms.length) {
        $("eval-arms-box").innerHTML = `<div class="empty-state"><strong>No evaluation arm metrics committed yet</strong>Zero placeholder or fabricated numbers are displayed here. Run <code class="nowrap-code">make eval --split dev</code> once <code class="nowrap-code">reference_set.parquet</code> exists.</div>`;
      } else {
        $("eval-arms-box").innerHTML = `
          <div class="table-wrap"><table class="data-table">
            <thead><tr><th>Arm</th><th>Sens@K (95% CI)</th><th>TWD</th><th>Median Lead (IQR)</th><th>Precision@K (LB)</th><th>Cost / Dossier</th><th>Verifier Rejections</th></tr></thead>
            <tbody>${arms
              .map((a) => `<tr><td><strong>${esc(a.arm)}</strong></td><td class="tabular-nums">${Number(a.sensitivity || 0).toFixed(3)} (${Number((a.sensitivity_ci || [0, 0])[0]).toFixed(3)}–${Number((a.sensitivity_ci || [0, 0])[1]).toFixed(3)})</td><td class="tabular-nums">${Number(a.twd || 0).toFixed(3)}</td><td class="tabular-nums">${Number(a.lead_time_median_days || 0).toFixed(1)}d</td><td class="tabular-nums">${Number(a.precision_at_k_lower_bound || 0).toFixed(3)}</td><td class="tabular-nums">$${Number(a.cost_per_dossier_usd || 0).toFixed(5)}</td><td class="tabular-nums">${esc(a.verifier_rejections ?? 0)}</td></tr>`)
              .join("")}</tbody>
          </table></div>`;
      }

      const scal = (data.scalability || {}).runs || [];
      if (!scal.length) {
        $("eval-scal-box").innerHTML = `<div class="empty-state"><strong>No scalability benchmark found</strong>Run <code class="nowrap-code">make benchmark</code> to generate results/scalability.json.</div>`;
      } else {
        const maxDps = Math.max(1, ...scal.map((r) => Number(r.throughput_dps || 0)));
        $("eval-scal-box").innerHTML = scal
          .map((r) => {
            const pct = (Number(r.throughput_dps || 0) / maxDps) * 100;
            return `
              <div class="scal-row">
                <strong>${esc(r.workers)} worker${Number(r.workers) === 1 ? "" : "s"}</strong>
                <div class="gantt-track"><div class="gantt-bar" style="width:${pct.toFixed(1)}%"></div></div>
                <span class="mono-inline tabular-nums">${Number(r.throughput_dps || 0).toFixed(2)} dos/s · p95 ${Number(r.p95_ms || 0).toFixed(0)} ms</span>
              </div>`;
          })
          .join("");
      }
    } catch (err) {
      $("eval-arms-box").innerHTML = `<div class="empty-state"><strong>Evaluation API unavailable</strong>${esc(String(err))}</div>`;
    }
  }

  /* ---------- Human SrLC Review Queue ---------- */
  async function loadReview() {
    try {
      const data = await apiGet("/review/srlc");
      state.reviewAll = data.candidates || [];
      renderReview();
    } catch (err) {
      $("review-tbody").innerHTML = `<tr><td colspan="8"><div class="empty-state"><strong>Could not load SrLC review queue</strong>${esc(String(err))}</div></td></tr>`;
    }
  }

  function safeHref(raw) {
    const s = String(raw || "").trim();
    return s.startsWith("https://") || s.startsWith("http://") ? s : "";
  }

  function renderReview() {
    const c = { all: state.reviewAll.length, pending: 0, approved: 0, rejected: 0, disagreements: 0 };
    for (const row of state.reviewAll) {
      if (row.status === "approved") c.approved += 1;
      else if (row.status === "rejected") c.rejected += 1;
      else c.pending += 1;
      if (row.disagreement) c.disagreements += 1;
    }
    $("rev-cnt-pending").textContent = nf.format(c.pending);
    $("rev-cnt-disagreements").textContent = nf.format(c.disagreements);
    $("rev-cnt-approved").textContent = nf.format(c.approved);
    $("rev-cnt-rejected").textContent = nf.format(c.rejected);
    $("rev-cnt-all").textContent = nf.format(c.all);

    const q = state.reviewQuery.trim().toLowerCase();
    const filtered = state.reviewAll.filter((r) => {
      if (state.reviewStatus === "disagreements" && !r.disagreement) return false;
      if (
        state.reviewStatus !== "all" &&
        state.reviewStatus !== "disagreements" &&
        r.status !== state.reviewStatus
      )
        return false;
      if (!q) return true;
      const tVal = String(r.term || r.event_term || "");
      return (
        String(r.drug || "").toLowerCase().includes(q) ||
        tVal.toLowerCase().includes(q) ||
        String(r.section || "").toLowerCase().includes(q) ||
        String(r.source_sentence || r.underlined_text || "").toLowerCase().includes(q) ||
        String(r.already_on_prior_label || "").toLowerCase().includes(q) ||
        String(r.window || "").toLowerCase().includes(q)
      );
    });

    const pageSize = 25;
    const maxPage = Math.max(0, Math.ceil(filtered.length / pageSize) - 1);
    if (state.reviewPage > maxPage) state.reviewPage = maxPage;
    const start = state.reviewPage * pageSize;
    const visible = filtered.slice(start, start + pageSize);
    $("review-page-info").textContent = filtered.length
      ? `Showing ${start + 1}–${start + visible.length} of ${nf.format(filtered.length)}`
      : "0 matching candidates";
    $("rev-prev").disabled = state.reviewPage === 0;
    $("rev-next").disabled = state.reviewPage >= maxPage;

    if (!visible.length) {
      $("review-tbody").innerHTML = `<tr><td colspan="8"><div class="empty-state"><strong>No candidates match this filter</strong>Switch status tabs or clear the search input.</div></td></tr>`;
      return;
    }

    $("review-tbody").innerHTML = visible
      .map((row) => {
        const curTerm = state.editedTerms[row.index] ?? row.term ?? row.event_term ?? "";
        const stCls =
          row.status === "approved"
            ? "status-emerald"
            : row.status === "rejected"
              ? "status-crimson"
              : "status-amber";
        const href = safeHref(row.source_url);
        const sent = String(row.source_sentence || row.underlined_text || "").slice(0, 300);
        const urlHtml = href
          ? `<br><a href="${esc(href)}" target="_blank" rel="noopener noreferrer">Source PDF</a>`
          : "";
        const disBadge = row.disagreement
          ? ` <span class="status-tag status-amber">disagree</span>`
          : "";
        return `
          <tr>
            <td><strong>${esc(row.drug)}</strong></td>
            <td style="min-width:190px;">
              <input type="text" value="${esc(curTerm)}" data-term-input="${row.index}" aria-label="Term for ${esc(row.drug)} row ${row.index}">
            </td>
            <td><strong>${esc(row.section)}</strong><br><span class="mono-inline" style="font-size:0.78rem;color:var(--muted);">${esc(row.label_date)}</span></td>
            <td><div class="span-preview">${esc(sent)}${urlHtml}</div></td>
            <td><span class="mono-inline">${esc(row.already_on_prior_label || "unknown")}</span></td>
            <td><span class="mono-inline">${esc(row.window || "—")}</span></td>
            <td>
              <span class="status-tag ${stCls}">${esc(row.status)}</span>${disBadge}
              <div style="font-size:0.72rem;color:var(--muted);">R1: ${esc(row.reviewer_1_status || "—")} | R2: ${esc(row.reviewer_2_status || "—")}</div>
            </td>
            <td>
              <div class="btn-row">
                <button type="button" class="btn btn-success btn-sm" data-decide-idx="${row.index}" data-decide-status="approved">Approve</button>
                <button type="button" class="btn btn-danger btn-sm" data-decide-idx="${row.index}" data-decide-status="rejected">Reject</button>
              </div>
            </td>
          </tr>`;
      })
      .join("");
  }

  async function saveDecision(index, status) {
    const token = $("review-admin-token").value;
    if (!token) {
      toast("Enter the Admin Token before approving or rejecting.", "error");
      $("review-admin-token").focus();
      return;
    }
    const payload = { status };
    const edited = (state.editedTerms[index] || "").trim();
    if (edited) {
      payload.term = edited;
      payload.event_term = edited;
    }
    const slotVal = $("review-slot") ? $("review-slot").value : "";
    if (slotVal === "1" || slotVal === "2") {
      payload.reviewer_slot = Number(slotVal);
      const rid = $("review-id") ? $("review-id").value.trim() : "";
      if (rid) payload.reviewer_id = rid;
    }
    try {
      const res = await fetch(`${apiBase}/review/srlc/${index}`, {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Admin-Token": token },
        body: JSON.stringify(payload),
      });
      if (!res.ok) {
        const msg = await res.text();
        throw new Error(`HTTP ${res.status}: ${msg}`);
      }
      const data = await res.json();
      const note = data.disagreement ? " [DISAGREEMENT flagged]" : "";
      toast(`Saved #${index} as ${data.status}${note}. Approved total: ${data.approved_total}.`, "success");
      await loadReview();
      loadOverview();
    } catch (err) {
      toast(String(err), "error");
    }
  }

  /* ---------- Ledger ---------- */
  async function loadLedger() {
    try {
      const data = await apiGet("/ledger");
      const entries = data.ledger || [];
      if (!entries.length) {
        $("ledger-box").innerHTML = `<div class="empty-state"><strong>No sealed predictions committed yet</strong>Run the sealed ledger job once full FAERS ingestion finishes through the latest quarter.</div>`;
        return;
      }
      $("ledger-box").innerHTML = entries
        .map((e) => {
          const preds = e.predictions || [];
          const rows = preds
            .map((p) => {
              const dec = String(p.decision || "");
              const cls = dec === "INVESTIGATE" ? "status-emerald" : dec === "DISMISS" ? "status-crimson" : "status-amber";
              return `<div style="display:flex;justify-content:space-between;align-items:center;gap:10px;padding:7px 0;border-top:1px solid var(--rule);font-size:0.83rem;"><span><strong>${esc(p.drug)}</strong> · ${esc(p.pt || p.event || "")}</span><span class="status-tag ${cls}">${esc(dec)} (${esc(p.confidence || "low")})</span></div>`;
            })
            .join("");
          return `<div class="list-card" style="flex-direction:column;align-items:stretch;gap:8px;"><div style="display:flex;justify-content:space-between;align-items:flex-start;gap:10px;"><div><strong>${esc(e.date)} (as_of ${esc(e.as_of)})</strong><p class="mono-inline" style="word-break:break-all;font-size:0.75rem;margin-top:2px;">SHA-256: ${esc(e.sha256)}</p></div><span class="status-tag status-cobalt">${preds.length} signals</span></div>${rows ? `<div>${rows}</div>` : ""}</div>`;
        })
        .join("");
    } catch (err) {
      $("ledger-box").innerHTML = `<div class="empty-state"><strong>Ledger unavailable</strong>${esc(String(err))}</div>`;
    }
  }

  /* ---------- Routing ---------- */
  const ROUTES = ["overview", "time-machine", "cohort", "dossiers", "trace", "evaluation", "review", "trust"];

  function navigateFromHash() {
    const raw = (window.location.hash || "#overview").replace(/^#/, "").trim();
    const route = ROUTES.includes(raw) ? raw : "overview";
    state.route = route;
    document.querySelectorAll(".view").forEach((el) => {
      el.classList.toggle("hidden", el.dataset.view !== route);
    });
    document.querySelectorAll(".main-nav a").forEach((a) => {
      a.classList.toggle("active", a.dataset.route === route);
    });
    $("primary-nav").classList.remove("open");
    $("nav-toggle").setAttribute("aria-expanded", "false");
    window.scrollTo(0, 0);
    if (route === "dossiers") loadDossiers();
    if (route === "trace") loadRuns();
    if (route === "evaluation") loadEvaluation();
    if (route === "review") loadReview();
    if (route === "trust") {
      loadOverview();
      loadLedger();
    }
  }

  /* ---------- Pilot Brief Form ---------- */
  function buildPilotMarkdown() {
    const name = $("pilot-name").value.trim();
    const email = $("pilot-email").value.trim();
    const focus = $("pilot-focus").value;
    const drugs = $("pilot-drugs").value || "50";
    const notes = $("pilot-notes").value.trim() || "(none specified)";
    return [
      "# Hindsight Pilot Brief",
      "",
      `- **Contact:** ${name} <${email}>`,
      `- **Persona / Focus:** ${focus}`,
      `- **Estimated drugs monitored:** ${drugs}`,
      `- **Notes:** ${notes}`,
      `- **Generated locally:** ${new Intl.DateTimeFormat("en-US", { dateStyle: "medium", timeStyle: "short" }).format(new Date())}`,
      "",
      "Note: Research tool. Signals are hypotheses, not causal findings. Not medical advice.",
    ].join("\n");
  }

  function wireEvents() {
    window.addEventListener("hashchange", navigateFromHash);

    $("nav-toggle").addEventListener("click", () => {
      const open = $("primary-nav").classList.toggle("open");
      $("nav-toggle").setAttribute("aria-expanded", String(open));
    });

    $("hero-scrubber").addEventListener("input", renderHeroGate);

    document.querySelectorAll(".arch-node").forEach((btn) => {
      btn.addEventListener("click", () => renderArchNode(btn.dataset.node));
    });

    ["calc-drugs", "calc-quarters", "calc-k", "calc-cache"].forEach((id) => {
      $(id).addEventListener("input", updateCalculator);
    });

    $("cohort-search").addEventListener("input", (e) => {
      state.cohortQuery = e.target.value;
      renderCohort();
    });
    document.querySelectorAll("[data-cohort-split]").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.querySelectorAll("[data-cohort-split]").forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        state.cohortSplit = btn.dataset.cohortSplit || "";
        renderCohort();
      });
    });

    $("tm-drug-select").addEventListener("change", (e) => {
      state.tmDrug = e.target.value;
      state.tmIndex = 0;
      loadTimeline();
    });
    $("tm-date-slider").addEventListener("input", (e) => {
      state.tmIndex = Number(e.target.value);
      renderTimelineState();
    });
    $("tm-reveal").addEventListener("change", loadTimeline);

    $("dos-apply-btn").addEventListener("click", loadDossiers);
    $("open-run-modal-btn").addEventListener("click", () => $("run-modal").showModal());
    $("wdts-btn").addEventListener("click", () => $("wdts-modal").showModal());

    $("run-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const btn = e.target.querySelector('button[type="submit"]');
      const drugSet = $("run-drugs").value.split(",").map((s) => s.trim().toUpperCase()).filter(Boolean);
      const token = $("run-token").value;
      if (!drugSet.length || !token) return;
      btn.disabled = true;
      btn.textContent = "Running replay…";
      try {
        const res = await fetch(`${apiBase}/runs`, {
          method: "POST",
          headers: { "Content-Type": "application/json", "X-Admin-Token": token },
          body: JSON.stringify({
            drug_set: drugSet,
            T: $("run-date").value,
            arm: $("run-arm").value,
            alert_budget_k: Number($("run-k").value || 1),
          }),
        });
        if (!res.ok) throw new Error(`HTTP ${res.status}: ${await res.text()}`);
        const json = await res.json();
        $("run-modal").close();
        toast(`Completed run ${json.run_id.slice(0, 8)} (${json.dossier_count} dossiers).`, "success");
        loadDossiers();
        loadOverview();
      } catch (err) {
        toast(String(err), "error");
      } finally {
        btn.disabled = false;
        btn.textContent = "Start Replay";
      }
    });

    $("trace-load-btn").addEventListener("click", () => loadTrace($("trace-run-input").value.trim()));
    document.querySelectorAll("[data-trace-tab]").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.querySelectorAll("[data-trace-tab]").forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        const tab = btn.dataset.traceTab;
        $("trace-steps-panel").classList.toggle("hidden", tab !== "steps");
        $("trace-audit-panel").classList.toggle("hidden", tab !== "audit");
      });
    });

    $("review-tabs").addEventListener("click", (e) => {
      const btn = e.target.closest("[data-rev-status]");
      if (!btn) return;
      document.querySelectorAll("[data-rev-status]").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.reviewStatus = btn.dataset.revStatus;
      state.reviewPage = 0;
      renderReview();
    });
    $("review-search").addEventListener("input", (e) => {
      state.reviewQuery = e.target.value;
      state.reviewPage = 0;
      renderReview();
    });
    $("rev-prev").addEventListener("click", () => {
      if (state.reviewPage > 0) {
        state.reviewPage -= 1;
        renderReview();
      }
    });
    $("rev-next").addEventListener("click", () => {
      state.reviewPage += 1;
      renderReview();
    });

    $("api-base-input").value = apiBase;
    $("openapi-link").href = `${apiBase}/docs`;
    $("api-save-btn").addEventListener("click", () => {
      const val = $("api-base-input").value.trim().replace(/\/+$/, "");
      if (!/^https?:\/\//.test(val)) {
        toast("API base URL must start with http:// or https://", "error");
        return;
      }
      apiBase = val;
      sessionStorage.setItem("hindsight_api_base", apiBase);
      $("openapi-link").href = `${apiBase}/docs`;
      toast(`Reconnected to ${apiBase}`, "success");
      loadOverview();
      loadDrugs();
    });
    $("api-reset-btn").addEventListener("click", () => {
      sessionStorage.removeItem("hindsight_api_base");
      apiBase = DEFAULT_API;
      $("api-base-input").value = apiBase;
      $("openapi-link").href = `${apiBase}/docs`;
      loadOverview();
      loadDrugs();
    });

    $("pilot-form").addEventListener("submit", (e) => {
      e.preventDefault();
      const err = $("pilot-error");
      const name = $("pilot-name").value.trim();
      const email = $("pilot-email").value.trim();
      if (!name || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) {
        err.textContent = "Enter your name and a valid work email address.";
        return;
      }
      err.textContent = "";
      const blob = new Blob([buildPilotMarkdown()], { type: "text/markdown;charset=utf-8" });
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = "hindsight-pilot-brief.md";
      a.click();
      window.setTimeout(() => URL.revokeObjectURL(a.href), 1000);
      toast("Downloaded hindsight-pilot-brief.md locally.", "success");
    });
    $("pilot-copy-btn").addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(buildPilotMarkdown());
        toast("Copied pilot brief to clipboard.", "success");
      } catch {
        toast("Clipboard unavailable — use Download Pilot Brief instead.", "error");
      }
    });

    // Delegated clicks & edits
    document.addEventListener("click", (e) => {
      const closeBtn = e.target.closest("[data-close-dialog]");
      if (closeBtn) {
        $(closeBtn.dataset.closeDialog).close();
        return;
      }
      const tmBtn = e.target.closest("[data-open-tm]");
      if (tmBtn) {
        state.tmDrug = tmBtn.dataset.openTm;
        state.tmIndex = 0;
        window.location.hash = "#time-machine";
        $("tm-drug-select").value = state.tmDrug;
        loadTimeline();
        return;
      }
      const dosBtn = e.target.closest("[data-open-dossier]");
      if (dosBtn) {
        openDossierModal(dosBtn.dataset.openDossier);
        return;
      }
      const runBtn = e.target.closest("[data-pick-run]");
      if (runBtn) {
        $("trace-run-input").value = runBtn.dataset.pickRun;
        loadTrace(runBtn.dataset.pickRun);
        return;
      }
      const chipBtn = e.target.closest("[data-chip-idx]");
      if (chipBtn) {
        const idx = Number(chipBtn.dataset.chipIdx);
        const val = chipBtn.dataset.chipVal;
        state.editedTerms[idx] = val;
        const input = document.querySelector(`[data-term-input="${idx}"]`);
        if (input) input.value = val;
        return;
      }
      const decBtn = e.target.closest("[data-decide-idx]");
      if (decBtn) {
        saveDecision(Number(decBtn.dataset.decideIdx), decBtn.dataset.decideStatus);
      }
    });

    document.addEventListener("input", (e) => {
      const inp = e.target.closest("[data-term-input]");
      if (inp) {
        state.editedTerms[Number(inp.dataset.termInput)] = inp.value;
      }
    });
  }

  function init() {
    renderHeroGate();
    renderArchNode("faers");
    updateCalculator();
    renderGlossary();
    wireEvents();
    navigateFromHash();
    loadOverview();
    loadDrugs();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
