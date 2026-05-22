# QuantLib GUI

A desktop application for bond pricing and yield curve construction, powered by [QuantLib](https://www.quantlib.org/) and built with Electron + React.

---

## Architecture

```
QuantLib-GUI/
├── backend/          Python FastAPI server (QuantLib SWIG bindings)
└── frontend/         Electron + React + Vite desktop app
```

**How it works**:
1. Electron's main process spawns a local Python/FastAPI/uvicorn server
2. The React renderer communicates with the server over `http://127.0.0.1:<port>`
3. The Python server uses the `QuantLib` pip package (pre-built SWIG bindings — no C++ compilation needed)

---

## Prerequisites

| Requirement | Minimum version | Notes |
|-------------|----------------|-------|
| Node.js | 18+ | [nodejs.org](https://nodejs.org) |
| Python | 3.10+ | Via conda env `qlgui` (see setup) |
| QuantLib pip package | 1.30+ | `pip install QuantLib` |

### Python setup (first time)

A `qlgui` conda environment is used. If you have `_conda.exe` (from an Anaconda installation):

```powershell
C:\Users\Ram\anaconda3\_conda.exe create -n qlgui python=3.11 -y
C:\Users\Ram\.conda\envs\qlgui\python.exe -m pip install -r backend\requirements.txt
```

Or with any working Python ≥ 3.10:

```bash
python -m pip install -r backend/requirements.txt
```

---

## Development

**Terminal 1** — FastAPI backend:
```powershell
cd backend
C:\Users\Ram\.conda\envs\qlgui\python.exe -m uvicorn main:app --port 8765 --reload
```

**Terminal 2** — Vite dev server:
```powershell
cd frontend
npm install
npm run dev
```

**Terminal 3** — Electron (points at Vite dev server):
```powershell
cd frontend
$env:VITE_DEV = "1"
npx electron .
```

Or use the combined script:
```powershell
cd frontend && npm run electron-dev
```

---

## API Endpoints

| Method | Path | Description |
|--------|------|-------------|
| GET  | `/api/health` | Health check + QuantLib version |
| POST | `/api/bonds/price` | Price a fixed-rate bond |
| POST | `/api/bonds/zero/price` | Price a zero-coupon bond |
| POST | `/api/curves/bootstrap` | Bootstrap yield curve (deposits + swaps) |
| POST | `/api/curves/fit` | Fit parametric yield curve to bonds |

---

## Features

### Bond Pricer
- Fixed-rate and zero-coupon bonds
- Configurable: coupon rate, frequency, day count, settlement days
- Results: NPV, clean price, dirty price, accrued interest, YTM, modified duration, convexity
- Full cashflow schedule table

### Yield Curve Builder
- **Bootstrap mode**: enter deposit and swap rates → PiecewiseYieldCurve (Log-Linear, Linear, or Cubic Spline)
- **Parametric fit mode**: enter a bond portfolio → fit using Nelson-Siegel, Svensson, Exponential Splines, Cubic B-Splines, or Simple Polynomial
- Interactive Recharts line chart (zero rates, 3M forward rates, discount factors)
- Exportable data table

---

## Project Structure

```
backend/
  main.py              FastAPI entry point
  requirements.txt     Python deps
  routers/
    bonds.py           Bond pricing endpoints
    curves.py          Yield curve endpoints

frontend/
  package.json
  vite.config.js
  tailwind.config.js
  index.html
  electron/
    main.js            Electron main process
    preload.js         Context bridge (port injection)
  src/
    main.jsx           React entry
    App.jsx            Tab layout
    index.css          Tailwind base styles
    api/
      client.js        Fetch wrapper
    components/
      BondPricer.jsx
      YieldCurveBuilder.jsx
      CurveChart.jsx
```

---

## QuantLib C++ Source

The QuantLib C++ source is at `C:\Users\Ram\Sources\QuantLib`. This GUI uses the `QuantLib` pip package (official SWIG-generated Python bindings) which mirrors the same library API. If you modify the C++ source and need custom functionality, you can build QuantLib-SWIG bindings from the [QuantLib-SWIG repository](https://github.com/lballabio/QuantLib-SWIG).
