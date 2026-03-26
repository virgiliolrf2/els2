import { LineChart, Line, ResponsiveContainer } from 'recharts'

interface SparklineProps {
  data: number[]
  color?: string
  width?: number
  height?: number
}

export default function Sparkline({
  data,
  color = '#10b981',
  width = 64,
  height = 24,
}: SparklineProps) {
  const chartData = data.map((v, i) => ({ i, v }))

  if (chartData.length < 2) {
    return <div style={{ width, height }} className="bg-white/[0.03] rounded" />
  }

  return (
    <div style={{ width, height }}>
      <ResponsiveContainer width="100%" height="100%">
        <LineChart data={chartData}>
          <Line
            type="monotone"
            dataKey="v"
            stroke={color}
            strokeWidth={1.5}
            dot={false}
            isAnimationActive={false}
          />
        </LineChart>
      </ResponsiveContainer>
    </div>
  )
}
