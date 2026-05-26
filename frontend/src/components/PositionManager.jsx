/**
 * PositionManager — view, upload, and manage bond positions stored in PostgreSQL.
 *
 * Features:
 *  - Table view of all positions (joined with bond details via v_positions_detail)
 *  - Filter by portfolio name
 *  - Delete individual positions
 *  - CSV bulk upload
 *  - Download blank CSV template
 */

import { useState, useEffect, useRef } from 'react'
import { api } from '../api/client'

// ── Helpers ──────────────────────────────────────────────────────────────────

const fmtDate  = (v) => v ? String(v).slice(0, 10) : '—'
const fmtPct   = (v) => v != null ? `${(Number(v) * 100).toFixed(4)} %` : '—'
const fmtNum   = (v, dp = 4) => v != null ? Number(v).toFixed(dp) : '—'
const bondTypeLabel = { fixed: '🏛 Fixed', zero: '⭕ Zero', tips: '📈 TIPS' }

function Badge ({ text, color = 'blue' }) {
  const cls = {
    blue:  'bg-blue-100 text-blue-700',
    green: 'bg-green-100 text-green-700',
    amber: 'bg-amber-100 text-amber-700',
  }[color] ?? 'bg-gray-100 text-gray-600'
  return <span className={`text-xs font-medium px-2 py-0.5 rounded-full ${cls}`}>{text}</span>
}

// ── Position detail modal ─────────────────────────────────────────────────────

function PositionDetail ({ pos, onClose }) {
  if (!pos) return null
  const isFixed = pos.bond_type === 'fixed'
  const isTIPS  = pos.bond_type === 'tips'

  return (
    <div className="fixed inset-0 bg-black/40 z-50 flex items-center justify-center p-4"
         onClick={onClose}>
      <div className="bg-white rounded-2xl shadow-2xl max-w-2xl w-full p-6 overflow-auto max-h-[90vh]"
           onClick={e => e.stopPropagation()}>
        <div className="flex items-center justify-between mb-4">
          <h3 className="text-lg font-bold text-gray-900">
            {pos.label || `${pos.bond_type.toUpperCase()} Bond #${pos.bond_id}`}
          </h3>
          <button onClick={onClose} className="text-gray-400 hover:text-gray-600 text-2xl leading-none">×</button>
        </div>

        <div className="grid grid-cols-2 gap-x-6 gap-y-2 text-sm">
          <Row label="Position ID"   value={pos.position_id} />
          <Row label="Bond ID"       value={pos.bond_id} />
          <Row label="Type"          value={bondTypeLabel[pos.bond_type]} />
          <Row label="Portfolio"     value={pos.portfolio_name} />
          <Row label="Position Date" value={fmtDate(pos.position_date)} />
          <Row label="Quantity"      value={Number(pos.quantity).toLocaleString()} />
          {pos.isin  && <Row label="ISIN"   value={pos.isin} />}
          {pos.cusip && <Row label="CUSIP"  value={pos.cusip} />}
          {pos.ticker && <Row label="Ticker" value={pos.ticker} />}
          <Row label="Issue Date"    value={fmtDate(pos.issue_date)} />
          <Row label="Maturity"      value={fmtDate(pos.maturity_date)} />
          <Row label="Face Amount"   value={fmtNum(pos.face_amount, 2)} />
          <Row label="Redemption"    value={fmtNum(pos.redemption, 2)} />
          {isFixed && <>
            <Row label="Coupon Rate"   value={fmtPct(pos.coupon_rate)} />
            <Row label="Frequency"     value={pos.frequency} />
            <Row label="Day Count"     value={pos.day_count} />
            <Row label="BDC"           value={pos.business_day_convention} />
          </>}
          {isTIPS && <>
            <Row label="Real Coupon"   value={fmtPct(pos.real_coupon_rate)} />
            <Row label="Base CPI"      value={pos.base_cpi} />
            <Row label="Obs Lag (mo)"  value={pos.observation_lag_months} />
          </>}
          <div className="col-span-2 mt-2 border-t border-gray-100 pt-2 font-semibold text-gray-500 text-xs uppercase tracking-wide">
            Pricing Parameters
          </div>
          <Row label="Mode"         value={pos.pricing_mode} />
          {pos.flat_rate != null && <Row label="Flat Rate"  value={fmtPct(pos.flat_rate)} />}
          {pos.purchase_date && <Row label="Purchase Date"  value={fmtDate(pos.purchase_date)} />}
          {pos.purchase_clean_price != null && <Row label="Purchase Clean Price" value={fmtNum(pos.purchase_clean_price)} />}
          {isTIPS && pos.current_cpi && <Row label="CPI (at purchase)" value={pos.current_cpi} />}
        </div>

        {pos.position_notes && (
          <div className="mt-4 text-sm text-gray-500 italic">📝 {pos.position_notes}</div>
        )}
      </div>
    </div>
  )
}

