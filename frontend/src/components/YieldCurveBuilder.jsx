import { useState } from 'react'
import { api } from '../api/client'
import CurveChart from './CurveChart'

const TODAY = new Date().toISOString().slice(0, 10)

const DEFAULT_DEPOSITS = [
  { term: '3M', rate: '0.0315' },
  { term: '6M', rate: '0.0338' },
]

const DEFAULT_SWAPS = [
  { term: '1Y', rate: '0.0295' },
  { term: '2Y', rate: '0.0320' },
  { term: '5Y', rate: '0.0370' },
  { term: '10Y', rate: '0.0420' },
  { term: '15Y', rate: '0.0433' },
  { term: '20Y', rate: '0.0438' },
  { term: '30Y', rate: '0.0440' },
]

const DEFAULT_FIT_BONDS = [
  { maturity: '', coupon: '0.020', price: '100', frequency: 'Annual' },
  { maturity: '', coupon: '0.030', price: '100', frequency: 'Annual' },
  { maturity: '', coupon: '0.040', price: '100', frequency: 'Annual' },
  { maturity: '', coupon: '0.045', price: '100', frequency: 'Annual' },
  { maturity: '', coupon: '0.050', price: '100', frequency: 'Annual' },
]

// Pre-fill maturities as today + N years
function defaultBonds () {
  const now = new Date()
  return DEFAULT_FIT_BONDS.map((b, i) => {
    const d = new Date(now)
    d.setFullYear(d.getFullYear() + (i + 1) * 5)
    return { ...b, maturity: d.toISOString().slice(0, 10) }
  })
}

