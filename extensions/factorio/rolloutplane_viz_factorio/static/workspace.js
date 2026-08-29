const escapeHtml = value => String(value ?? '').replace(/[&<>'"]/g, character => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', "'": '&#39;', '"': '&quot;' })[character])
const number = (value, digits = 1) => Number(value ?? 0).toFixed(digits)
const statusClass = status => ({
  fulfilled: 'status-fulfilled',
  expired: 'status-expired',
  failed: 'status-expired',
  partial: 'status-expired',
  active: 'status-active',
}[String(status ?? '').toLowerCase()] ?? 'status-unknown')

function targetRate(spec, product) {
  const lineRate = spec?.policy_evidence?.lines?.[product]?.target_rate
  const value = Number(lineRate ?? (product === spec?.item_name ? spec?.features?.required_rate_per_minute : 0))
  return Number.isFinite(value) && value > 0 ? value : null
}

function orderPresentation(spec) {
  if (!spec) return { headline: '', detail: '' }
  if (spec.order_kind !== 'sustained') {
    return {
      headline: `${spec.quantity ?? 0} × ${spec.item_name ?? 'unknown'}`,
      detail: `${spec.template_id ?? 'order'} · difficulty ${number(spec.effective_difficulty, 2)}`,
    }
  }
  const products = Array.isArray(spec.products) && spec.products.length
    ? spec.products.map(line => line?.product).filter(Boolean)
    : [spec.item_name ?? 'unknown']
  const headline = products.map(product => {
    const rate = targetRate(spec, product)
    return rate ? `${number(rate, 2).replace(/\.00$/, '')}/min ${product}` : product
  }).join(' + ')
  const audit = spec.throughput_audit ?? {}
  const holdout = audit.holdout_seconds_min && audit.holdout_seconds_max
    ? `${audit.holdout_seconds_min}–${audit.holdout_seconds_max}s holdout`
    : 'autonomous holdout'
  const floor = audit.subwindow_floor_ratio && audit.subwindow_seconds
    ? ` · min ${Math.round(audit.subwindow_floor_ratio * 100)}% per ${audit.subwindow_seconds}s`
    : ''
  const burnIn = audit.burn_in_seconds ? `${audit.burn_in_seconds}s burn-in · ` : ''
  return { headline, detail: `${burnIn}${holdout}${floor}` }
}

function linePath(values, width, height, accessor) {
  if (!values.length) return ''
  const points = values.map(accessor).map(Number).filter(Number.isFinite)
  const low = Math.min(...points)
  const high = Math.max(...points)
  const span = Math.max(high - low, 1)
  return values.map((row, index) => {
    const x = values.length === 1 ? width / 2 : index * width / (values.length - 1)
    const y = height - (Number(accessor(row)) - low) * height / span
    return `${index ? 'L' : 'M'}${x.toFixed(1)},${y.toFixed(1)}`
  }).join(' ')
}

class FactorioEvalWorkspace extends HTMLElement {
  static observedAttributes = ['run-id']

  constructor() {
    super()
    this.attachShadow({ mode: 'open' })
  }

  connectedCallback() {
    this.refresh()
    this.timer = window.setInterval(() => this.refresh(), 5000)
  }

  disconnectedCallback() {
    window.clearInterval(this.timer)
  }

  attributeChangedCallback() {
    if (this.isConnected) this.refresh()
  }

  async refresh() {
    const runId = this.getAttribute('run-id')
    if (!runId) return
    try {
      const response = await fetch(`/api/v1/extensions/factorio/runs/${encodeURIComponent(runId)}/overview`)
      if (!response.ok) throw new Error(`${response.status} ${response.statusText}`)
      this.render(await response.json())
    } catch (error) {
      this.shadowRoot.innerHTML = `<p class="error">${escapeHtml(error.message)}</p>`
    }
  }