function Row ({ label, value }) {
  if (value == null || value === '') return null
  return (
    <>
      <div className="text-gray-500">{label}</div>
      <div className="text-gray-900 font-mono">{String(value)}</div>
    </>
  )
}

// ── Main component ────────────────────────────────────────────────────────────

export default function PositionManager () {
  const [positions, setPositions]         = useState([])
  const [loading, setLoading]             = useState(false)
  const [error, setError]                 = useState(null)
  const [portfolioFilter, setPortfolio]   = useState('')
  const [filterInput, setFilterInput]     = useState('')
  const [selected, setSelected]           = useState(null)
  const [deleteId, setDeleteId]           = useState(null)
  const [tab, setTab]                     = useState('list')  // 'list' | 'ticker' | 'import' | 'price'
  const [uploadStatus, setUploadStatus]   = useState(null)
  const [uploading, setUploading]         = useState(false)
  const fileRef = useRef()

  // ── Ticker load state ──────────────────────────────────────
  const [loadTicker, setLoadTicker]         = useState('')
  const [loadPortfolio, setLoadPortfolio]   = useState('')
  const [loadEnrichTd, setLoadEnrichTd]     = useState(true)
  const [loadingTicker, setLoadingTicker]   = useState(false)
  const [loadLog, setLoadLog]               = useState([])      // progress messages
  const [loadResult, setLoadResult]         = useState(null)
  const [loadError, setLoadError]           = useState(null)
  const loadLogRef = useRef(null)

  // ── Repricing state ────────────────────────────────────────
  const [pricePortfolio, setPricePortfolio] = useState('')
  const [priceDate, setPriceDate]           = useState(new Date().toISOString().slice(0, 10))
  const [yieldOverride, setYieldOverride]   = useState('')
  const [saveToHistory, setSaveToHistory]   = useState(true)
  const [priceResult, setPriceResult]       = useState(null)
  const [pricing, setPricing]               = useState(false)
  const [priceError, setPriceError]         = useState(null)

  const portfolios = [...new Set(positions.map(p => p.portfolio_name))].sort()

  async function load () {
    setLoading(true); setError(null)
    try {
      const data = await api.listPositions(portfolioFilter || null)
      setPositions(data)
    } catch (e) {
      setError(e.message)
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => { load() }, [portfolioFilter])  // eslint-disable-line

  async function handleDelete (id) {
    try {
      await api.deletePosition(id)
      setDeleteId(null)
      await load()
    } catch (e) {
      setError(e.message)
    }
  }

  async function handleUpload (e) {
    const file = e.target.files?.[0]
    if (!file) return
    setUploading(true); setUploadStatus(null); setError(null)
    try {
      const res = await api.uploadPositionsCsv(file)
      setUploadStatus(res)
      await load()
    } catch (err) {
      setError(err.message)
    } finally {
      setUploading(false)
      e.target.value = ''
    }
  }

  const filtered = positions.filter(p =>
    !filterInput || p.label?.toLowerCase().includes(filterInput.toLowerCase())
      || p.isin?.includes(filterInput) || p.cusip?.includes(filterInput)
      || p.ticker?.toLowerCase().includes(filterInput.toLowerCase())
  )

  async function handleLoadTicker () {
    const sym = loadTicker.trim().toUpperCase()
    if (!sym) { setLoadError('Enter a ticker symbol.'); return }
    setLoadingTicker(true)
    setLoadLog([])
    setLoadResult(null)
    setLoadError(null)

    try {
      const resp = await api.loadFromTicker(sym, {
        portfolio: loadPortfolio.trim() || undefined,
        enrichTd:  loadEnrichTd,
      })
      if (!resp.ok) {
        const e = await resp.json().catch(() => ({}))
        throw new Error(e.detail || `HTTP ${resp.status}`)
      }

      // Stream SSE events
      const reader  = resp.body.getReader()
      const decoder = new TextDecoder()
      let buf = ''

      while (true) {
        const { done, value } = await reader.read()
        if (done) break
        buf += decoder.decode(value, { stream: true })
        const lines = buf.split('\n')
        buf = lines.pop()   // keep incomplete last line

        for (const line of lines) {
          if (!line.startsWith('data: ')) continue
          let evt
          try { evt = JSON.parse(line.slice(6)) } catch { continue }

          if (evt.type === 'progress') {
            setLoadLog(prev => {
              const next = [...prev, evt.message]
              return next.length > 200 ? next.slice(-200) : next
            })
            // Auto-scroll log
            setTimeout(() => {
              if (loadLogRef.current) loadLogRef.current.scrollTop = loadLogRef.current.scrollHeight
            }, 0)
          } else if (evt.type === 'done') {
            setLoadResult(evt)
            await load()                          // refresh positions list
            setPricePortfolio(evt.portfolio)      // pre-populate Price tab
          } else if (evt.type === 'error') {
            setLoadError(evt.message)
          }
        }
      }
    } catch (e) {
      setLoadError(e.message)
    } finally {
      setLoadingTicker(false)
    }
  }

  async function handleReprice () {
    const pf = pricePortfolio || portfolioFilter
    if (!pf) { setPriceError('Select a portfolio to price.'); return }
    setPricing(true); setPriceError(null); setPriceResult(null)
    try {
      const res = await api.repricePortfolio(pf, {
        priceDate,
        yieldOverride: yieldOverride !== '' ? parseFloat(yieldOverride) : undefined,
        save: saveToHistory,
      })
      setPriceResult(res)
    } catch (e) {
      setPriceError(e.message)
    } finally {
      setPricing(false)
    }
  }

  return (
    <div className="space-y-4">
      {/* Header */}
      <div className="flex items-center justify-between">
        <h2 className="text-lg font-semibold text-gray-800">Bond Positions</h2>
        <div className="flex gap-2">
          <button onClick={() => setTab('list')}
            className={`px-3 py-1.5 text-sm rounded-lg font-medium transition-colors ${tab === 'list' ? 'bg-blue-600 text-white' : 'bg-gray-100 text-gray-600 hover:bg-gray-200'}`}>
            📋 Positions
          </button>
          <button onClick={() => setTab('ticker')}
            className={`px-3 py-1.5 text-sm rounded-lg font-medium transition-colors ${tab === 'ticker' ? 'bg-blue-600 text-white' : 'bg-gray-100 text-gray-600 hover:bg-gray-200'}`}>
            🌐 From Ticker
          </button>
          <button onClick={() => setTab('import')}
            className={`px-3 py-1.5 text-sm rounded-lg font-medium transition-colors ${tab === 'import' ? 'bg-blue-600 text-white' : 'bg-gray-100 text-gray-600 hover:bg-gray-200'}`}>
            📥 Import CSV
          </button>
          <button onClick={() => setTab('price')}
            className={`px-3 py-1.5 text-sm rounded-lg font-medium transition-colors ${tab === 'price' ? 'bg-blue-600 text-white' : 'bg-gray-100 text-gray-600 hover:bg-gray-200'}`}>
            🧮 Price Portfolio
          </button>
        </div>
      </div>

      {error && (
        <div className="rounded-lg bg-red-50 border border-red-200 p-3 text-sm text-red-700">
          <strong>Error:</strong> {error}
        </div>
      )}

      {/* ── List tab ── */}
      {tab === 'list' && (
        <div className="card space-y-3">
          {/* Filters */}
          <div className="flex gap-3 flex-wrap">
            <select className="select text-sm flex-none"
              value={portfolioFilter}
              onChange={e => setPortfolio(e.target.value)}>
              <option value="">All Portfolios</option>
              {portfolios.map(p => <option key={p}>{p}</option>)}
            </select>
            <input className="input text-sm flex-1 min-w-40"
              placeholder="Search label / ISIN / CUSIP / ticker…"
              value={filterInput}
              onChange={e => setFilterInput(e.target.value)} />
            <button onClick={load} className="btn-secondary text-sm"
              disabled={loading}>
              {loading ? '…' : '↺ Refresh'}
            </button>
          </div>

          {/* Table */}
          {loading ? (
            <p className="text-gray-400 text-sm py-4 text-center">Loading…</p>
          ) : filtered.length === 0 ? (
            <p className="text-gray-400 text-sm py-6 text-center italic">
              No positions found.{' '}
              <button className="text-blue-600 hover:underline" onClick={() => setTab('import')}>
                Import a CSV
              </button>{' '}or save from the Bond Pricer tab.
            </p>
          ) : (
            <div className="overflow-auto">
              <p className="text-xs text-gray-400 mb-2">{filtered.length} position{filtered.length !== 1 ? 's' : ''}</p>
              <table className="w-full text-sm">
                <thead className="bg-gray-50">
                  <tr>
                    {['Type','Label / ID','Portfolio','Quantity','Issue','Maturity','Coupon / Rate','Mode',''].map(h => (
                      <th key={h} className="text-left px-3 py-2 text-gray-500 font-medium text-xs uppercase tracking-wide whitespace-nowrap">{h}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {filtered.map((pos, i) => (
                    <tr key={pos.position_id}
                        className={`${i % 2 === 0 ? 'bg-white' : 'bg-gray-50'} hover:bg-blue-50 transition-colors`}>
                      <td className="px-3 py-2">
                        <Badge
                          text={pos.bond_type}
                          color={pos.bond_type === 'tips' ? 'amber' : pos.bond_type === 'zero' ? 'green' : 'blue'}
                        />
                      </td>
                      <td className="px-3 py-2">
                        <div className="font-medium text-gray-800 truncate max-w-48">
                          {pos.label || `Bond #${pos.bond_id}`}
                        </div>
                        {pos.isin && <div className="text-xs text-gray-400 font-mono">{pos.isin}</div>}
                      </td>
                      <td className="px-3 py-2 text-gray-600">{pos.portfolio_name}</td>
                      <td className="px-3 py-2 font-mono text-right">
                        {Number(pos.quantity).toLocaleString()}
                      </td>
                      <td className="px-3 py-2 font-mono text-gray-600">{fmtDate(pos.issue_date)}</td>
                      <td className="px-3 py-2 font-mono text-gray-600">{fmtDate(pos.maturity_date)}</td>
                      <td className="px-3 py-2 font-mono text-gray-600">
                        {pos.bond_type === 'tips'
                          ? fmtPct(pos.real_coupon_rate)
                          : pos.bond_type === 'fixed'
                            ? fmtPct(pos.coupon_rate)
                            : '—'}
                      </td>
                      <td className="px-3 py-2">
                        <Badge text={pos.pricing_mode} color={pos.pricing_mode === 'market' ? 'amber' : 'green'} />
                      </td>
                      <td className="px-3 py-2 flex gap-1">
                        <button onClick={() => setSelected(pos)}
                          className="text-xs text-blue-600 hover:underline px-1">View</button>
                        <button onClick={() => setDeleteId(pos.position_id)}
                          className="text-xs text-red-400 hover:text-red-600 hover:underline px-1">Del</button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}

      {/* ── Ticker tab ── */}
      {tab === 'ticker' && (
        <div className="card space-y-4">
          <div>
            <h3 className="text-base font-semibold text-gray-800">Load from SEC EDGAR</h3>
            <p className="text-sm text-gray-500 mt-1">
              Enter an ETF or mutual fund ticker. The backend fetches the latest NPORT-P
              filing, filters to debt securities, enriches issue dates from TreasuryDirect,
              and loads directly into PostgreSQL.
            </p>
          </div>

          {/* Controls */}
          <div className="flex gap-3 flex-wrap items-end">
            <div className="flex flex-col gap-1">
              <label className="text-xs text-gray-500 font-medium">Ticker *</label>
              <input
                className="input text-sm w-28 uppercase"
                placeholder="VGLT"
                value={loadTicker}
                disabled={loadingTicker}
                onChange={e => { setLoadTicker(e.target.value.toUpperCase()); setLoadResult(null); setLoadError(null) }}
                onKeyDown={e => e.key === 'Enter' && handleLoadTicker()}
              />
            </div>

            <div className="flex flex-col gap-1">
              <label className="text-xs text-gray-500 font-medium">Portfolio name (optional)</label>
              <input
                className="input text-sm w-40"
                placeholder={loadTicker || 'defaults to ticker'}
                value={loadPortfolio}
                disabled={loadingTicker}
                onChange={e => setLoadPortfolio(e.target.value)}
              />
            </div>

            <div className="flex flex-col gap-1 self-end pb-1">
              <label className="flex items-center gap-2 cursor-pointer select-none text-sm text-gray-600">
                <input type="checkbox" className="w-4 h-4 rounded accent-blue-600"
                  checked={loadEnrichTd}
                  disabled={loadingTicker}
                  onChange={e => setLoadEnrichTd(e.target.checked)} />
                Enrich from TreasuryDirect
              </label>
            </div>

            <button
              onClick={handleLoadTicker}
              disabled={loadingTicker || !loadTicker.trim()}
              className="btn-primary text-sm self-end">
              {loadingTicker ? 'Fetching…' : '🌐 Fetch & Load'}
            </button>
          </div>

          {/* Time estimate */}
          {!loadingTicker && !loadResult && (
            <p className="text-xs text-gray-400 italic">
              TreasuryDirect enrichment adds ~0.12 s per bond (VGLT ≈ 96 bonds → ~25 s total).
              Progress streams live below.
            </p>
          )}

          {loadError && (
            <div className="rounded-lg bg-red-50 border border-red-200 p-3 text-sm text-red-700">
              <strong>Error:</strong> {loadError}
            </div>
          )}

          {/* Live progress log */}
          {(loadingTicker || loadLog.length > 0) && (
            <div className="rounded-lg border border-gray-200 bg-gray-950 p-3">
              <div className="flex items-center justify-between mb-2">
                <span className="text-xs font-medium text-gray-400 uppercase tracking-wide">
                  Pipeline log
                </span>
                {loadingTicker && (
                  <span className="inline-flex items-center gap-1.5 text-xs text-blue-400">
                    <span className="inline-block w-2 h-2 rounded-full bg-blue-400 animate-pulse" />
                    Running…
                  </span>
                )}
              </div>
              <div
                ref={loadLogRef}
                className="font-mono text-xs text-green-400 space-y-0.5 max-h-56 overflow-y-auto"
              >
                {loadLog.map((msg, i) => (
                  <div key={i} className="leading-snug">{msg}</div>
                ))}
                {loadingTicker && (
                  <div className="text-gray-500 animate-pulse">▌</div>
                )}
              </div>
            </div>
          )}

          {/* Success summary */}
          {loadResult && (
            <div className="rounded-lg bg-green-50 border border-green-200 p-4 space-y-3">
              <div className="flex items-center gap-2">
                <span className="text-green-700 font-semibold text-sm">
                  ✓ {loadResult.success} bonds loaded into portfolio{' '}
                  <span className="font-mono">{loadResult.portfolio}</span>
                </span>
                {loadResult.errors > 0 && (
                  <span className="text-amber-600 text-xs">({loadResult.errors} errors)</span>
                )}
                {loadResult.skipped > 0 && (
                  <span className="text-gray-400 text-xs">({loadResult.skipped} skipped — no maturity date)</span>
                )}
              </div>

              <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
                {[
                  { label: 'Fund',        value: loadResult.fund_name },
                  { label: 'Period end',  value: loadResult.report_date },
                  { label: 'Accession',   value: loadResult.accession },
                  { label: 'Bonds',       value: `${loadResult.success} / ${loadResult.total}` },
                ].map(({ label, value }) => (
                  <div key={label} className="bg-white rounded-lg border border-green-100 p-2">
                    <div className="text-xs text-gray-400 font-medium">{label}</div>
                    <div className="text-sm text-gray-800 font-mono truncate" title={value}>{value}</div>
                  </div>
                ))}
              </div>

              <div className="flex gap-3 pt-1">
                <button
                  className="btn-primary text-sm"
                  onClick={() => setTab('price')}>
                  🧮 Price this portfolio →
                </button>
                <button
                  className="btn-secondary text-sm"
                  onClick={() => { setPortfolio(loadResult.portfolio); setTab('list') }}>
                  📋 View positions →
                </button>
              </div>
            </div>
          )}
        </div>
      )}

      {/* ── Import tab ── */}
      {tab === 'import' && (
        <div className="card space-y-4">
          <h3 className="text-base font-semibold text-gray-800">Import Positions from CSV</h3>
          <p className="text-sm text-gray-500">
            Upload a CSV file with bond and position data.  Download the template to see the required columns.
          </p>

          <div className="flex gap-3 flex-wrap">
            <a href={api.positionCsvTemplate()}
               download="bond_positions_template.csv"
               className="btn-secondary text-sm">
              ⬇ Download Template
            </a>
            <button onClick={() => fileRef.current?.click()}
              className="btn-primary text-sm" disabled={uploading}>
              {uploading ? 'Uploading…' : '📁 Choose CSV File'}
            </button>
            <input ref={fileRef} type="file" accept=".csv"
              className="hidden" onChange={handleUpload} />
          </div>

          {uploadStatus && (
            <div className="rounded-lg bg-green-50 border border-green-200 p-4 text-sm space-y-2">
              <div className="font-semibold text-green-800">
                ✓ Import complete — {uploadStatus.success} of {uploadStatus.total} rows saved
                {uploadStatus.errors > 0 && ` (${uploadStatus.errors} errors)`}
              </div>
              {uploadStatus.errors > 0 && (
                <div className="mt-2 max-h-40 overflow-auto text-xs">
                  {uploadStatus.rows
                    .filter(r => r.err)
                    .map(r => (
                      <div key={r.row_num} className="text-red-600">
                        Row {r.row_num}: {r.err}
                      </div>
                    ))}
                </div>
              )}
            </div>
          )}

          <div className="border border-gray-200 rounded-lg p-4 bg-gray-50">
            <p className="text-xs font-semibold text-gray-500 uppercase mb-2">Column reference</p>
            <p className="text-xs text-gray-600 font-mono leading-relaxed">
              bond_type · label · isin · cusip · ticker · issue_date · maturity_date ·
              face_amount · redemption · settlement_days · coupon_rate · frequency ·
              day_count · business_day_convention · real_coupon_rate · base_cpi ·
              observation_lag_months · portfolio_name · position_date · quantity ·
              pricing_mode · flat_rate · purchase_date · purchase_clean_price ·
              purchase_real_clean_price · purchase_inflation_factor · current_cpi ·
              flat_inflation_rate · real_discount_rate · notes
            </p>
          </div>
        </div>
      )}

      {/* ── Price tab ── */}
      {tab === 'price' && (
        <div className="card space-y-4">
          <h3 className="text-base font-semibold text-gray-800">Price Portfolio</h3>

          {/* Controls */}
          <div className="flex gap-3 flex-wrap items-end">
            {/* Portfolio selector */}
            <div className="flex flex-col gap-1">
              <label className="text-xs text-gray-500 font-medium">Portfolio</label>
              <select className="select text-sm"
                value={pricePortfolio || portfolioFilter}
                onChange={e => { setPricePortfolio(e.target.value); setPriceResult(null) }}>
                <option value="">— choose —</option>
                {portfolios.map(p => <option key={p}>{p}</option>)}
              </select>
            </div>

            {/* Valuation date */}
            <div className="flex flex-col gap-1">
              <label className="text-xs text-gray-500 font-medium">Valuation Date</label>
              <input type="date" className="input text-sm"
                value={priceDate}
                onChange={e => { setPriceDate(e.target.value); setPriceResult(null) }} />
            </div>

            {/* Yield override */}
            <div className="flex flex-col gap-1">
              <label className="text-xs text-gray-500 font-medium">Yield Override (decimal, optional)</label>
              <input type="number" step="0.0001" min="0" max="1" className="input text-sm w-40"
                placeholder="e.g. 0.045"
                value={yieldOverride}
                onChange={e => {
                  setYieldOverride(e.target.value)
                  // Scenario analysis shouldn't write to history by default
                  if (e.target.value !== '') setSaveToHistory(false)
                  else setSaveToHistory(true)
                  setPriceResult(null)
                }} />
            </div>

            {/* Save toggle */}
            <div className="flex flex-col gap-1 self-end pb-1">
              <label className="flex items-center gap-2 cursor-pointer select-none text-sm text-gray-600">
                <input type="checkbox" className="w-4 h-4 rounded accent-blue-600"
                  checked={saveToHistory}
                  onChange={e => setSaveToHistory(e.target.checked)} />
                Save to history
              </label>
            </div>

            <button onClick={handleReprice} disabled={pricing}
              className="btn-primary text-sm self-end">
              {pricing ? 'Pricing…' : '🧮 Run Pricer'}
            </button>
          </div>

          {priceError && (
            <div className="rounded-lg bg-red-50 border border-red-200 p-3 text-sm text-red-700">
              <strong>Error:</strong> {priceError}
            </div>
          )}

          {/* Portfolio summary */}
          {priceResult && (
            <>
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
                {[
                  { label: 'Portfolio NPV',   value: `$${Number(priceResult.portfolio.total_npv).toLocaleString(undefined, { maximumFractionDigits: 0 })}` },
                  { label: 'Total DV01',      value: `$${Number(priceResult.portfolio.total_dv01).toLocaleString(undefined, { maximumFractionDigits: 0 })}` },
                  { label: 'Wtd Avg Dur',     value: `${Number(priceResult.portfolio.wavg_modified_duration).toFixed(4)} yrs` },
                  { label: 'Wtd Avg YTM',     value: `${(Number(priceResult.portfolio.wavg_ytm) * 100).toFixed(4)} %` },
                ].map(({ label, value }) => (
                  <div key={label} className="rounded-xl bg-blue-50 border border-blue-100 p-3 text-center">
                    <div className="text-xs text-blue-500 font-medium uppercase tracking-wide">{label}</div>
                    <div className="text-lg font-bold text-blue-800 mt-1">{value}</div>
                  </div>
                ))}
              </div>

              <div className="flex gap-4 text-xs text-gray-500 flex-wrap items-center">
                <span>Priced on: <strong>{priceResult.price_date}</strong></span>
                <span>{priceResult.portfolio.bond_count} bonds priced</span>
                {priceResult.portfolio.error_count > 0 && (
                  <span className="text-amber-600">{priceResult.portfolio.error_count} errors</span>
                )}
                {yieldOverride !== '' && (
                  <span className="text-indigo-600">Yield override: {(parseFloat(yieldOverride) * 100).toFixed(3)} %</span>
                )}
                {priceResult.ch_saved && (
                  <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-green-100 text-green-700 font-medium">
                    ✓ Saved to ClickHouse
                  </span>
                )}
                {priceResult.ch_error && (
                  <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-amber-100 text-amber-700 font-medium"
                        title={priceResult.ch_error}>
                    ⚠ ClickHouse unavailable
                  </span>
                )}
                {!priceResult.ch_saved && !priceResult.ch_error && (
                  <span className="text-gray-400 italic">not saved (scenario run)</span>
                )}
              </div>

              {/* Per-bond results table */}
              <div className="overflow-auto">
                <table className="w-full text-xs">
                  <thead className="bg-gray-50">
                    <tr>
                      {['Label / CUSIP','Type','Qty','Clean','Dirty','YTM','Mod Dur','DV01','NPV',''].map(h => (
                        <th key={h} className="text-left px-2 py-2 text-gray-500 font-medium uppercase tracking-wide whitespace-nowrap">{h}</th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {priceResult.bonds.map((b, i) => (
                      <tr key={b.position_id ?? i}
                          className={`${i % 2 === 0 ? 'bg-white' : 'bg-gray-50'} ${b.error ? 'opacity-50' : ''}`}>
                        <td className="px-2 py-1.5">
                          <div className="font-medium text-gray-800 truncate max-w-40">{b.label}</div>
                          {b.cusip && <div className="text-gray-400 font-mono">{b.cusip}</div>}
                        </td>
                        <td className="px-2 py-1.5">
                          <Badge
                            text={b.bond_type}
                            color={b.bond_type === 'tips' ? 'amber' : b.bond_type === 'zero' ? 'green' : 'blue'}
                          />
                        </td>
                        <td className="px-2 py-1.5 font-mono text-right">{Number(b.quantity).toLocaleString()}</td>
                        {b.error ? (
                          <td className="px-2 py-1.5 text-red-500 text-xs" colSpan={6}>{b.error}</td>
                        ) : (
                          <>
                            <td className="px-2 py-1.5 font-mono text-right">{fmtNum(b.clean_price, 4)}</td>
                            <td className="px-2 py-1.5 font-mono text-right">{fmtNum(b.dirty_price, 4)}</td>
                            <td className="px-2 py-1.5 font-mono text-right">{fmtPct(b.ytm)}</td>
                            <td className="px-2 py-1.5 font-mono text-right">{fmtNum(b.modified_duration, 4)}</td>
                            <td className="px-2 py-1.5 font-mono text-right">${Number(b.dv01).toLocaleString(undefined, { maximumFractionDigits: 0 })}</td>
                            <td className="px-2 py-1.5 font-mono text-right">${Number(b.npv).toLocaleString(undefined, { maximumFractionDigits: 0 })}</td>
                          </>
                        )}
                        <td className="px-2 py-1.5 text-gray-300 text-center">
                          {fmtDate(b.maturity_date)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                  <tfoot className="border-t border-gray-200 bg-gray-100 font-semibold text-gray-700">
                    <tr>
                      <td className="px-2 py-2" colSpan={2}>Portfolio Total</td>
                      <td className="px-2 py-2 font-mono text-right">
                        {Number(priceResult.portfolio.total_face_value).toLocaleString()}
                      </td>
                      <td colSpan={4} className="px-2 py-2 font-mono text-right text-xs text-gray-500">
                        WAvg Dur {priceResult.portfolio.wavg_modified_duration}
                      </td>
                      <td className="px-2 py-2 font-mono text-right">
                        ${Number(priceResult.portfolio.total_dv01).toLocaleString(undefined, { maximumFractionDigits: 0 })}
                      </td>
                      <td className="px-2 py-2 font-mono text-right">
                        ${Number(priceResult.portfolio.total_npv).toLocaleString(undefined, { maximumFractionDigits: 0 })}
                      </td>
                      <td />
                    </tr>
                  </tfoot>
                </table>
              </div>
            </>
          )}
        </div>
      )}

      {/* Detail modal */}
      <PositionDetail pos={selected} onClose={() => setSelected(null)} />

      {/* Delete confirmation */}
      {deleteId && (
        <div className="fixed inset-0 bg-black/40 z-50 flex items-center justify-center"
             onClick={() => setDeleteId(null)}>
          <div className="bg-white rounded-xl shadow-xl p-6 max-w-sm w-full mx-4"
               onClick={e => e.stopPropagation()}>
            <p className="text-gray-800 font-medium mb-4">
              Delete position #{deleteId}?  This cannot be undone.
            </p>
            <div className="flex gap-3 justify-end">
              <button onClick={() => setDeleteId(null)} className="btn-secondary text-sm">Cancel</button>
              <button onClick={() => handleDelete(deleteId)}
                className="px-4 py-2 text-sm font-medium bg-red-600 text-white rounded-lg hover:bg-red-700">
                Delete
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
