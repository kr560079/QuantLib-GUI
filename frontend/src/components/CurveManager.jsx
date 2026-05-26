/**
 * CurveManager — manage saved yield curves (definitions + quotes + snapshots).
 *
 * Workflow:
 *  1. View / create / delete named curves
 *  2. Edit quotes for a curve (deposit rates, swap rates, bond prices)
 *  3. Upload quotes from CSV
 *  4. Build a curve using saved quotes → calls bootstrap / fit endpoint
 *  5. Save the built curve snapshot to PostgreSQL
 *  6. Browse saved snapshots and their point data
 */

import { useState, useEffect, useRef } from 'react'
import { api } from '../api/client'
import CurveChart from './CurveChart'

// ── Helpers ──────────────────────────────────────────────────────────────────

const fmt = (v, dp = 6) => v != null ? Number(v).toFixed(dp) : '—'

// ── Quote row editor ──────────────────────────────────────────────────────────

const EMPTY_DEPOSIT = { instrument_type: 'deposit', term: '', rate: '', quote_date: '' }
const EMPTY_SWAP    = { instrument_type: 'swap',    term: '', rate: '', quote_date: '' }
const EMPTY_BOND    = { instrument_type: 'bond', maturity_date: '', coupon_rate: '', price: '100', frequency: 'Semiannual', quote_date: '' }

