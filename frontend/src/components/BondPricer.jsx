import { useState } from 'react'
import { api } from '../api/client'

// ── Save-to-Portfolio modal ───────────────────────────────────────────────────

function SavePositionModal ({ bondType, form, onClose }) {
  const TODAY = new Date().toISOString().slice(0, 10)
  const [portfolio, setPortfolio] = useState('default')
  const [quantity, setQuantity]   = useState('')
  const [label, setLabel]         = useState('')
  const [isin, setIsin]           = useState('')
  const [cusip, setCusip]         = useState('')
  const [saving, setSaving]       = useState(false)
  const [saved, setSaved]         = useState(null)
  const [err, setErr]             = useState(null)

  async function handleSave () {
    if (!quantity) { setErr('Quantity is required'); return }
    setSaving(true); setErr(null)
    try {
      const body = {
        bond_type: bondType,
        label: label || null,
        isin: isin || null,
        cusip: cusip || null,
        issue_date: form.issue_date,
        maturity: form.maturity || form.maturity_date,
        face_amount: parseFloat(form.face_amount) || 100,
        redemption: parseFloat(form.redemption) || 100,
        settlement_days: parseInt(form.settlement_days) || 2,
        // fixed
        coupon_rate: form.coupon_rate ? parseFloat(form.coupon_rate) : null,
        frequency: form.frequency || null,
        day_count: form.day_count || null,
        business_day_convention: form.business_day_convention || null,
        // TIPS
        real_coupon_rate: form.real_coupon_rate ? parseFloat(form.real_coupon_rate) : null,
        base_cpi: form.base_cpi ? parseFloat(form.base_cpi) : null,
        observation_lag_months: form.observation_lag_months ? parseInt(form.observation_lag_months) : null,
        // position
        portfolio_name: portfolio,
        position_date: TODAY,
        quantity: parseFloat(quantity),
        pricing_mode: form.purchase_clean_price || form.purchase_real_clean_price ? 'market' : 'rate',
        flat_rate: form.flat_rate ? parseFloat(form.flat_rate) : null,
        purchase_date: form.purchase_date || null,
        purchase_clean_price: form.purchase_clean_price ? parseFloat(form.purchase_clean_price) : null,
        purchase_real_clean_price: form.purchase_real_clean_price ? parseFloat(form.purchase_real_clean_price) : null,
        purchase_inflation_factor: form.purchase_inflation_factor ? parseFloat(form.purchase_inflation_factor) : null,
        current_cpi: form.current_cpi ? parseFloat(form.current_cpi) : null,
        flat_inflation_rate: form.flat_inflation_rate ? parseFloat(form.flat_inflation_rate) : null,
        real_discount_rate: form.real_discount_rate ? parseFloat(form.real_discount_rate) : null,
      }
      const res = await api.savePosition(body)
      setSaved(res)
    } catch (e) { setErr(e.message) }
    finally { setSaving(false) }
  }

  return (
    <div className="fixed inset-0 bg-black/40 z-50 flex items-center justify-center p-4"
         onClick={onClose}>
      <div className="bg-white rounded-2xl shadow-2xl w-full max-w-sm p-6"
           onClick={e => e.stopPropagation()}>
        <h3 className="text-base font-bold text-gray-900 mb-4">💾 Save to Portfolio</h3>

        {saved ? (
          <div className="space-y-3">
            <div className="rounded-lg bg-green-50 border border-green-200 p-3 text-sm text-green-800">
              ✓ Position saved — bond #{saved.bond_id}, position #{saved.position_id}
            </div>
            <button onClick={onClose} className="btn-secondary w-full text-sm">Close</button>
          </div>
        ) : (
          <div className="space-y-3">
            <div>
              <label className="label text-xs">Portfolio Name</label>
              <input className="input text-sm" value={portfolio} onChange={e => setPortfolio(e.target.value)} placeholder="default" />
            </div>
            <div>
              <label className="label text-xs">Quantity (notional face amount)</label>
              <input type="number" className="input text-sm font-mono" value={quantity}
                onChange={e => setQuantity(e.target.value)} placeholder="e.g. 1000000" />
            </div>
            <div>
              <label className="label text-xs">Label / Nickname (optional)</label>
              <input className="input text-sm" value={label} onChange={e => setLabel(e.target.value)}
                placeholder="e.g. UST 4.5% Jan-2029" />
            </div>
            <div className="grid grid-cols-2 gap-2">
              <div>
                <label className="label text-xs">ISIN (optional)</label>
                <input className="input text-sm font-mono" value={isin} onChange={e => setIsin(e.target.value)} />
              </div>
              <div>
                <label className="label text-xs">CUSIP (optional)</label>
                <input className="input text-sm font-mono" value={cusip} onChange={e => setCusip(e.target.value)} />
              </div>
            </div>
            {err && <p className="text-xs text-red-600">{err}</p>}
            <div className="flex gap-2 pt-2">
              <button onClick={onClose} className="btn-secondary text-sm flex-1">Cancel</button>
              <button onClick={handleSave} disabled={saving || !quantity}
                className="btn-primary text-sm flex-1">
                {saving ? 'Saving…' : 'Save'}
              </button>
            </div>
          </div>
        )}
      </div>
    </div>
  )
}

