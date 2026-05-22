import {
  LineChart, Line, XAxis, YAxis, CartesianGrid, Tooltip, Legend, ResponsiveContainer,
} from 'recharts'

/**
 * CurveChart
 *
 * Props:
 *   data    — array of { tenor, years, zero_rate, forward_rate, discount_factor }
 *   visible — { zero: bool, forward: bool, discount: bool }
 */
export default function CurveChart ({ data, visible = { zero: true, forward: true, discount: false } }) {
  if (!data || data.length === 0) {
    return (
      <div className="flex items-center justify-center h-48 text-gray-400 text-sm italic">
        No curve data yet
      </div>
    )
  }

  return (
    <ResponsiveContainer width="100%" height={320}>
      <LineChart data={data} margin={{ top: 8, right: 40, left: 0, bottom: 8 }}>
        <CartesianGrid strokeDasharray="3 3" stroke="#f0f0f0" />
        <XAxis
          dataKey="tenor"
          tick={{ fontSize: 12, fill: '#6b7280' }}
          label={{ value: 'Tenor', position: 'insideBottom', offset: -4, fill: '#9ca3af', fontSize: 11 }}
        />
        <YAxis
          yAxisId="rate"
          unit="%"
          tick={{ fontSize: 12, fill: '#6b7280' }}
          domain={['auto', 'auto']}
          tickFormatter={v => v.toFixed(2)}
        />
        <YAxis
          yAxisId="df"
          orientation="right"
          tick={{ fontSize: 12, fill: '#ef4444' }}
          domain={[0, 1]}
          tickFormatter={v => v.toFixed(3)}
          label={{ value: 'DF', angle: 90, position: 'insideRight', fill: '#ef4444', fontSize: 11 }}
        />
        <Tooltip
          contentStyle={{ fontSize: 12, borderRadius: 8 }}
          formatter={(value, name) => {
            if (name === 'Discount Factor') return [value.toFixed(6), name]
            return [`${value.toFixed(4)} %`, name]
          }}
        />
        <Legend wrapperStyle={{ fontSize: 12 }} />

        {visible.zero && (
          <Line
            yAxisId="rate"
            type="monotone"
            dataKey="zero_rate"
            name="Zero Rate"
            stroke="#3b82f6"
            strokeWidth={2}
            dot={{ r: 3 }}
            activeDot={{ r: 5 }}
          />
        )}
        {visible.forward && (
          <Line
            yAxisId="rate"
            type="monotone"
            dataKey="forward_rate"
            name="3M Fwd Rate"
            stroke="#10b981"
            strokeWidth={2}
            strokeDasharray="5 3"
            dot={{ r: 3 }}
          />
        )}
        {visible.discount && (
          <Line
            yAxisId="df"
            type="monotone"
            dataKey="discount_factor"
            name="Discount Factor"
            stroke="#ef4444"
            strokeWidth={2}
            strokeDasharray="2 2"
            dot={{ r: 3 }}
          />
        )}
      </LineChart>
    </ResponsiveContainer>
  )
}
