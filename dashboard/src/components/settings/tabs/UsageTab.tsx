import { Clock } from 'lucide-react'
import Badge from '@/components/ui/Badge'
import Spinner from '@/components/ui/Spinner'
import ProgressRing from '@/components/ui/ProgressRing'
import { useBillingOverview } from '@/api/billing'
import { useTranslation } from '@/i18n/translations'
import { useSettingsStore } from '@/store/settings'

function formatCurrency(amount: number) {
  return new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD' }).format(amount)
}

export default function UsageTab() {
  const { data: billing, isLoading, dataUpdatedAt } = useBillingOverview()
  const t = useTranslation()
  const language = useSettingsStore((s) => s.language)
  const locale = language === 'pt' ? 'pt-BR' : 'en-US'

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
    ? new Date(periodEnd * 1000).toLocaleDateString(locale, { weekday: 'short', hour: '2-digit', minute: '2-digit' })
    : null

  const updatedLabel = dataUpdatedAt
    ? new Date(dataUpdatedAt).toLocaleTimeString(locale, { hour: '2-digit', minute: '2-digit' })
    : language === 'pt' ? 'agora mesmo' : 'just now'

  return (
    <div className="space-y-8">
      {/* Plan usage header */}
      <section>
        <h3 className="text-base font-semibold text-gray-900 mb-1">{t.usage.title}</h3>
        <p className="text-sm text-gray-500 mb-5">{t.usage.desc}</p>

        {/* GPU Hours — main display */}
        <div className="flex items-center gap-6 p-5 bg-gray-50 rounded-2xl border border-gray-100">
          <ProgressRing progress={gpuPercent} size={80} strokeWidth={7} />
          <div className="flex-1">
            <div className="flex items-center gap-2 mb-1">
              <span className="text-sm font-semibold text-gray-900">{t.usage.gpuHours}</span>
              <Badge variant={gpuPercent > 90 ? 'error' : gpuPercent > 70 ? 'warning' : 'success'}>
                {Math.round(gpuPercent)}% {t.usage.used}
              </Badge>
            </div>
            <p className="text-2xl font-bold text-gray-900 tabular-nums">
              {gpuUsed.toFixed(1)} <span className="text-base font-normal text-gray-400">/ {gpuIncluded != null && gpuIncluded > 0 ? gpuIncluded : '∞'} h</span>
            </p>
            {resetLabel && (
              <p className="text-xs text-gray-500 mt-1.5 flex items-center gap-1.5">
                <Clock className="w-3 h-3" />
                {t.usage.resetsAt} {resetLabel}
              </p>
            )}
          </div>
        </div>
      </section>

      {/* Per-model breakdown (simplified) */}
      <section>
        <h3 className="text-sm font-semibold text-gray-900 mb-3">{t.usage.perPeriod}</h3>
        <div className="space-y-3">
          <UsageBar
            label={t.usage.allModels}
            used={gpuUsed}
            total={gpuIncluded}
            resetLabel={resetLabel}
            usedLabel={t.usage.used}
            resetsLabel={t.usage.resetsAt}
          />
        </div>
      </section>

      {/* Extra usage */}
      {(plan !== 'free' || extraHours > 0) && (
        <section>
          <h3 className="text-sm font-semibold text-gray-900 mb-1">{t.usage.extraUsage}</h3>
          <p className="text-xs text-gray-500 mb-3">
            {t.usage.extraUsageDesc}
          </p>

          <div className="p-4 bg-gray-50 rounded-xl border border-gray-100 space-y-3">
            <div className="flex items-center justify-between">
              <span className="text-sm text-gray-700">{t.usage.currentSpend}</span>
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
                  <span>{t.usage.limit}: {formatCurrency(spendingLimit)}</span>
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
        {t.usage.lastUpdated}: {updatedLabel}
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
  usedLabel,
  resetsLabel,
}: {
  label: string
  used: number
  total: number
  resetLabel: string | null
  usedLabel: string
  resetsLabel: string
}) {
  const percent = total > 0 ? Math.min((used / total) * 100, 100) : 0

  return (
    <div className="p-3 bg-gray-50 rounded-xl border border-gray-100">
      <div className="flex items-center justify-between mb-2">
        <span className="text-sm font-medium text-gray-700">{label}</span>
        <span className="text-xs text-gray-500">{Math.round(percent)}% {usedLabel}</span>
      </div>
      <div className="w-full bg-gray-200 rounded-full h-2 mb-1.5">
        <div
          className={`h-2 rounded-full transition-all duration-500 ${percent > 90 ? 'bg-red-500' : percent > 70 ? 'bg-amber-500' : 'bg-brand-500'
            }`}
          style={{ width: `${percent}%` }}
        />
      </div>
      <div className="flex items-center justify-between text-xs text-gray-500">
        <span>{used.toFixed(1)}h / {total > 0 ? total : '∞'}h</span>
        {resetLabel && <span>{resetsLabel} {resetLabel}</span>}
      </div>
    </div>
  )
}