const TODAY     = new Date().toISOString().slice(0, 10)
const YESTERDAY = new Date(Date.now() - 86400000).toISOString().slice(0, 10)
const IN_5Y     = new Date(Date.now() + 5  * 365.25 * 86400 * 1000).toISOString().slice(0, 10)
const IN_10Y    = new Date(Date.now() + 10 * 365.25 * 86400 * 1000).toISOString().slice(0, 10)
const IN_1Y     = new Date(Date.now() - 1  * 365.25 * 86400 * 1000).toISOString().slice(0, 10)

const INITIAL_FIXED = {
  today: TODAY, settlement_days: 2,
  issue_date: IN_1Y, maturity: IN_5Y,
  coupon_rate: 0.045, face_amount: 100, redemption: 100,
  frequency: 'Semiannual', day_count: 'ActualActual',
  business_day_convention: 'ModifiedFollowing',
  // rate mode
  flat_rate: 0.04,
  // secondary market mode
  purchase_date: YESTERDAY, purchase_clean_price: '',
}

const INITIAL_ZERO = {
  today: TODAY, settlement_days: 2,
  issue_date: IN_1Y, maturity: IN_5Y,
  face_amount: 100, redemption: 100,
  // rate mode
  flat_rate: 0.04,
  // secondary market mode
  purchase_date: YESTERDAY, purchase_clean_price: '',
}

const INITIAL_TIPS = {
  today: TODAY, settlement_days: 1,
  issue_date: IN_1Y, maturity: IN_10Y,
  real_coupon_rate: 0.00625, face_amount: 1000,
  base_cpi: 280.0, current_cpi: 315.0,
  flat_inflation_rate: 0.025,
  observation_lag_months: 3,
  // rate mode
  real_discount_rate: '',
  // secondary market mode
  purchase_date: YESTERDAY,
  purchase_real_clean_price: '',
  purchase_inflation_factor: '',
}

// ── Shared UI atoms ──────────────────────────────────────────────────────────

function MetricCard ({ label, value, highlight = false, tooltip = '' }) {
  return (
    <div className={`metric-card ${highlight ? 'ring-2 ring-amber-400 bg-amber-50' : ''}`}
         title={tooltip}>
      <div className="metric-label">{label}</div>
      <div className={`metric-value ${highlight ? 'text-amber-800' : ''}`}>
        {value ?? '—'}
      </div>
    </div>
  )
}

function Field ({ label, tooltip, children }) {
  return (
    <div>
      <label className="label" title={tooltip}>
        {label}{tooltip && <span className="ml-0.5 text-gray-400 cursor-help"> ℹ</span>}
      </label>
      {children}
    </div>
  )
}

// ── Shared date/amount fields ────────────────────────────────────────────────