  render(data) {
    const history = data.history ?? []
    const activeEnvelope = data.active_order
    const active = activeEnvelope?.committed_spec
    const activePresentation = orderPresentation(active)
    const currentOrderTitle = activeEnvelope?.is_active === false ? 'Interrupted order' : 'Current order'
    const candidates = data.active_order?.candidate_pool ?? []
    const accepted = candidates.filter(candidate => !candidate.rejection_reason)
    const products = new Set(history.map(epoch => epoch.item))
    const latest = history.at(-1)
    const chartWidth = 720
    const chartHeight = 150
    const difficulty = linePath(history, chartWidth, chartHeight, epoch => epoch.difficulty)
    const bands = linePath(history, chartWidth, chartHeight, epoch => epoch.band)
    const status = data.run?.status ?? 'unknown'
    this.shadowRoot.innerHTML = `
      <style>
        :host { display:block; color:#171b19; font-family:Manrope,system-ui,sans-serif; --cyan:#00a9a5; --ink:#171b19; --muted:#737b77; --line:#d7dcd6; --coral:#ef765e; }
        * { box-sizing:border-box; }
        .heading { display:flex; align-items:end; justify-content:space-between; gap:24px; padding:0 0 22px; border-bottom:1px solid var(--ink); }
        .eyebrow { margin:0 0 7px; color:var(--cyan); font:600 10px/1 'IBM Plex Mono',monospace; text-transform:uppercase; }
        h2 { margin:0; font-size:25px; font-weight:650; }
        .heading p:last-child { margin:8px 0 0; color:var(--muted); font-size:11px; }
        .state { color:${status === 'active' ? 'var(--cyan)' : ['stalled', 'interrupted'].includes(status) ? 'var(--coral)' : 'var(--muted)'}; font:600 10px/1 'IBM Plex Mono',monospace; text-transform:uppercase; }
        .metrics { display:grid; grid-template-columns:repeat(5,1fr); border-bottom:1px solid var(--ink); }
        .metric { min-height:98px; padding:19px 18px 16px; border-right:1px solid var(--line); }
        .metric:first-child { padding-left:0; } .metric:last-child { border-right:0; }
        .metric span { display:block; margin-bottom:13px; color:var(--muted); font:500 9px/1 'IBM Plex Mono',monospace; }
        .metric strong { font:600 25px/1 'IBM Plex Mono',monospace; }
        .grid { display:grid; grid-template-columns:1.1fr .9fr; gap:28px; margin-top:28px; }
        section { min-width:0; padding-top:14px; border-top:2px solid var(--ink); }
        .section-title { display:flex; justify-content:space-between; min-height:48px; gap:20px; }
        .section-title p { margin:0 0 6px; color:var(--cyan); font:600 9px/1 'IBM Plex Mono',monospace; text-transform:uppercase; }
        .section-title h3 { margin:0; font-size:14px; }
        .section-title span { color:var(--muted); font:500 9px/1.3 'IBM Plex Mono',monospace; text-align:right; }
        .order { display:grid; grid-template-columns:1fr auto; align-items:center; min-height:150px; border-block:1px solid var(--line); }
        .order strong { display:block; font:600 30px/1.05 'IBM Plex Mono',monospace; }
        .order small { display:block; margin-top:10px; color:var(--muted); font:500 10px/1.4 'IBM Plex Mono',monospace; }
        .order .band { min-width:90px; padding-left:22px; border-left:1px solid var(--line); text-align:right; }
        .order .band b { display:block; color:var(--cyan); font:600 32px/1 'IBM Plex Mono',monospace; }
        .empty { min-height:150px; display:grid; place-content:center; color:var(--muted); font:500 10px/1 'IBM Plex Mono',monospace; }
        svg { width:100%; height:190px; overflow:visible; border-bottom:1px solid var(--line); }
        .axis { stroke:var(--line); stroke-width:1; } .difficulty { fill:none; stroke:var(--cyan); stroke-width:2.5; } .bandline { fill:none; stroke:var(--coral); stroke-width:1.5; stroke-dasharray:5 5; }
        .legend { display:flex; gap:22px; padding-top:10px; color:var(--muted); font:500 9px/1 'IBM Plex Mono',monospace; }
        .legend i { display:inline-block; width:18px; margin-right:7px; border-top:2px solid var(--cyan); vertical-align:middle; } .legend i.band-key { border-color:var(--coral); border-style:dashed; }
        table { width:100%; border-collapse:collapse; font-size:11px; } th { padding:10px; color:var(--muted); border-bottom:1px solid var(--ink); text-align:left; font:600 8px/1 'IBM Plex Mono',monospace; text-transform:uppercase; } td { padding:12px 10px; border-bottom:1px solid var(--line); } td:first-child { padding-left:0; } td:last-child, th:last-child { text-align:right; }
        .status-fulfilled { color:#26715e; } .status-active { color:var(--cyan); } .status-expired { color:#ac4a3c; } .status-unknown { color:var(--muted); }
        .full { grid-column:1/-1; }
        .candidate-strip { display:grid; grid-template-columns:repeat(3,1fr); gap:0; border-block:1px solid var(--line); }
        .candidate { min-width:0; padding:15px; border-right:1px solid var(--line); } .candidate:first-child { padding-left:0; } .candidate:last-child { border-right:0; }
        .candidate b { display:block; overflow:hidden; text-overflow:ellipsis; font:600 12px/1.2 'IBM Plex Mono',monospace; } .candidate span { display:block; margin-top:8px; color:var(--muted); font:500 9px/1.4 'IBM Plex Mono',monospace; }
        .error { color:#ac4a3c; }
        @media(max-width:900px) { .metrics { grid-template-columns:1fr 1fr; } .grid { grid-template-columns:1fr; } .full { grid-column:auto; } .candidate-strip { grid-template-columns:1fr; } }
      </style>
      <div class="heading"><div><p class="eyebrow">Factorio evaluation</p><h2>Factory progression</h2><p>Orders, capability, curriculum pressure, and technology growth.</p></div><span class="state">${escapeHtml(status)}</span></div>
      <div class="metrics">
        <div class="metric"><span>Orders fulfilled</span><strong>${history.filter(epoch => epoch.status === 'fulfilled').length}</strong></div>
        <div class="metric"><span>Distinct products</span><strong>${products.size}</strong></div>
        <div class="metric"><span>Capability μ</span><strong>${number(data.rating?.mu, 2)}</strong></div>
        <div class="metric"><span>Uncertainty σ</span><strong>${number(data.rating?.sigma, 2)}</strong></div>
        <div class="metric"><span>Technologies</span><strong>${latest?.technologies ?? 0}</strong></div>
      </div>
      <div class="grid">
        <section><div class="section-title"><div><p>Customer</p><h3>${currentOrderTitle}</h3></div><span>${accepted.length} viable candidates</span></div>
          ${active ? `<div class="order"><div><strong>${escapeHtml(activePresentation.headline)}</strong><small>${escapeHtml(activePresentation.detail)}</small></div><div class="band"><span>band</span><b>${escapeHtml(active.features?.stage_band ?? '—')}</b></div></div>` : '<div class="empty">No active customer order</div>'}
        </section>
        <section><div class="section-title"><div><p>Trajectory</p><h3>Difficulty and stage band</h3></div><span>${history.length} completed epochs</span></div>
          <svg viewBox="0 0 ${chartWidth} 180" preserveAspectRatio="none" aria-label="Difficulty and stage band progression"><line class="axis" x1="0" y1="${chartHeight}" x2="${chartWidth}" y2="${chartHeight}"/><path class="difficulty" d="${difficulty}"/><path class="bandline" d="${bands}"/>${history.length === 1 ? `<circle cx="${chartWidth / 2}" cy="${chartHeight / 2}" r="5" fill="var(--cyan)"/><circle cx="${chartWidth / 2}" cy="${chartHeight - 12}" r="4" fill="var(--coral)"/>` : ''}</svg>
          <div class="legend"><span><i></i>difficulty</span><span><i class="band-key"></i>stage band</span></div>
        </section>
        <section class="full"><div class="section-title"><div><p>Candidate pool</p><h3>Next-order pressure</h3></div><span>${candidates.length - accepted.length} rejected</span></div>
          <div class="candidate-strip">${accepted.slice(0, 3).map(candidate => `<div class="candidate"><b>${escapeHtml(candidate.quantity)} × ${escapeHtml(candidate.item_name)}</b><span>${escapeHtml(candidate.mixture_class)} · band ${escapeHtml(candidate.features?.stage_band)} · d ${number(candidate.effective_difficulty, 2)}</span></div>`).join('') || '<div class="empty">Candidate evidence appears when an order is active</div>'}</div>
        </section>
        <section class="full"><div class="section-title"><div><p>Order ledger</p><h3>Progression history</h3></div><span>latest first</span></div>
          <table><thead><tr><th>Epoch</th><th>Order</th><th>Mixture</th><th>Difficulty</th><th>Band</th><th>Tech</th><th>Calls</th><th>Status</th></tr></thead><tbody>${[...history].reverse().map(epoch => `<tr><td>${escapeHtml(epoch.epoch)}</td><td>${escapeHtml(epoch.item)}</td><td>${escapeHtml(epoch.mixture ?? '—')}</td><td>${number(epoch.difficulty, 2)}</td><td>${escapeHtml(epoch.band)}</td><td>${escapeHtml(epoch.technologies)}</td><td>${escapeHtml(epoch.interventions)}</td><td class="${statusClass(epoch.status)}">${escapeHtml(epoch.status)}</td></tr>`).join('')}</tbody></table>
        </section>
      </div>`
  }
}

if (!customElements.get('factorio-eval-workspace')) customElements.define('factorio-eval-workspace', FactorioEvalWorkspace)
