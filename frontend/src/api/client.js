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

async function post (path, body) {
  const res = await fetch(`${getBase()}${path}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  const data = await res.json()
  if (!res.ok) throw new Error(data.detail ?? `HTTP ${res.status}`)
  return data
}

async function get (path) {
  const res = await fetch(`${getBase()}${path}`)
  const data = await res.json()
  if (!res.ok) throw new Error(data.detail ?? `HTTP ${res.status}`)
  return data
}

export const api = {
  health: () => get('/api/health'),

  /** Price a fixed-rate bond */
  priceFixedBond: (params) => post('/api/bonds/price', params),

  /** Price a zero-coupon bond */
  priceZeroBond: (params) => post('/api/bonds/zero/price', params),

  /** Price a TIPS (CPI-linked) bond */
  priceTIPSBond: (params) => post('/api/bonds/tips/price', params),

  /** Bootstrap yield curve from deposits + swaps */
  bootstrapCurve: (params) => post('/api/curves/bootstrap', params),

  /** Fit yield curve using parametric method */
  fitCurve: (params) => post('/api/curves/fit', params),
}