function SharedDateFields ({ form, set }) {
  return (
    <>
      <Field label="Evaluation Date">
        <input type="date" className="input" value={form.today}
          onChange={e => set('today', e.target.value)} />
      </Field>
      <Field label="Settlement Days">
        <input type="number" min="0" max="10" className="input"
          value={form.settlement_days}
          onChange={e => set('settlement_days', e.target.value)} />
      </Field>
      <Field label="Issue Date">
        <input type="date" className="input" value={form.issue_date}
          onChange={e => set('issue_date', e.target.value)} />
      </Field>
      <Field label="Maturity Date">
        <input type="date" className="input" value={form.maturity}
          onChange={e => set('maturity', e.target.value)} />
      </Field>
    </>
  )
}

// ── Secondary market purchase fields ────────────────────────────────────────

function PurchaseFields ({ form, set, isTIPS }) {
  return (
    <>
      <Field label="Purchase / Settlement Date"
             tooltip="The settlement date printed on your trade confirmation">
        <input type="date" className="input" value={form.purchase_date}
          onChange={e => set('purchase_date', e.target.value)} />
      </Field>
      {isTIPS ? (
        <>
          <Field label="Purchase Real Clean Price (% of par)"
                 tooltip="The real clean price quoted on your TIPS confirm">
            <input type="number" step="0.001" min="0" className="input"
              value={form.purchase_real_clean_price} placeholder="e.g. 93.26"
              onChange={e => set('purchase_real_clean_price', e.target.value)} />
          </Field>
          <Field label="Inflation Factor (from confirm, optional)"
                 tooltip="The CPI factor printed on your confirm (e.g. 1.1250). Approximated from CPI data if blank.">
            <input type="number" step="0.00001" min="0" className="input"
              value={form.purchase_inflation_factor} placeholder="e.g. 1.1250"
              onChange={e => set('purchase_inflation_factor', e.target.value)} />
          </Field>
        </>
      ) : (
        <Field label="Purchase Clean Price (% of par)"
               tooltip="The clean price from your trade confirmation">
          <input type="number" step="0.001" min="0" className="input"
            value={form.purchase_clean_price} placeholder="e.g. 98.50"
            onChange={e => set('purchase_clean_price', e.target.value)} />
        </Field>
      )}
    </>
  )
}

// ── TIPS form ────────────────────────────────────────────────────────────────

function TIPSForm ({ form, setF, pricingMode, onSubmit, loading, error }) {
  return (
    <form onSubmit={onSubmit} className="space-y-4">
      <div className="grid grid-cols-2 gap-4">
        <SharedDateFields form={form} set={setF} />
        <Field label="Face Amount (USD)">
          <input type="number" step="100" className="input" value={form.face_amount}
            onChange={e => setF('face_amount', e.target.value)} />
        </Field>
        <Field label="Real Coupon Rate" tooltip="Decimal, e.g. 0.00625 for 0.625%">
          <input type="number" step="0.0001" min="0" max="0.2" className="input"
            value={form.real_coupon_rate}
            onChange={e => setF('real_coupon_rate', e.target.value)} />
        </Field>
        <Field label="Base CPI (at issue)" tooltip="CPI level on the reference/issue date">
          <input type="number" step="0.01" className="input" value={form.base_cpi}
            onChange={e => setF('base_cpi', e.target.value)} />
        </Field>
        <Field label="Current CPI" tooltip="Latest observed CPI">
          <input type="number" step="0.01" className="input" value={form.current_cpi}
            onChange={e => setF('current_cpi', e.target.value)} />
        </Field>
        <Field label="Expected Inflation" tooltip="Assumed annual inflation (decimal)">
          <input type="number" step="0.001" min="-0.1" max="0.5" className="input"
            value={form.flat_inflation_rate}
            onChange={e => setF('flat_inflation_rate', e.target.value)} />
        </Field>
        <Field label="Observation Lag (months)" tooltip="3 months for US TIPS">
          <input type="number" min="1" max="6" className="input"
            value={form.observation_lag_months}
            onChange={e => setF('observation_lag_months', e.target.value)} />
        </Field>

        {pricingMode === 'rate' ? (
          <Field label="Real Discount Rate" tooltip="Leave blank to use the coupon rate">
            <input type="number" step="0.0001" min="0" max="0.2" className="input"
              value={form.real_discount_rate} placeholder="same as coupon rate"
              onChange={e => setF('real_discount_rate', e.target.value)} />
          </Field>
        ) : (
          <PurchaseFields form={form} set={setF} isTIPS />
        )}
      </div>

      <button type="submit" className="btn-primary w-full mt-2" disabled={loading}>
        {loading ? 'Calculating…' : 'Price TIPS Bond'}
      </button>
      {error && <ErrorBanner msg={error} />}
    </form>
  )
}

