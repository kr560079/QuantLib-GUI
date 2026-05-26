/**
 * API client — thin fetch wrapper around the FastAPI backend.
 *
 * In Electron the port is injected by the preload via window.electronAPI.backendPort.
 * In plain-browser dev mode (no Electron), falls back to 8765.
 */

function getBase () {
  const port = (window.electronAPI?.backendPort) ?? 8765
  return `http://127.0.0.1:${port}`
}

async function request (method, path, body, isFormData = false) {
  const opts = { method }
  if (body !== undefined) {
    if (isFormData) {
      opts.body = body   // FormData — browser sets Content-Type automatically
    } else {
      opts.headers = { 'Content-Type': 'application/json' }
      opts.body = JSON.stringify(body)
    }
  }
  const res = await fetch(`${getBase()}${path}`, opts)
  const data = await res.json()
  if (!res.ok) throw new Error(data.detail ?? `HTTP ${res.status}`)
  return data
}

const post   = (path, body)    => request('POST',   path, body)
const get    = (path)          => request('GET',    path)
const del    = (path)          => request('DELETE', path)
const upload = (path, formData) => request('POST',  path, formData, true)

export const api = {
  health: () => get('/api/health'),

  // ── Bond pricing (stateless) ──────────────────────────────
  priceFixedBond: (params) => post('/api/bonds/price',      params),
  priceZeroBond:  (params) => post('/api/bonds/zero/price', params),
  priceTIPSBond:  (params) => post('/api/bonds/tips/price', params),

  // ── Yield curve building (stateless) ──────────────────────
  bootstrapCurve: (params) => post('/api/curves/bootstrap', params),
  fitCurve:       (params) => post('/api/curves/fit',       params),

  // ── Bond positions (PostgreSQL) ───────────────────────────
  savePosition:    (body)      => post('/api/positions', body),
  listPositions:   (portfolio) => get(`/api/positions${portfolio ? `?portfolio=${encodeURIComponent(portfolio)}` : ''}`),
  deletePosition:  (id)        => del(`/api/positions/${id}`),
  positionCsvTemplate: ()      => `${getBase()}/api/positions/csv-template`,
  uploadPositionsCsv: (file) => {
    const fd = new FormData()
    fd.append('file', file)
    return upload('/api/positions/upload-csv', fd)
  },
  /**
   * Fetch an ETF's NPORT-P from SEC EDGAR and load into PostgreSQL.
   * Returns a raw Response whose body is a text/event-stream of SSE events:
   *   { type: "progress", message }
   *   { type: "done",     ticker, portfolio, fund_name, report_date,
   *                        accession, total, success, errors, skipped }
   *   { type: "error",    message }
   * Consume with response.body.getReader().
   */
  loadFromTicker: (ticker, { portfolio, enrichTd = true } = {}) => {
    const qs = new URLSearchParams({ ticker, enrich_td: String(enrichTd) })
    if (portfolio) qs.set('portfolio', portfolio)
    return fetch(`${getBase()}/api/positions/load-ticker?${qs}`, { method: 'POST' })
  },

  repricePortfolio: (portfolio, { priceDate, yieldOverride, save = true } = {}) => {
    const qs = new URLSearchParams({ portfolio, save: String(save) })
    if (priceDate)             qs.set('price_date',     priceDate)
    if (yieldOverride != null) qs.set('yield_override', yieldOverride)
    return request('POST', `/api/positions/reprice?${qs}`)
  },

  // ── Curve library (PostgreSQL) ────────────────────────────
  createCurve:    (body)     => post('/api/curve-library', body),
  listCurves:     ()         => get('/api/curve-library'),
  deleteCurve:    (id)       => del(`/api/curve-library/${id}`),
  getCurveQuotes: (id)       => get(`/api/curve-library/${id}/quotes`),
  setCurveQuotes: (id, body) => post(`/api/curve-library/${id}/quotes`, body),
  uploadCurveQuotesCsv: (id, file) => {
    const fd = new FormData()
    fd.append('file', file)
    return upload(`/api/curve-library/${id}/upload-quotes`, fd)
  },
  quoteCsvTemplate: ()       => `${getBase()}/api/curve-library/quotes/csv-template`,
  saveCurveSnapshot: (id, body) => post(`/api/curve-library/${id}/snapshot`, body),
  listCurveSnapshots: (id)      => get(`/api/curve-library/${id}/snapshots`),
  latestCurveSnapshot: (id)     => get(`/api/curve-library/${id}/latest`),

  // ── Price history (ClickHouse) ────────────────────────────
  savePriceHistory: (body)   => post('/api/price-history', body),
  getPriceHistory: (params = {}) => {
    const qs = new URLSearchParams(
      Object.entries(params).filter(([, v]) => v != null).map(([k, v]) => [k, v])
    ).toString()
    return get(`/api/price-history${qs ? `?${qs}` : ''}`)
  },
  saveRiskSnapshot: (body)   => post('/api/price-history/risk', body),
  getRiskHistory: (params = {}) => {
    const qs = new URLSearchParams(
      Object.entries(params).filter(([, v]) => v != null).map(([k, v]) => [k, v])
    ).toString()
    return get(`/api/price-history/risk${qs ? `?${qs}` : ''}`)
  },
}