function QuoteTable ({ rows, setRows }) {
  const today = new Date().toISOString().slice(0, 10)
  const upd = (i, k, v) => setRows(r => r.map((row, j) => j === i ? { ...row, [k]: v } : row))
  const del = (i) => setRows(r => r.filter((_, j) => j !== i))

  return (
    <div className="overflow-auto">
      <table className="w-full text-xs">
        <thead>
          <tr className="border-b border-gray-100">
            <th className="text-left py-1.5 px-2 text-gray-400 font-medium">Type</th>
            <th className="text-left py-1.5 px-2 text-gray-400 font-medium">Term / Maturity</th>
            <th className="text-left py-1.5 px-2 text-gray-400 font-medium">Rate / Coupon</th>
            <th className="text-left py-1.5 px-2 text-gray-400 font-medium">Price</th>
            <th className="text-left py-1.5 px-2 text-gray-400 font-medium">Freq</th>
            <th className="text-left py-1.5 px-2 text-gray-400 font-medium">Quote Date</th>
            <th className="w-6" />
          </tr>
        </thead>
        <tbody>
          {rows.map((row, i) => (
            <tr key={i} className="border-b border-gray-50">
              <td className="py-1 px-1">
                <span className={`px-1.5 py-0.5 rounded text-xs font-medium ${
                  row.instrument_type === 'deposit' ? 'bg-blue-50 text-blue-700'
                  : row.instrument_type === 'swap'  ? 'bg-emerald-50 text-emerald-700'
                  : 'bg-amber-50 text-amber-700'
                }`}>{row.instrument_type}</span>
              </td>
              <td className="py-1 px-1">
                {row.instrument_type === 'bond' ? (
                  <input type="date" className="input text-xs w-32"
                    value={row.maturity_date || ''}
                    onChange={e => upd(i, 'maturity_date', e.target.value)} />
                ) : (
                  <input className="input text-xs w-16" placeholder="3M"
                    value={row.term || ''}
                    onChange={e => upd(i, 'term', e.target.value)} />
                )}
              </td>
              <td className="py-1 px-1">
                <input className="input text-xs font-mono w-24"
                  placeholder={row.instrument_type === 'bond' ? '0.040' : '0.0350'}
                  value={row.instrument_type === 'bond' ? (row.coupon_rate || '') : (row.rate || '')}
                  onChange={e => upd(i, row.instrument_type === 'bond' ? 'coupon_rate' : 'rate', e.target.value)} />
              </td>
              <td className="py-1 px-1">
                {row.instrument_type === 'bond' ? (
                  <input className="input text-xs font-mono w-20"
                    value={row.price || ''} placeholder="100"
                    onChange={e => upd(i, 'price', e.target.value)} />
                ) : <span className="text-gray-300 px-2">—</span>}
              </td>
              <td className="py-1 px-1">
                {row.instrument_type === 'bond' ? (
                  <select className="select text-xs"
                    value={row.frequency || 'Semiannual'}
                    onChange={e => upd(i, 'frequency', e.target.value)}>
                    {['Annual','Semiannual','Quarterly'].map(f => <option key={f}>{f}</option>)}
                  </select>
                ) : <span className="text-gray-300 px-2">—</span>}
              </td>
              <td className="py-1 px-1">
                <input type="date" className="input text-xs w-32"
                  value={row.quote_date || today}
                  onChange={e => upd(i, 'quote_date', e.target.value)} />
              </td>
              <td className="py-1 px-1">
                <button onClick={() => del(i)} className="text-gray-300 hover:text-red-500 text-lg leading-none">×</button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <div className="flex gap-2 mt-2">
        <button onClick={() => setRows(r => [...r, { ...EMPTY_DEPOSIT, quote_date: today }])}
          className="text-xs text-blue-600 hover:underline">+ Deposit</button>
        <button onClick={() => setRows(r => [...r, { ...EMPTY_SWAP, quote_date: today }])}
          className="text-xs text-emerald-600 hover:underline">+ Swap</button>
        <button onClick={() => setRows(r => [...r, { ...EMPTY_BOND, quote_date: today }])}
          className="text-xs text-amber-600 hover:underline">+ Bond</button>
      </div>
    </div>
  )
}

// ── Snapshot viewer ───────────────────────────────────────────────────────────

function SnapshotViewer ({ snapshot, onClose }) {
  if (!snapshot) return null
  const [visible, setVisible] = useState({ zero: true, forward: true, discount: false })

  return (
    <div className="fixed inset-0 bg-black/40 z-50 flex items-center justify-center p-4"
         onClick={onClose}>
      <div className="bg-white rounded-2xl shadow-2xl max-w-4xl w-full p-6 overflow-auto max-h-[90vh]"
           onClick={e => e.stopPropagation()}>
        <div className="flex items-center justify-between mb-4">
          <div>
            <h3 className="text-base font-bold text-gray-900">{snapshot.curve_name}</h3>
            <p className="text-xs text-gray-400">
              {snapshot.snapshot_type} · {snapshot.reference_date} · saved {new Date(snapshot.created_at).toLocaleString()}
            </p>
          </div>
          <button onClick={onClose} className="text-gray-400 hover:text-gray-600 text-2xl leading-none">×</button>
        </div>

        {snapshot.fit_parameters && (
          <div className="mb-3 flex flex-wrap gap-2">
            {Object.entries(snapshot.fit_parameters).map(([k, v]) => (
              <span key={k} className="text-xs bg-gray-100 text-gray-600 px-2 py-0.5 rounded-full font-mono">
                {k} = {Number(v).toFixed(6)}
              </span>
            ))}
          </div>
        )}

        {snapshot.points?.length > 0 && (
          <>
            <div className="flex gap-3 text-xs mb-3">
              {[['zero','Zero Rate','bg-blue-500'],['forward','3M Fwd','bg-emerald-500'],['discount','Discount','bg-red-500']].map(([k,l,c]) => (
                <button key={k} onClick={() => setVisible(v => ({ ...v, [k]: !v[k] }))}
                  className={`flex items-center gap-1 px-2 py-1 rounded-full border transition-colors ${visible[k] ? 'border-transparent' : 'border-gray-200 opacity-40'}`}>
                  <span className={`w-2 h-2 rounded-full ${c}`} />
                  {l}
                </button>
              ))}
            </div>
            <CurveChart data={snapshot.points} visible={visible} />
            <div className="mt-4 overflow-auto max-h-64">
              <table className="w-full text-xs">
                <thead className="bg-gray-50 sticky top-0">
                  <tr>
                    {['Tenor','Date','Years','Zero Rate','3M Fwd','Discount'].map(h => (
                      <th key={h} className="text-left px-2 py-1.5 text-gray-500 font-medium">{h}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {snapshot.points.map((p, i) => (
                    <tr key={i} className={i % 2 ? 'bg-gray-50' : ''}>
                      <td className="px-2 py-1 font-semibold text-blue-700">{p.tenor}</td>
                      <td className="px-2 py-1 font-mono">{p.target_date || p.date}</td>
                      <td className="px-2 py-1 font-mono">{Number(p.years).toFixed(2)}</td>
                      <td className="px-2 py-1 font-mono text-blue-700">{Number(p.zero_rate).toFixed(4)} %</td>
                      <td className="px-2 py-1 font-mono text-emerald-700">{Number(p.forward_rate).toFixed(4)} %</td>
                      <td className="px-2 py-1 font-mono text-red-700">{Number(p.discount_factor).toFixed(6)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </>
        )}
      </div>
    </div>
  )
}

// ── Main component ────────────────────────────────────────────────────────────

export default function CurveManager () {
  const [curves, setCurves]           = useState([])
  const [loading, setLoading]         = useState(false)
  const [error, setError]             = useState(null)
  const [view, setView]               = useState('library')  // 'library' | 'editor' | 'new'
  const [activeCurve, setActiveCurve] = useState(null)
  const [quotes, setQuotes]           = useState([])
  const [quotesSaved, setQuotesSaved] = useState(false)

  // New curve form
  const [newName, setNewName]     = useState('')
  const [newType, setNewType]     = useState('bootstrap')

  // Build results
  const [building, setBuilding]   = useState(false)
  const [buildResult, setBuildResult] = useState(null)
  const [buildMeta, setBuildMeta]     = useState(null)
  const [buildError, setBuildError]   = useState(null)
  const [buildDate, setBuildDate]     = useState(new Date().toISOString().slice(0, 10))
  const [interpolation, setInterp]    = useState('LogLinear')
  const [fitMethod, setFitMethod]     = useState('NelsonSiegel')
  const [saving, setSaving]       = useState(false)
  const [snapshotId, setSnapshotId]   = useState(null)

  // Snapshot viewer
  const [viewSnap, setViewSnap]   = useState(null)

  const fileRef = useRef()

  async function loadCurves () {
    setLoading(true); setError(null)
    try { setCurves(await api.listCurves()) }
    catch (e) { setError(e.message) }
    finally { setLoading(false) }
  }

  useEffect(() => { loadCurves() }, [])

  async function openEditor (curve) {
    setActiveCurve(curve)
    setBuildResult(null); setBuildMeta(null); setBuildError(null); setSnapshotId(null); setQuotesSaved(false)
    try {
      const qs = await api.getCurveQuotes(curve.curve_id)
      setQuotes(qs.map(q => ({
        instrument_type: q.instrument_type,
        term: q.term || '',
        rate: q.rate != null ? String(q.rate) : '',
        maturity_date: q.maturity_date ? String(q.maturity_date).slice(0,10) : '',
        coupon_rate: q.coupon_rate != null ? String(q.coupon_rate) : '',
        price: q.price != null ? String(q.price) : '100',
        frequency: q.frequency || 'Semiannual',
        quote_date: q.quote_date ? String(q.quote_date).slice(0,10) : '',
      })))
      setView('editor')
    } catch (e) { setError(e.message) }
  }

  async function createCurve () {
    if (!newName.trim()) return
    try {
      const c = await api.createCurve({ curve_name: newName.trim(), curve_type: newType })
      await loadCurves()
      setNewName(''); setView('library')
      // Immediately open editor for the new curve
      openEditor(c)
    } catch (e) { setError(e.message) }
  }

  async function saveQuotes () {
    if (!activeCurve) return
    try {
      const mapped = quotes.map(q => ({
        instrument_type: q.instrument_type,
        quote_date: q.quote_date || new Date().toISOString().slice(0,10),
        term: q.term || null,
        rate: q.rate !== '' ? parseFloat(q.rate) : null,
        maturity_date: q.maturity_date || null,
        coupon_rate: q.coupon_rate !== '' ? parseFloat(q.coupon_rate) : null,
        price: q.price !== '' ? parseFloat(q.price) : null,
        frequency: q.frequency || null,
      }))
      await api.setCurveQuotes(activeCurve.curve_id, { quotes: mapped, replace_all: true })
      setQuotesSaved(true)
    } catch (e) { setError(e.message) }
  }

  async function handleUploadQuotes (e) {
    const file = e.target.files?.[0]
    if (!file || !activeCurve) return
    try {
      await api.uploadCurveQuotesCsv(activeCurve.curve_id, file)
      // Reload quotes from server
      const qs = await api.getCurveQuotes(activeCurve.curve_id)
      setQuotes(qs.map(q => ({
        instrument_type: q.instrument_type,
        term: q.term || '', rate: q.rate != null ? String(q.rate) : '',
        maturity_date: q.maturity_date ? String(q.maturity_date).slice(0,10) : '',
        coupon_rate: q.coupon_rate != null ? String(q.coupon_rate) : '',
        price: q.price != null ? String(q.price) : '100',
        frequency: q.frequency || 'Semiannual',
        quote_date: q.quote_date ? String(q.quote_date).slice(0,10) : '',
      })))
      setQuotesSaved(true)
    } catch (err) { setError(err.message) }
    finally { e.target.value = '' }
  }

  async function buildCurve () {
    if (!activeCurve) return
    setBuilding(true); setBuildResult(null); setBuildMeta(null); setBuildError(null); setSnapshotId(null)
    try {
      const type = activeCurve.curve_type
      if (type === 'bootstrap') {
        const deposits = quotes
          .filter(q => q.instrument_type === 'deposit' && q.term && q.rate)
          .map(q => ({ term: q.term, rate: parseFloat(q.rate) }))
        const swaps = quotes
          .filter(q => q.instrument_type === 'swap' && q.term && q.rate)
          .map(q => ({ term: q.term, rate: parseFloat(q.rate) }))
        const data = await api.bootstrapCurve({ today: buildDate, deposits, swaps, interpolation })
        setBuildResult(data.points)
        setBuildMeta({ curve_type: data.curve_type, reference_date: data.reference_date })
      } else {
        const bonds = quotes
          .filter(q => q.instrument_type === 'bond' && q.maturity_date && q.coupon_rate)
          .map(q => ({
            maturity: q.maturity_date,
            coupon: parseFloat(q.coupon_rate),
            price: parseFloat(q.price || 100),
            frequency: q.frequency || 'Semiannual',
          }))
        const data = await api.fitCurve({ today: buildDate, bonds, method: fitMethod })
        setBuildResult(data.points)
        setBuildMeta({ curve_type: `Fitted / ${data.method}`, reference_date: data.reference_date,
                       parameters: data.parameters, iterations: data.iterations })
      }
    } catch (e) { setBuildError(e.message) }
    finally { setBuilding(false) }
  }

  async function saveSnapshot () {
    if (!buildResult || !activeCurve) return
    setSaving(true)
    try {
      const res = await api.saveCurveSnapshot(activeCurve.curve_id, {
        reference_date: buildMeta.reference_date,
        curve_type: buildMeta.curve_type,
        interpolation: activeCurve.curve_type === 'bootstrap' ? interpolation : null,
        fit_method: activeCurve.curve_type === 'fit' ? fitMethod : null,
        fit_parameters: buildMeta?.parameters ?? null,
        fit_iterations: buildMeta?.iterations ?? null,
        points: buildResult,
      })
      setSnapshotId(res.snapshot_id)
      await loadCurves()
    } catch (e) { setError(e.message) }
    finally { setSaving(false) }
  }

  async function deleteCurve (id) {
    try {
      await api.deleteCurve(id)
      await loadCurves()
      if (activeCurve?.curve_id === id) { setActiveCurve(null); setView('library') }
    } catch (e) { setError(e.message) }
  }

  async function viewLatest (curve) {
    try {
      const snap = await api.latestCurveSnapshot(curve.curve_id)
      setViewSnap(snap)
    } catch (e) { setError(e.message) }
  }

  const [visible] = useState({ zero: true, forward: true, discount: false })

  // ── Render ──────────────────────────────────────────────────────────────────

  return (
    <div className="space-y-4">
      {/* Header nav */}
      <div className="flex items-center justify-between flex-wrap gap-2">
        <h2 className="text-lg font-semibold text-gray-800">Curve Library</h2>
        <div className="flex gap-2 flex-wrap">
          <button onClick={() => setView('library')}
            className={`px-3 py-1.5 text-sm rounded-lg font-medium transition-colors ${view === 'library' ? 'bg-blue-600 text-white' : 'bg-gray-100 text-gray-600 hover:bg-gray-200'}`}>
            📚 Library
          </button>
          <button onClick={() => setView('new')}
            className={`px-3 py-1.5 text-sm rounded-lg font-medium transition-colors ${view === 'new' ? 'bg-blue-600 text-white' : 'bg-gray-100 text-gray-600 hover:bg-gray-200'}`}>
            ＋ New Curve
          </button>
          {activeCurve && (
            <button onClick={() => setView('editor')}
              className={`px-3 py-1.5 text-sm rounded-lg font-medium transition-colors ${view === 'editor' ? 'bg-blue-600 text-white' : 'bg-gray-100 text-gray-600 hover:bg-gray-200'}`}>
              ✏ {activeCurve.curve_name}
            </button>
          )}
        </div>
      </div>

      {error && (
        <div className="rounded-lg bg-red-50 border border-red-200 p-3 text-sm text-red-700">
          <strong>Error:</strong> {error}
          <button onClick={() => setError(null)} className="ml-2 text-red-500 hover:text-red-700">✕</button>
        </div>
      )}

      {/* ── Library view ── */}
      {view === 'library' && (
        <div className="card">
          {loading ? (
            <p className="text-gray-400 text-sm py-6 text-center">Loading…</p>
          ) : curves.length === 0 ? (
            <p className="text-gray-400 text-sm py-6 text-center italic">
              No saved curves.{' '}
              <button className="text-blue-600 hover:underline" onClick={() => setView('new')}>Create one</button>.
            </p>
          ) : (
            <table className="w-full text-sm">
              <thead className="bg-gray-50">
                <tr>
                  {['Name','Type','Last Built','Snapshot ID',''].map(h => (
                    <th key={h} className="text-left px-3 py-2 text-gray-500 font-medium text-xs uppercase tracking-wide">{h}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {curves.map((c, i) => (
                  <tr key={c.curve_id} className={i % 2 ? 'bg-gray-50' : 'bg-white'}>
                    <td className="px-3 py-2 font-medium text-gray-800">{c.curve_name}</td>
                    <td className="px-3 py-2">
                      <span className={`text-xs px-2 py-0.5 rounded-full font-medium ${c.curve_type === 'bootstrap' ? 'bg-blue-100 text-blue-700' : 'bg-purple-100 text-purple-700'}`}>
                        {c.curve_type}
                      </span>
                    </td>
                    <td className="px-3 py-2 font-mono text-gray-600 text-xs">
                      {c.last_built ? String(c.last_built).slice(0,10) : '—'}
                    </td>
                    <td className="px-3 py-2 font-mono text-gray-400 text-xs">
                      {c.snapshot_id ?? '—'}
                    </td>
                    <td className="px-3 py-2 flex gap-2">
                      <button onClick={() => openEditor(c)}
                        className="text-xs text-blue-600 hover:underline">Edit</button>
                      {c.snapshot_id && (
                        <button onClick={() => viewLatest(c)}
                          className="text-xs text-emerald-600 hover:underline">View</button>
                      )}
                      <button onClick={() => deleteCurve(c.curve_id)}
                        className="text-xs text-red-400 hover:text-red-600 hover:underline">Del</button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      )}

      {/* ── New curve view ── */}
      {view === 'new' && (
        <div className="card space-y-4 max-w-md">
          <h3 className="text-base font-semibold text-gray-800">Create Curve</h3>
          <div>
            <label className="label">Curve Name</label>
            <input className="input" placeholder="e.g. USD SOFR 2024-Q1"
              value={newName} onChange={e => setNewName(e.target.value)} />
          </div>
          <div>
            <label className="label">Type</label>
            <select className="select" value={newType} onChange={e => setNewType(e.target.value)}>
              <option value="bootstrap">Bootstrap (deposits + swaps)</option>
              <option value="fit">Parametric Fit (bond prices)</option>
            </select>
          </div>
          <button onClick={createCurve} className="btn-primary w-full" disabled={!newName.trim()}>
            Create →
          </button>
        </div>
      )}

      {/* ── Editor view ── */}
      {view === 'editor' && activeCurve && (
        <div className="grid grid-cols-1 xl:grid-cols-5 gap-6">
          {/* Left: quotes editor */}
          <div className="xl:col-span-2 card space-y-4">
            <div className="flex items-center justify-between">
              <h3 className="text-base font-semibold text-gray-800">{activeCurve.curve_name}</h3>
              <span className={`text-xs px-2 py-0.5 rounded-full font-medium ${activeCurve.curve_type === 'bootstrap' ? 'bg-blue-100 text-blue-700' : 'bg-purple-100 text-purple-700'}`}>
                {activeCurve.curve_type}
              </span>
            </div>

            <QuoteTable rows={quotes} setRows={setQuotes} />

            <div className="flex gap-2 flex-wrap pt-2 border-t border-gray-100">
              <button onClick={saveQuotes} className="btn-secondary text-xs">
                💾 Save Quotes
              </button>
              <button onClick={() => fileRef.current?.click()} className="btn-secondary text-xs">
                📁 Upload CSV
              </button>
              <input ref={fileRef} type="file" accept=".csv" className="hidden"
                onChange={handleUploadQuotes} />
              <a href={api.quoteCsvTemplate()} download="curve_quotes_template.csv"
                className="btn-secondary text-xs">⬇ Template</a>
            </div>
            {quotesSaved && <p className="text-xs text-green-600">✓ Quotes saved</p>}

            {/* Build controls */}
            <div className="border-t border-gray-100 pt-3 space-y-3">
              <p className="text-xs font-semibold text-gray-500 uppercase tracking-wide">Build</p>
              <div>
                <label className="label text-xs">Evaluation Date</label>
                <input type="date" className="input text-sm" value={buildDate}
                  onChange={e => setBuildDate(e.target.value)} />
              </div>
              {activeCurve.curve_type === 'bootstrap' && (
                <div>
                  <label className="label text-xs">Interpolation</label>
                  <select className="select text-sm" value={interpolation} onChange={e => setInterp(e.target.value)}>
                    <option value="LogLinear">Log-Linear (Discount)</option>
                    <option value="Linear">Linear (Zero Rates)</option>
                    <option value="CubicSpline">Cubic Spline (Zero Rates)</option>
                  </select>
                </div>
              )}
              {activeCurve.curve_type === 'fit' && (
                <div>
                  <label className="label text-xs">Fitting Method</label>
                  <select className="select text-sm" value={fitMethod} onChange={e => setFitMethod(e.target.value)}>
                    <option value="NelsonSiegel">Nelson-Siegel</option>
                    <option value="Svensson">Svensson</option>
                    <option value="ExponentialSplines">Exponential Splines</option>
                    <option value="CubicBSplines">Cubic B-Splines</option>
                    <option value="SimplePolynomial">Simple Polynomial</option>
                  </select>
                </div>
              )}
              <button onClick={buildCurve} disabled={building || quotes.length === 0}
                className="btn-primary w-full text-sm">
                {building ? 'Building…' : '⚡ Build Curve'}
              </button>
              {buildError && <p className="text-xs text-red-600">{buildError}</p>}
            </div>
          </div>

          {/* Right: chart + save */}
          <div className="xl:col-span-3 space-y-4">
            <div className="card">
              <div className="flex items-center justify-between mb-3">
                <div>
                  <h3 className="text-base font-semibold text-gray-800">Curve Output</h3>
                  {buildMeta && (
                    <p className="text-xs text-gray-400 mt-0.5">
                      {buildMeta.curve_type} · {buildMeta.reference_date}
                    </p>
                  )}
                </div>
                {buildResult && !snapshotId && (
                  <button onClick={saveSnapshot} disabled={saving}
                    className="btn-secondary text-xs px-3 py-1.5">
                    {saving ? 'Saving…' : '💾 Save Snapshot'}
                  </button>
                )}
                {snapshotId && (
                  <span className="text-xs text-green-600 font-medium">✓ Saved (snapshot #{snapshotId})</span>
                )}
              </div>

              {buildResult ? (
                <>
                  {buildMeta?.parameters && (
                    <div className="mb-3 flex flex-wrap gap-2">
                      {Object.entries(buildMeta.parameters).map(([k, v]) => (
                        <span key={k} className="text-xs bg-gray-100 text-gray-600 px-2 py-0.5 rounded-full font-mono">
                          {k} = {Number(v).toFixed(6)}
                        </span>
                      ))}
                      {buildMeta.iterations != null && (
                        <span className="text-xs bg-gray-100 text-gray-500 px-2 py-0.5 rounded-full">
                          {buildMeta.iterations} iterations
                        </span>
                      )}
                    </div>
                  )}
                  <CurveChart data={buildResult} visible={visible} />
                </>
              ) : (
                <p className="text-gray-400 text-sm italic py-8 text-center">
                  Save quotes and click "Build Curve" to see results.
                </p>
              )}
            </div>

            {buildResult && (
              <div className="card overflow-hidden">
                <h3 className="text-sm font-semibold text-gray-700 mb-3">Curve Data</h3>
                <div className="overflow-auto max-h-64">
                  <table className="w-full text-xs">
                    <thead className="bg-gray-50 sticky top-0">
                      <tr>
                        {['Tenor','Date','Years','Zero Rate','3M Fwd','Discount'].map(h => (
                          <th key={h} className="text-left px-2 py-1.5 text-gray-500 font-medium">{h}</th>
                        ))}
                      </tr>
                    </thead>
                    <tbody>
                      {buildResult.map((row, i) => (
                        <tr key={i} className={i % 2 ? 'bg-gray-50' : ''}>
                          <td className="px-2 py-1 font-semibold text-blue-700">{row.tenor}</td>
                          <td className="px-2 py-1 font-mono">{row.date}</td>
                          <td className="px-2 py-1 font-mono">{Number(row.years).toFixed(2)}</td>
                          <td className="px-2 py-1 font-mono text-blue-700">{Number(row.zero_rate).toFixed(4)} %</td>
                          <td className="px-2 py-1 font-mono text-emerald-700">{Number(row.forward_rate).toFixed(4)} %</td>
                          <td className="px-2 py-1 font-mono text-red-700">{Number(row.discount_factor).toFixed(6)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            )}
          </div>
        </div>
      )}

      {/* Snapshot viewer modal */}
      <SnapshotViewer snapshot={viewSnap} onClose={() => setViewSnap(null)} />
    </div>
  )
}