// ── Fixed / Zero shared form ─────────────────────────────────────────────────

function StandardForm ({ bondType, fixedForm, setF, zeroForm, setZ, pricingMode, onSubmit, loading, error }) {
  const isFixed = bondType === 'fixed'
  const form    = isFixed ? fixedForm : zeroForm
  const set     = isFixed ? setF : setZ

  return (
    <form onSubmit={onSubmit} className="space-y-4">
      <div className="grid grid-cols-2 gap-4">
        <SharedDateFields form={form} set={set} />
        <Field label="Face Amount">
          <input type="number" step="0.01" className="input" value={form.face_amount}
            onChange={e => set('face_amount', e.target.value)} />
        </Field>
        <Field label="Redemption">
          <input type="number" step="0.01" className="input" value={form.redemption}
            onChange={e => set('redemption', e.target.value)} />
        </Field>

        {isFixed && (
          <>
            <Field label="Coupon Rate (decimal)">
              <input type="number" step="0.0001" min="0" max="1" className="input"
                value={fixedForm.coupon_rate}
                onChange={e => setF('coupon_rate', e.target.value)} />
            </Field>
            <Field label="Frequency">
              <select className="select" value={fixedForm.frequency}
                onChange={e => setF('frequency', e.target.value)}>
                {['Annual', 'Semiannual', 'Quarterly', 'Monthly'].map(f =>
                  <option key={f}>{f}</option>)}
              </select>
            </Field>
            <Field label="Day Count">
              <select className="select" value={fixedForm.day_count}
                onChange={e => setF('day_count', e.target.value)}>
                {['ActualActual', 'Actual360', 'Actual365', 'Thirty360'].map(d =>
                  <option key={d}>{d}</option>)}
              </select>
            </Field>
            <Field label="Business Day Convention">
              <select className="select" value={fixedForm.business_day_convention}
                onChange={e => setF('business_day_convention', e.target.value)}>
                {['ModifiedFollowing', 'Following', 'Unadjusted', 'Preceding'].map(c =>
                  <option key={c}>{c}</option>)}
              </select>
            </Field>
          </>
        )}

        {pricingMode === 'rate' ? (
          <Field label="Flat Discount Rate (decimal)">
            <input type="number" step="0.0001" min="0" max="1" className="input"
              value={form.flat_rate}
              onChange={e => set('flat_rate', e.target.value)} />
          </Field>
        ) : (
          <PurchaseFields form={form} set={set} isTIPS={false} />
        )}
      </div>

      <button type="submit" className="btn-primary w-full mt-2" disabled={loading}>
        {loading ? 'Calculating…' : 'Price Bond'}
      </button>
      {error && <ErrorBanner msg={error} />}
    </form>
  )
}

function ErrorBanner ({ msg }) {
  return (
    <div className="mt-3 rounded-lg bg-red-50 border border-red-200 p-3 text-sm text-red-700">
      <strong>Error:</strong> {msg}
    </div>
  )
}

// ── TIPS confirm JSON helpers ────────────────────────────────────────────────

function buildConfirmJSON (form) {
  return JSON.stringify({
    version:  '1.0',
    saved_at: new Date().toISOString(),
    bond: {
      issue_date:             form.issue_date,
      maturity:               form.maturity,
      real_coupon_rate:       parseFloat(form.real_coupon_rate),
      face_amount:            parseFloat(form.face_amount),
      base_cpi:               parseFloat(form.base_cpi),
      observation_lag_months: parseInt(form.observation_lag_months),
    },
    purchase: {
      settlement_days:           parseInt(form.settlement_days),
      purchase_date:             form.purchase_date,
      purchase_real_clean_price: form.purchase_real_clean_price !== ''
                                 ? parseFloat(form.purchase_real_clean_price) : null,
      purchase_inflation_factor: form.purchase_inflation_factor !== ''
                                 ? parseFloat(form.purchase_inflation_factor) : null,
      current_cpi:               parseFloat(form.current_cpi),
      flat_inflation_rate:       parseFloat(form.flat_inflation_rate),
    },
  }, null, 2)
}

