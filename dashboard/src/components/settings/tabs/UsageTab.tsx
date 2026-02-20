import { Clock } from 'lucide-react'
import Badge from '@/components/ui/Badge'
import Spinner from '@/components/ui/Spinner'
import ProgressRing from '@/components/ui/ProgressRing'
import { useBillingOverview } from '@/api/billing'

function formatCurrency(amount: number) {
  return new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD' }).format(amount)
}

export default function UsageTab() {
  const { data: billing, isLoading, dataUpdatedAt } = useBillingOverview()

  if (isLoading) {
    return (
      <div className="flex items-center justify-center py-16">
        <Spinner size="md" />
      </div>
    )
  }

  const gpuUsed = billing?.gpu_hours_used ?? 0
  const gpuIncluded = billing?.gpu_hours_included ?? 0
  const gpuPercent = gpuIncluded > 0 ? Math.min((gpuUsed / gpuIncluded) * 100, 100) : 0
  const plan = billing?.plan ?? 'free'
  const extraHours = billing?.extra_hours ?? 0
  const extraCost = billing?.extra_cost ?? 0
  const extraRate = billing?.extra_rate ?? 0
  const spendingLimit = billing?.spending_limit
  const sub = billing?.subscription

  // Estimate reset time from subscription period end
  const periodEnd = sub?.current_period_end
  const resetLabel = periodEnd
    ? new Date(periodEnd * 1000).toLocaleDateString('pt-BR', { weekday: 'short', hour: '2-digit', minute: '2-digit' })
    : null

  const updatedLabel = dataUpdatedAt
    ? new Date(dataUpdatedAt).toLocaleTimeString('pt-BR', { hour: '2-digit', minute: '2-digit' })
    : 'agora mesmo'

  return (
    <div className="space-y-8">
      {/* Plan usage header */}
      <section>
        <h3 className="text-base font-semibold text-gray-900 mb-1">Limites de uso do plano</h3>
        <p className="text-sm text-gray-500 mb-5">Acompanhe o consumo de GPU do seu plano.</p>

        {/* GPU Hours — main display */}
        <div className="flex items-center gap-6 p-5 bg-gray-50 rounded-2xl border border-gray-100">
          <ProgressRing progress={gpuPercent} size={80} strokeWidth={7} />
          <div className="flex-1">
            <div className="flex items-center gap-2 mb-1">
              <span className="text-sm font-semibold text-gray-900">GPU Hours</span>
              <Badge variant={gpuPercent > 90 ? 'error' : gpuPercent > 70 ? 'warning' : 'success'}>
                {Math.round(gpuPercent)}% usado
              </Badge>
            </div>
            <p className="text-2xl font-bold text-gray-900 tabular-nums">
              {gpuUsed.toFixed(1)} <span className="text-base font-normal text-gray-400">/ {gpuIncluded || '∞'} h</span>
            </p>
            {resetLabel && (
              <p className="text-xs text-gray-500 mt-1.5 flex items-center gap-1.5">
                <Clock className="w-3 h-3" />
                Reinicia em {resetLabel}
              </p>
            )}
          </div>
        </div>
      </section>

      {/* Per-model breakdown (simplified) */}
      <section>
        <h3 className="text-sm font-semibold text-gray-900 mb-3">Uso por periodo</h3>
        <div className="space-y-3">
          <UsageBar
            label="Todos os modelos"
            used={gpuUsed}
            total={gpuIncluded}
            resetLabel={resetLabel}
          />
        </div>
      </section>

      {/* Extra usage */}
      {(plan !== 'free' || extraHours > 0) && (
        <section>
          <h3 className="text-sm font-semibold text-gray-900 mb-1">Uso extra</h3>
          <p className="text-xs text-gray-500 mb-3">
            Ative o uso extra para continuar usando GPU se voce atingir um limite.
          </p>

          <div className="p-4 bg-gray-50 rounded-xl border border-gray-100 space-y-3">
            <div className="flex items-center justify-between">
              <span className="text-sm text-gray-700">Gasto atual</span>
              <span className="text-sm font-bold text-gray-900">{formatCurrency(extraCost)}</span>
            </div>

            {spendingLimit != null && spendingLimit > 0 && (
              <>
                <div className="w-full bg-gray-200 rounded-full h-2">
                  <div
                    className="h-2 rounded-full bg-brand-500 transition-all duration-500"
                    style={{ width: `${Math.min((extraCost / spendingLimit) * 100, 100)}%` }}
                  />
                </div>
                <div className="flex items-center justify-between text-xs text-gray-500">
                  <span>{formatCurrency(0)}</span>
                  <span>Limite: {formatCurrency(spendingLimit)}</span>
                </div>
              </>
            )}

            {extraHours > 0 && (
              <p className="text-xs text-gray-500">
                {extraHours.toFixed(1)} horas extras @ {formatCurrency(extraRate)}/h
              </p>
            )}
          </div>
        </section>
      )}

      {/* Last updated */}
      <p className="text-xs text-gray-400">
        Ultima atualizacao: {updatedLabel}
      </p>
    </div>
  )
}

/* ── Helper component ── */

function UsageBar({
  label,
  used,
  total,
  resetLabel,
}: {
  label: string
  used: number
  total: number
  resetLabel: string | null
}) {
  const percent = total > 0 ? Math.min((used / total) * 100, 100) : 0

  return (
    <div className="p-3 bg-gray-50 rounded-xl border border-gray-100">
      <div className="flex items-center justify-between mb-2">
        <span className="text-sm font-medium text-gray-700">{label}</span>
        <span className="text-xs text-gray-500">{Math.round(percent)}% usado</span>
      </div>
      <div className="w-full bg-gray-200 rounded-full h-2 mb-1.5">
        <div
          className={`h-2 rounded-full transition-all duration-500 ${
            percent > 90 ? 'bg-red-500' : percent > 70 ? 'bg-amber-500' : 'bg-brand-500'
          }`}
          style={{ width: `${percent}%` }}
        />
      </div>
      <div className="flex items-center justify-between text-xs text-gray-500">
        <span>{used.toFixed(1)}h / {total || '∞'}h</span>
        {resetLabel && <span>Reinicia {resetLabel}</span>}
      </div>
    </div>
  )
}
