import { useState } from 'react'
import BondPricer      from './components/BondPricer'
import YieldCurveBuilder from './components/YieldCurveBuilder'
import PositionManager from './components/PositionManager'
import CurveManager    from './components/CurveManager'

const TABS = [
  { label: 'Bond Pricer',    icon: '🏛' },
  { label: 'Yield Curve',    icon: '📈' },
  { label: 'Positions',      icon: '📋' },
  { label: 'Curve Library',  icon: '📚' },
]

export default function App () {
  const [tab, setTab] = useState(0)

  return (
    <div className="min-h-screen flex flex-col">
      {/* Header */}
      <header className="bg-white border-b border-gray-200 shadow-sm">
        <div className="max-w-7xl mx-auto px-6 py-4 flex items-center gap-4">
          <div className="flex items-center gap-2">
            <span className="text-2xl">📈</span>
            <h1 className="text-xl font-bold text-gray-900">QuantLib GUI</h1>
          </div>
          <span className="text-xs bg-blue-100 text-blue-700 px-2 py-0.5 rounded-full font-medium">
            Bond Pricing & Yield Curves
          </span>
        </div>
        {/* Tab bar */}
        <div className="max-w-7xl mx-auto px-6 flex gap-1">
          {TABS.map((t, i) => (
            <button
              key={t.label}
              onClick={() => setTab(i)}
              className={`px-5 py-2.5 text-sm font-medium border-b-2 transition-colors flex items-center gap-1.5 ${
                tab === i
                  ? 'border-blue-600 text-blue-700'
                  : 'border-transparent text-gray-500 hover:text-gray-700'
              }`}
            >
              <span>{t.icon}</span>
              {t.label}
            </button>
          ))}
        </div>
      </header>

      {/* Main content */}
      <main className="flex-1 max-w-7xl mx-auto w-full px-6 py-6">
        {tab === 0 && <BondPricer />}
        {tab === 1 && <YieldCurveBuilder />}
        {tab === 2 && <PositionManager />}
        {tab === 3 && <CurveManager />}
      </main>

      <footer className="text-center text-xs text-gray-400 py-3 border-t border-gray-100">
        Powered by QuantLib · Data for educational purposes only
      </footer>
    </div>
  )
}