function RateTable ({ rows, setRows, termLabel = 'Term', rateLabel = 'Rate (decimal)' }) {
  const update = (i, key, val) => {
    setRows(r => r.map((row, j) => j === i ? { ...row, [key]: val } : row))
  }
  const addRow = () => setRows(r => [...r, { term: '', rate: '' }])
  const delRow = (i) => setRows(r => r.filter((_, j) => j !== i))

  return (
    <div className="overflow-auto">
      <table className="w-full text-sm">
        <thead>
          <tr className="border-b border-gray-100">
            <th className="text-left py-1.5 px-2 text-gray-500 font-medium">{termLabel}</th>
            <th className="text-left py-1.5 px-2 text-gray-500 font-medium">{rateLabel}</th>
            <th className="w-8" />
          </tr>
        </thead>
        <tbody>
          {rows.map((row, i) => (
            <tr key={i} className="border-b border-gray-50">
              <td className="py-1 px-1">
                <input className="input text-xs" value={row.term}
                  onChange={e => update(i, 'term', e.target.value)} placeholder="e.g. 6M" />
              </td>
              <td className="py-1 px-1">
                <input className="input text-xs font-mono" value={row.rate}
                  onChange={e => update(i, 'rate', e.target.value)} placeholder="0.0350" />
              </td>
              <td className="py-1 px-1">
                <button type="button" onClick={() => delRow(i)}
                  className="text-gray-400 hover:text-red-500 text-lg leading-none">×</button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <button type="button" onClick={addRow}
        className="mt-2 text-xs text-blue-600 hover:underline">+ Add row</button>
    </div>
  )
}

function BondTable ({ rows, setRows }) {
  const update = (i, key, val) => {
    setRows(r => r.map((row, j) => j === i ? { ...row, [key]: val } : row))
  }
  const addRow = () => {
    const d = new Date(); d.setFullYear(d.getFullYear() + 10)
    setRows(r => [...r, { maturity: d.toISOString().slice(0, 10), coupon: '0.04', price: '100', frequency: 'Annual' }])
  }
  const delRow = (i) => setRows(r => r.filter((_, j) => j !== i))

  return (
    <div className="overflow-auto">
      <table className="w-full text-sm">
        <thead>
          <tr className="border-b border-gray-100">
            <th className="text-left py-1.5 px-1 text-gray-500 font-medium">Maturity</th>
            <th className="text-left py-1.5 px-1 text-gray-500 font-medium">Coupon</th>
            <th className="text-left py-1.5 px-1 text-gray-500 font-medium">Price</th>
            <th className="text-left py-1.5 px-1 text-gray-500 font-medium">Freq</th>
            <th className="w-8" />
          </tr>
        </thead>
        <tbody>
          {rows.map((row, i) => (
            <tr key={i} className="border-b border-gray-50">
              <td className="py-1 px-1"><input type="date" className="input text-xs"
                value={row.maturity} onChange={e => update(i, 'maturity', e.target.value)} /></td>
              <td className="py-1 px-1"><input className="input text-xs font-mono w-24"
                value={row.coupon} onChange={e => update(i, 'coupon', e.target.value)} /></td>
              <td className="py-1 px-1"><input className="input text-xs font-mono w-24"
                value={row.price} onChange={e => update(i, 'price', e.target.value)} /></td>
              <td className="py-1 px-1">
                <select className="select text-xs" value={row.frequency}
                  onChange={e => update(i, 'frequency', e.target.value)}>
                  {['Annual', 'Semiannual', 'Quarterly'].map(f => <option key={f}>{f}</option>)}
                </select>
              </td>
              <td className="py-1 px-1">
                <button type="button" onClick={() => delRow(i)}
                  className="text-gray-400 hover:text-red-500 text-lg leading-none">×</button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <button type="button" onClick={addRow}
        className="mt-2 text-xs text-blue-600 hover:underline">+ Add bond</button>
    </div>
  )
}

export default function YieldCurveBuilder () {
  const [mode, setMode] = useState('bootstrap')   // 'bootstrap' | 'fit'
  const [today, setToday] = useState(TODAY)
  const [interpolation, setInterpolation] = useState('LogLinear')
  const [fitMethod, setFitMethod] = useState('NelsonSiegel')
  const [deposits, setDeposits] = useState(DEFAULT_DEPOSITS)
  const [swaps, setSwaps] = useState(DEFAULT_SWAPS)
  const [fitBonds, setFitBonds] = useState(defaultBonds)

  const [result, setResult] = useState(null)
  const [meta, setMeta]     = useState(null)
  const [loading, setLoading] = useState(false)
  const [error, setError]     = useState(null)

  const [visible, setVisible] = useState({ zero: true, forward: true, discount: false })

  async function handleBuild (e) {
    e.preventDefault()
    setLoading(true); setError(null); setResult(null)
    try {
      if (mode === 'bootstrap') {
        const params = {
          today,
          interpolation,
          deposits: deposits.filter(d => d.term && d.rate).map(d => ({ term: d.term, rate: parseFloat(d.rate) })),
          swaps:    swaps.filter(s => s.term && s.rate).map(s => ({ term: s.term, rate: parseFloat(s.rate) })),
        }
        const data = await api.bootstrapCurve(params)
        setResult(data.points)
        setMeta({ type: data.curve_type, ref: data.reference_date })
      } else {
        const params = {
          today,
          method: fitMethod,
          bonds: fitBonds.filter(b => b.maturity && b.coupon).map(b => ({
            maturity:  b.maturity,
            coupon:    parseFloat(b.coupon),
            price:     parseFloat(b.price),
            frequency: b.frequency,
          })),
        }
        const data = await api.fitCurve(params)
        setResult(data.points)
        setMeta({ type: `Fitted / ${data.method}`, ref: data.reference_date,
                  iterations: data.iterations, parameters: data.parameters })
      }
    } catch (err) {
      setError(err.message)
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="space-y-6">
      {/* Top row: input + chart */}
      <div className="grid grid-cols-1 xl:grid-cols-5 gap-6">
        {/* Input panel (2 cols) */}
        <div className="xl:col-span-2 card">
          <h2 className="text-lg font-semibold text-gray-800 mb-4">Yield Curve Builder</h2>

          {/* Mode selector */}
          <div className="flex gap-2 mb-5">
            {[['bootstrap', 'Bootstrap'], ['fit', 'Parametric Fit']].map(([v, l]) => (
              <button key={v} type="button" onClick={() => { setMode(v); setResult(null); setError(null) }}
                className={`px-4 py-1.5 text-sm rounded-full font-medium transition-colors ${
                  mode === v ? 'bg-blue-600 text-white shadow' : 'bg-gray-100 text-gray-600 hover:bg-gray-200'}`}>
                {l}
              </button>
            ))}
          </div>

          <form onSubmit={handleBuild} className="space-y-5">
            <div>
              <label className="label">Evaluation Date</label>
              <input type="date" className="input" value={today} onChange={e => setToday(e.target.value)} />
            </div>

            {mode === 'bootstrap' ? (
              <>
                <div>
                  <label className="label">Interpolation</label>
                  <select className="select" value={interpolation} onChange={e => setInterpolation(e.target.value)}>
                    <option value="LogLinear">Log-Linear (Discount)</option>
                    <option value="Linear">Linear (Zero Rates)</option>
                    <option value="CubicSpline">Cubic Spline (Zero Rates)</option>
                  </select>
                </div>
                <div>
                  <label className="label">Deposit Rates</label>
                  <RateTable rows={deposits} setRows={setDeposits} />
                </div>
                <div>
                  <label className="label">Swap Rates</label>
                  <RateTable rows={swaps} setRows={setSwaps} />
                </div>
              </>
            ) : (
              <>
                <div>
                  <label className="label">Fitting Method</label>
                  <select className="select" value={fitMethod} onChange={e => setFitMethod(e.target.value)}>
                    <option value="NelsonSiegel">Nelson-Siegel</option>
                    <option value="Svensson">Svensson</option>
                    <option value="ExponentialSplines">Exponential Splines</option>
                    <option value="CubicBSplines">Cubic B-Splines</option>
                    <option value="SimplePolynomial">Simple Polynomial</option>
                  </select>
                </div>
                <div>
                  <label className="label">Bond Portfolio</label>
                  <BondTable rows={fitBonds} setRows={setFitBonds} />
                </div>
              </>
            )}

            <button type="submit" className="btn-primary w-full" disabled={loading}>
              {loading ? 'Building…' : 'Build Curve'}
            </button>
          </form>

          {error && (
            <div className="mt-4 rounded-lg bg-red-50 border border-red-200 p-3 text-sm text-red-700">
              <strong>Error:</strong> {error}
            </div>
          )}
        </div>

        {/* Chart panel (3 cols) */}
        <div className="xl:col-span-3 card">
          <div className="flex items-center justify-between mb-4">
            <div>
              <h2 className="text-lg font-semibold text-gray-800">Curve Chart</h2>
              {meta && (
                <p className="text-xs text-gray-500 mt-0.5">
                  {meta.type} · {meta.ref}
                  {meta.iterations != null && ` · ${meta.iterations} iterations`}
                </p>
              )}
            </div>
            {/* Series toggles */}
            <div className="flex gap-3 text-xs">
              {[
                { key: 'zero',     label: 'Zero Rate',    color: 'bg-blue-500' },
                { key: 'forward',  label: '3M Fwd',       color: 'bg-emerald-500' },
                { key: 'discount', label: 'Discount',     color: 'bg-red-500' },
              ].map(({ key, label, color }) => (
                <button key={key} type="button"
                  onClick={() => setVisible(v => ({ ...v, [key]: !v[key] }))}
                  className={`flex items-center gap-1 px-2 py-1 rounded-full border transition-colors ${
                    visible[key] ? 'border-transparent' : 'border-gray-200 opacity-40'}`}>
                  <span className={`w-2 h-2 rounded-full ${color}`} />
                  {label}
                </button>
              ))}
            </div>
          </div>
          <CurveChart data={result} visible={visible} />
        </div>
      </div>

      {/* Curve data table */}
      {result && (
        <div className="card overflow-hidden">
          <h3 className="text-sm font-semibold text-gray-700 mb-3">Curve Data</h3>
          {meta?.parameters && (
            <div className="mb-3 flex flex-wrap gap-2">
              {Object.entries(meta.parameters).map(([k, v]) => (
                <span key={k} className="text-xs bg-gray-100 text-gray-600 px-2 py-0.5 rounded-full font-mono">
                  {k} = {v.toFixed(6)}
                </span>
              ))}
            </div>
          )}
          <div className="overflow-auto">
            <table className="w-full text-sm">
              <thead className="bg-gray-50">
                <tr>
                  {['Tenor', 'Date', 'Years', 'Zero Rate', '3M Fwd Rate', 'Discount Factor'].map(h => (
                    <th key={h} className="text-left px-3 py-2 text-gray-500 font-medium text-xs uppercase tracking-wide">{h}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {result.map((row, i) => (
                  <tr key={i} className={i % 2 === 0 ? 'bg-white' : 'bg-gray-50'}>
                    <td className="px-3 py-2 font-semibold text-blue-700">{row.tenor}</td>
                    <td className="px-3 py-2 font-mono text-gray-600">{row.date}</td>
                    <td className="px-3 py-2 font-mono">{row.years.toFixed(2)}</td>
                    <td className="px-3 py-2 font-mono text-blue-700">{row.zero_rate.toFixed(4)} %</td>
                    <td className="px-3 py-2 font-mono text-emerald-700">{row.forward_rate.toFixed(4)} %</td>
                    <td className="px-3 py-2 font-mono text-red-700">{row.discount_factor.toFixed(6)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  )
}