function applyConfirmToForm (data, setTipsForm) {
  setTipsForm(f => ({
    ...f,
    issue_date:             data.bond.issue_date,
    maturity:               data.bond.maturity,
    real_coupon_rate:       data.bond.real_coupon_rate,
    face_amount:            data.bond.face_amount,
    base_cpi:               data.bond.base_cpi,
    observation_lag_months: data.bond.observation_lag_months,
    settlement_days:        data.purchase.settlement_days,
    purchase_date:          data.purchase.purchase_date,
    purchase_real_clean_price: data.purchase.purchase_real_clean_price ?? '',
    purchase_inflation_factor: data.purchase.purchase_inflation_factor ?? '',
    current_cpi:            data.purchase.current_cpi,
    flat_inflation_rate:    data.purchase.flat_inflation_rate,
  }))
}

// ── Main component ───────────────────────────────────────────────────────────

export default function BondPricer () {
  const [bondType, setBondType]       = useState('fixed')
  const [pricingMode, setPricingMode] = useState('rate')   // 'rate' | 'market'
  const [fixedForm, setFixedForm]     = useState(INITIAL_FIXED)
  const [zeroForm, setZeroForm]       = useState(INITIAL_ZERO)
  const [tipsForm, setTipsForm]       = useState(INITIAL_TIPS)
  const [result, setResult]           = useState(null)
  const [loading, setLoading]         = useState(false)
  const [error, setError]             = useState(null)
  const [saveMsg, setSaveMsg]         = useState('')
  const [showSavePos, setShowSavePos] = useState(false)

  const setF = (k, v) => { setFixedForm(f => ({ ...f, [k]: v })); setSaveMsg('') }
  const setZ = (k, v) => { setZeroForm(f => ({ ...f, [k]: v })); setSaveMsg('') }
  const setT = (k, v) => { setTipsForm(f => ({ ...f, [k]: v })); setSaveMsg('') }

  const resetResults = () => { setResult(null); setError(null) }

  const switchType = (t) => { setBondType(t); resetResults(); setSaveMsg('') }
  const switchMode = (m) => { setPricingMode(m); resetResults() }

  // ── TIPS confirm save ─────────────────────────────────────────────────────
  async function handleSaveConfirm () {
    const json = buildConfirmJSON(tipsForm)
    if (window.electronAPI?.saveTIPSConfirm) {
      // Electron: native save dialog
      const res = await window.electronAPI.saveTIPSConfirm(json)
      if (res.ok) {
        const name = res.filePath.replace(/.*[\\/]/, '')
        setSaveMsg(`✓ Saved: ${name}`)
      }
    } else {
      // Browser dev fallback: trigger download
      const blob = new Blob([json], { type: 'application/json' })
      const url  = URL.createObjectURL(blob)
      const a    = document.createElement('a')
      a.href     = url
      a.download = `tips-confirm-${tipsForm.purchase_date || 'draft'}.json`
      a.click()
      URL.revokeObjectURL(url)
      setSaveMsg('✓ Downloaded')
    }
  }

  // ── TIPS confirm load ─────────────────────────────────────────────────────
  async function handleLoadConfirm () {
    if (window.electronAPI?.loadTIPSConfirm) {
      // Electron: native open dialog
      const res = await window.electronAPI.loadTIPSConfirm()
      if (!res.ok) return
      if (res.error) { setError(`Load failed: ${res.error}`); return }
      applyConfirmToForm(res.data, setTipsForm)
      setBondType('tips'); setPricingMode('market'); resetResults()
      setSaveMsg('✓ Loaded')
    } else {
      // Browser dev fallback: hidden file input
      const input    = document.createElement('input')
      input.type     = 'file'
      input.accept   = '.json'
      input.onchange = (e) => {
        const file = e.target.files[0]; if (!file) return
        const reader = new FileReader()
        reader.onload = (ev) => {
          try {
            const data = JSON.parse(ev.target.result)
            applyConfirmToForm(data, setTipsForm)
            setBondType('tips'); setPricingMode('market'); resetResults()
            setSaveMsg('✓ Loaded')
          } catch { setError('Invalid confirm file — could not parse JSON.') }
        }
        reader.readAsText(file)
      }
      input.click()
    }
  }

  // Helpers for display
  const pct   = v => v != null ? (v * 100).toFixed(4) + ' %' : '—'
  const fmt   = v => v != null ? Number(v).toFixed(6) : '—'
  const money = v => v != null
    ? '$' + Number(v).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
    : '—'

  async function handleSubmit (e) {
    e.preventDefault()
    setLoading(true); resetResults()
    try {
      let data
      const isMarket = pricingMode === 'market'

      if (bondType === 'fixed') {
        const p = {
          ...fixedForm,
          coupon_rate:     parseFloat(fixedForm.coupon_rate),
          face_amount:     parseFloat(fixedForm.face_amount),
          redemption:      parseFloat(fixedForm.redemption),
          settlement_days: parseInt(fixedForm.settlement_days),
          flat_rate: isMarket ? null
                   : (fixedForm.flat_rate !== '' ? parseFloat(fixedForm.flat_rate) : null),
          purchase_clean_price: isMarket && fixedForm.purchase_clean_price !== ''
                                ? parseFloat(fixedForm.purchase_clean_price) : null,
          purchase_date: isMarket ? (fixedForm.purchase_date || null) : null,
        }
        data = await api.priceFixedBond(p)

      } else if (bondType === 'zero') {
        const p = {
          ...zeroForm,
          face_amount:     parseFloat(zeroForm.face_amount),
          redemption:      parseFloat(zeroForm.redemption),
          settlement_days: parseInt(zeroForm.settlement_days),
          flat_rate: isMarket ? null
                   : (zeroForm.flat_rate !== '' ? parseFloat(zeroForm.flat_rate) : null),
          purchase_clean_price: isMarket && zeroForm.purchase_clean_price !== ''
                                ? parseFloat(zeroForm.purchase_clean_price) : null,
          purchase_date: isMarket ? (zeroForm.purchase_date || null) : null,
        }
        data = await api.priceZeroBond(p)

      } else {
        // TIPS
        const p = {
          ...tipsForm,
          real_coupon_rate:    parseFloat(tipsForm.real_coupon_rate),
          face_amount:         parseFloat(tipsForm.face_amount),
          base_cpi:            parseFloat(tipsForm.base_cpi),
          current_cpi:         parseFloat(tipsForm.current_cpi),
          flat_inflation_rate: parseFloat(tipsForm.flat_inflation_rate),
          settlement_days:     parseInt(tipsForm.settlement_days),
          observation_lag_months: parseInt(tipsForm.observation_lag_months),
          real_discount_rate: isMarket ? null
            : (tipsForm.real_discount_rate !== '' ? parseFloat(tipsForm.real_discount_rate) : null),
          purchase_real_clean_price: isMarket && tipsForm.purchase_real_clean_price !== ''
            ? parseFloat(tipsForm.purchase_real_clean_price) : null,
          purchase_inflation_factor: isMarket && tipsForm.purchase_inflation_factor !== ''
            ? parseFloat(tipsForm.purchase_inflation_factor) : null,
          purchase_date: isMarket ? (tipsForm.purchase_date || null) : null,
        }
        data = await api.priceTIPSBond(p)
      }
      setResult(data)
    } catch (err) {
      setError(err.message)
    } finally {
      setLoading(false)
    }
  }

  const isTIPS    = bondType === 'tips'
  const isMarket  = pricingMode === 'market'
  const activeForm = bondType === 'tips' ? tipsForm
                   : bondType === 'fixed' ? fixedForm : zeroForm

  return (
    <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
      {/* ── Input panel ── */}
      <div className="card">
        <h2 className="text-lg font-semibold text-gray-800 mb-4">Bond Parameters</h2>

        {/* Bond type toggle */}
        <div className="flex gap-2 mb-3 flex-wrap">
          {[['fixed','Fixed Rate'], ['zero','Zero Coupon'], ['tips','TIPS 🏛️']].map(([v, l]) => (
            <button key={v} type="button" onClick={() => switchType(v)}
              className={`px-4 py-1.5 text-sm rounded-full font-medium transition-colors ${
                bondType === v
                  ? 'bg-blue-600 text-white shadow'
                  : 'bg-gray-100 text-gray-600 hover:bg-gray-200'
              }`}>
              {l}
            </button>
          ))}
        </div>

        {/* Pricing mode toggle */}
        <div className="flex gap-2 mb-5">
          {[['rate', '📊 By Discount Rate'], ['market', '🧾 By Purchase Price']].map(([v, l]) => (
            <button key={v} type="button" onClick={() => switchMode(v)}
              className={`px-3 py-1 text-xs rounded-full font-medium border transition-colors ${
                pricingMode === v
                  ? 'bg-indigo-600 text-white border-indigo-600 shadow-sm'
                  : 'bg-white text-gray-500 border-gray-300 hover:bg-gray-50'
              }`}>
              {l}
            </button>
          ))}
        </div>

        {/* TIPS confirm save / load toolbar */}
        {isTIPS && (
          <div className="flex items-center gap-2 mb-4 px-3 py-2 bg-gray-50 rounded-lg border border-gray-200">
            <button type="button" onClick={handleSaveConfirm}
              className="btn-secondary text-xs py-1 px-3 flex items-center gap-1"
              title="Save bond terms + purchase info to a JSON file">
              💾 Save Confirm
            </button>
            <button type="button" onClick={handleLoadConfirm}
              className="btn-secondary text-xs py-1 px-3 flex items-center gap-1"
              title="Load a previously saved TIPS confirm JSON">
              📂 Load Confirm
            </button>
            {saveMsg && (
              <span className="text-xs text-green-600 font-medium ml-1">{saveMsg}</span>
            )}
          </div>
        )}

        {isTIPS
          ? <TIPSForm form={tipsForm} setF={setT}
              pricingMode={pricingMode}
              onSubmit={handleSubmit} loading={loading} error={error} />
          : <StandardForm bondType={bondType}
              fixedForm={fixedForm} setF={setF}
              zeroForm={zeroForm}   setZ={setZ}
              pricingMode={pricingMode}
              onSubmit={handleSubmit} loading={loading} error={error} />
        }
      </div>

      {/* ── Results panel ── */}
      <div className="space-y-4">
        <div className="card">
          <div className="flex items-center justify-between mb-4">
            <h2 className="text-lg font-semibold text-gray-800">
              Results
              {isTIPS && result &&
                <span className="ml-2 text-xs bg-amber-100 text-amber-700 px-2 py-0.5 rounded-full">
                  Inflation-Linked
                </span>
              }
            </h2>
            {result && (
              <button
                onClick={() => setShowSavePos(true)}
                className="btn-secondary text-xs py-1 px-3 flex items-center gap-1"
                title="Save this bond as a position in the portfolio database">
                💾 Save to Portfolio
              </button>
            )}
          </div>

          {!result && !loading && (
            <p className="text-gray-400 text-sm italic">Enter parameters and click "Price Bond".</p>
          )}

          {/* Secondary market purchase badge */}
          {isMarket && result && (
            <div className="mb-4 px-3 py-2 bg-indigo-50 border border-indigo-200 rounded-lg text-xs text-indigo-700 flex items-center gap-2">
              <span>🧾</span>
              <span>
                Secondary market · purchased at{' '}
                <strong>
                  {isTIPS
                    ? activeForm.purchase_real_clean_price + ' (real)'
                    : activeForm.purchase_clean_price}
                </strong>
                {' '}on{' '}
                <strong>{activeForm.purchase_date}</strong>
                {' · analytics as of settlement date'}
              </span>
            </div>
          )}

          {/* Standard bond results */}
          {result && !isTIPS && (
            <div className="grid grid-cols-2 gap-3">
              <MetricCard label="NPV" value={fmt(result.npv)} />
              <MetricCard label="Clean Price" value={fmt(result.clean_price)} />
              <MetricCard label="Dirty Price" value={fmt(result.dirty_price)} />
              <MetricCard label="Accrued Interest" value={fmt(result.accrued_interest)} />
              <MetricCard label="Yield to Maturity" value={pct(result.ytm)} />
              <MetricCard label="Modified Duration" value={fmt(result.modified_duration)} />
              <MetricCard label="Convexity" value={fmt(result.convexity)} />
            </div>
          )}

          {/* TIPS results */}
          {result && isTIPS && (
            <div className="space-y-4">
              <div>
                <p className="text-xs font-semibold text-gray-400 uppercase tracking-wide mb-2">
                  Nominal (CPI-adjusted cashflows)
                </p>
                <div className="grid grid-cols-2 gap-3">
                  <MetricCard label="NPV" value={fmt(result.npv)} />
                  <MetricCard label="Nominal Clean Price" value={fmt(result.clean_price)} />
                  <MetricCard label="Nominal Dirty Price" value={fmt(result.dirty_price)} />
                  <MetricCard label="Accrued Interest" value={fmt(result.accrued_interest)} />
                  <MetricCard label="Modified Duration" value={fmt(result.modified_duration)} />
                  <MetricCard label="Convexity" value={fmt(result.convexity)} />
                </div>
              </div>
              <div>
                <p className="text-xs font-semibold text-amber-600 uppercase tracking-wide mb-2">
                  Inflation Metrics
                </p>
                <div className="grid grid-cols-2 gap-3">
                  <MetricCard label="Index Ratio" value={Number(result.index_ratio).toFixed(6)}
                    highlight tooltip="current_cpi / base_cpi (or factor from confirm)" />
                  <MetricCard label="Adj. Principal" value={money(result.inflation_adjusted_principal)}
                    highlight tooltip="face × index_ratio" />
                  <MetricCard label="Real Clean Price" value={fmt(result.real_clean_price)}
                    highlight tooltip="Nominal clean ÷ index_ratio" />
                  <MetricCard label="Real Dirty Price" value={fmt(result.real_dirty_price)} highlight />
                  <MetricCard label="Real YTM" value={pct(result.real_ytm)}
                    highlight tooltip="Fisher exact: (1+nom)/(1+infl)−1" />
                  <MetricCard label="Proj. Final Notional" value={money(result.projected_final_notional)}
                    highlight tooltip="Estimated redemption at maturity" />
                </div>
              </div>
            </div>
          )}
        </div>

        {/* Cashflows */}
        {result?.cashflows?.length > 0 && (
          <div className="card overflow-hidden">
            <h3 className="text-sm font-semibold text-gray-700 mb-3">
              Cash Flows
              {isTIPS &&
                <span className="ml-2 text-xs text-amber-600 font-normal">
                  (nominal, CPI-adjusted)
                </span>
              }
            </h3>
            <div className="overflow-auto max-h-64">
              <table className="w-full text-sm">
                <thead className="bg-gray-50 sticky top-0">
                  <tr>
                    <th className="text-left px-3 py-2 text-gray-500 font-medium">#</th>
                    <th className="text-left px-3 py-2 text-gray-500 font-medium">Date</th>
                    <th className="text-right px-3 py-2 text-gray-500 font-medium">Amount</th>
                  </tr>
                </thead>
                <tbody>
                  {result.cashflows.map((cf, i) => (
                    <tr key={i} className={i % 2 === 0 ? 'bg-white' : 'bg-gray-50'}>
                      <td className="px-3 py-1.5 text-gray-400">{i + 1}</td>
                      <td className="px-3 py-1.5 font-mono">{cf.date}</td>
                      <td className="px-3 py-1.5 text-right font-mono">
                        {Number(cf.amount).toFixed(4)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}
      </div>

      {/* Save-to-Portfolio modal */}
      {showSavePos && (
        <SavePositionModal
          bondType={bondType}
          form={isTIPS ? tipsForm : bondType === 'fixed' ? fixedForm : zeroForm}
          onClose={() => setShowSavePos(false)}
        />
      )}
    </div>
  )
}
