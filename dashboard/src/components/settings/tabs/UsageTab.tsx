import { useState, useEffect } from 'react'
import { Clock, Zap, Wallet, AlertCircle, CreditCard, Receipt, ArrowDownLeft, ArrowUpRight, RotateCcw, ChevronDown } from 'lucide-react'
import Spinner from '@/components/ui/Spinner'
import { useBillingOverview, type Transaction } from '@/api/billing'
import { useTranslation } from '@/i18n/translations'
import { useSettingsStore } from '@/store/settings'

function formatCurrency(amount: number) {
  return new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD' }).format(amount)
}

function barColor(percent: number) {
  if (percent > 90) return 'bg-red-500'
  if (percent > 70) return 'bg-amber-500'
  return 'bg-brand-500'
}

function barTrackColor(percent: number) {
  if (percent > 90) return 'bg-red-900/30'
  if (percent > 70) return 'bg-amber-900/30'
  return 'bg-gray-700'
}

function textColor(percent: number) {
  if (percent > 90) return 'text-red-600'
  if (percent > 70) return 'text-amber-500'
  return 'text-gray-500'
}

function useCountdown(targetTimestamp: number | null | undefined) {
  const [now, setNow] = useState(Date.now())

  useEffect(() => {
    if (!targetTimestamp) return
    const interval = setInterval(() => setNow(Date.now()), 60_000)
    return () => clearInterval(interval)
  }, [targetTimestamp])

  if (!targetTimestamp) return null

  const diff = targetTimestamp * 1000 - now
  if (diff <= 0) return null

  const totalMinutes = Math.floor(diff / 60_000)
  const hours = Math.floor(totalMinutes / 60)
  const minutes = totalMinutes % 60

  return { hours, minutes, totalMinutes }
}

export default function UsageTab() {
  const { data: billing, isLoading, dataUpdatedAt } = useBillingOverview()
  const t = useTranslation()
  const language = useSettingsStore((s) => s.language)
  const locale = language === 'pt' ? 'pt-BR' : 'en-US'

  const sub = billing?.subscription
  const countdown = useCountdown(sub?.current_period_end)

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
  const isFree = plan === 'free'
  const extraCost = billing?.extra_cost ?? 0
  const extraHours = billing?.extra_hours ?? 0
  const extraRate = billing?.extra_rate ?? 0
  const spendingLimit = billing?.spending_limit
  const balance = billing?.balance ?? 0
  const pm = billing?.payment_method
  const hasCard = pm?.has_card ?? false

  // Extra hours beyond plan (pro/enterprise) — paid from credits
  const extraBeyondPlan = !isFree && gpuIncluded > 0 ? Math.max(gpuUsed - gpuIncluded, 0) : 0
  const creditsSpentOnExtra = extraCost > 0 ? extraCost : extraBeyondPlan * extraRate
  const gpuExhausted = !isFree && gpuIncluded > 0 && gpuUsed >= gpuIncluded

  // Countdown label
  const countdownLabel = countdown
    ? `${countdown.hours}${t.usage.hours} ${countdown.minutes}${t.usage.minutes}`
    : null

  // Reset date label
  const periodEnd = sub?.current_period_end
  const resetDateLabel = periodEnd
    ? new Date(periodEnd * 1000).toLocaleDateString(locale, {
        weekday: 'short',
        month: 'short',
        day: 'numeric',
        hour: '2-digit',
        minute: '2-digit',
      })
    : null

  const updatedAgo = dataUpdatedAt
    ? formatTimeAgo(dataUpdatedAt, language)
    : language === 'pt' ? 'agora mesmo' : 'just now'

  return (
    <div className="space-y-5">
      {/* Section title */}
      <div>
        <h3 className="text-base font-semibold text-white mb-0.5">{t.usage.title}</h3>
        <p className="text-sm text-gray-500">{t.usage.desc}</p>
      </div>

      {/* ── Card 1: Credits ── */}
      <UsageCard
        icon={<Wallet className="w-4 h-4 text-brand-500" />}
        title={t.usage.credits}
      >
        <p className="text-xs text-gray-500 mb-3">
          {isFree ? t.usage.creditsDescFree : t.usage.creditsDesc}
        </p>

        <div className="flex items-center justify-between">
          <span className="text-sm text-gray-600">{t.usage.currentBalance}</span>
          <span className="text-lg font-bold text-white tabular-nums font-mono">
            {formatCurrency(balance)}
          </span>
        </div>

        {!hasCard && (
          <div className="mt-3 flex items-start gap-2 p-2.5 rounded-lg bg-amber-900/20 border border-amber-500/30">
            <CreditCard className="w-3.5 h-3.5 text-amber-500 shrink-0 mt-0.5" />
            <span className="text-xs text-amber-400">{t.usage.noCardYet}</span>
          </div>
        )}

        {isFree && (
          <div className="mt-3 pt-3 border-t border-gray-700/50">
            <span className="text-xs text-gray-400">{t.usage.payPerUse}</span>
          </div>
        )}
      </UsageCard>

      {/* ── Card 2: GPU Hours (only for pro/enterprise with included hours) ── */}
      {!isFree && gpuIncluded > 0 && (
        <UsageCard
          icon={<Zap className="w-4 h-4 text-brand-500" />}
          title={t.usage.gpuHours}
        >
          <div className="flex items-center justify-between mb-1">
            <span className="text-sm text-gray-600">
              {t.usage.currentPeriod}
            </span>
            {(countdownLabel || resetDateLabel) && (
              <span className="text-xs text-gray-400 flex items-center gap-1">
                <Clock className="w-3 h-3" />
                {t.usage.resetsIn}{' '}
                {countdown && countdown.totalMinutes < 1440
                  ? countdownLabel
                  : resetDateLabel}
              </span>
            )}
          </div>
          <ProgressBar percent={gpuPercent} />
          <div className="flex items-center justify-between mt-1.5">
            <span className="text-xs text-gray-500 tabular-nums">
              {Math.min(gpuUsed, gpuIncluded).toFixed(1)}{t.usage.hours} / {gpuIncluded}{t.usage.hours} {t.usage.included}
            </span>
            <span className={`text-xs font-medium tabular-nums ${textColor(gpuPercent)}`}>
              {Math.round(gpuPercent)}% {t.usage.used}
            </span>
          </div>

          {gpuExhausted && (
            <div className="mt-3 flex items-start gap-2 p-2.5 rounded-lg bg-amber-900/20 border border-amber-500/30">
              <AlertCircle className="w-3.5 h-3.5 text-amber-500 shrink-0 mt-0.5" />
              <span className="text-xs text-amber-400">{t.usage.gpuHoursExhausted}</span>
            </div>
          )}
        </UsageCard>
      )}

      {/* ── Card 3: Credits consumed beyond plan (pro/enterprise) ── */}
      {!isFree && extraBeyondPlan > 0 && (
        <UsageCard
          icon={<Wallet className="w-4 h-4 text-amber-500" />}
          title={t.usage.creditsConsumed}
        >
          <p className="text-xs text-gray-500 mb-3">
            {t.usage.creditsConsumedDesc}
          </p>

          <div className="flex items-center justify-between">
            <span className="text-sm text-gray-600">{t.usage.creditsSpent}</span>
            <span className="text-sm font-bold text-white tabular-nums">
              {formatCurrency(creditsSpentOnExtra)}
            </span>
          </div>

          {extraRate > 0 && (
            <p className="text-xs text-gray-400 mt-2">
              {extraBeyondPlan.toFixed(1)}{t.usage.hours} @ {formatCurrency(extraRate)}/{t.usage.hours}
            </p>
          )}
        </UsageCard>
      )}

      {/* ── Transaction History ── */}
      <TransactionHistory
        transactions={billing?.transactions ?? []}
        locale={locale}
        t={t}
      />

      {/* ── Last updated ── */}
      <p className="text-xs text-gray-400 pt-1">
        {t.usage.lastUpdated}: {updatedAgo}
      </p>
    </div>
  )
}

/* ── Helper Components ── */

function UsageCard({
  icon,
  title,
  children,
}: {
  icon: React.ReactNode
  title: string
  children: React.ReactNode
}) {
  return (
    <div className="rounded-xl border border-gray-700/50 bg-gray-800/30 p-4">
      <div className="flex items-center gap-2 mb-3">
        {icon}
        <span className="text-sm font-semibold text-white">{title}</span>
      </div>
      {children}
    </div>
  )
}

function ProgressBar({ percent }: { percent: number }) {
  return (
    <div className={`w-full h-2.5 rounded-full ${barTrackColor(percent)}`}>
      <div
        className={`h-2.5 rounded-full transition-all duration-700 ease-out ${barColor(percent)}`}
        style={{ width: `${Math.max(percent, 1)}%` }}
      />
    </div>
  )
}

function TransactionHistory({
  transactions,
  locale,
  t,
}: {
  transactions: Transaction[]
  locale: string
  t: ReturnType<typeof useTranslation>
}) {
  const PAGE_SIZE = 10
  const [visibleCount, setVisibleCount] = useState(PAGE_SIZE)

  if (transactions.length === 0) {
    return (
      <UsageCard
        icon={<Receipt className="w-4 h-4 text-gray-400" />}
        title={t.usage.history}
      >
        <p className="text-xs text-gray-400">{t.usage.historyEmpty}</p>
      </UsageCard>
    )
  }

  const visible = transactions.slice(0, visibleCount)
  const hasMore = transactions.length > visibleCount
  const remaining = transactions.length - visibleCount

  return (
    <UsageCard
      icon={<Receipt className="w-4 h-4 text-brand-500" />}
      title={t.usage.history}
    >
      <div className="divide-y divide-gray-700/50 -mx-1">
        {visible.map((tx) => {
          const isCredit = tx.amount > 0
          const isRefund = (tx.description ?? '').toLowerCase().includes('refund')
          const dateStr = tx.created_at
            ? new Date(tx.created_at * 1000).toLocaleDateString(locale, {
                day: 'numeric',
                month: 'short',
                hour: '2-digit',
                minute: '2-digit',
              })
            : '—'

          return (
            <div key={tx.id} className="flex items-center gap-3 py-2.5 px-1">
              <div className={`w-7 h-7 rounded-lg flex items-center justify-center shrink-0 ${
                isRefund
                  ? 'bg-blue-500/10'
                  : isCredit
                    ? 'bg-green-500/10'
                    : 'bg-red-500/10'
              }`}>
                {isRefund ? (
                  <RotateCcw className="w-3.5 h-3.5 text-blue-500" />
                ) : isCredit ? (
                  <ArrowDownLeft className="w-3.5 h-3.5 text-green-500" />
                ) : (
                  <ArrowUpRight className="w-3.5 h-3.5 text-red-500" />
                )}
              </div>
              <div className="flex-1 min-w-0">
                <p className="text-xs font-medium text-gray-300 truncate">
                  {tx.description || (isRefund ? t.usage.historyRefund : isCredit ? t.usage.historyCredit : t.usage.historyDebit)}
                </p>
                <p className="text-[11px] text-gray-400">{dateStr}</p>
              </div>
              <span className={`text-xs font-semibold tabular-nums whitespace-nowrap ${
                isRefund
                  ? 'text-blue-600'
                  : isCredit
                    ? 'text-green-600'
                    : 'text-red-600'
              }`}>
                {isCredit ? '+' : ''}{formatCurrency(tx.amount)}
              </span>
            </div>
          )
        })}
      </div>

      {hasMore && (
        <button
          onClick={() => setVisibleCount((c) => c + PAGE_SIZE)}
          className="mt-3 w-full flex items-center justify-center gap-1.5 py-2 rounded-lg text-xs font-medium text-gray-500 hover:text-brand-600 hover:bg-gray-700/30 transition-colors"
        >
          <ChevronDown className="w-3.5 h-3.5" />
          {t.usage.showMore} ({remaining})
        </button>
      )}
    </UsageCard>
  )
}

function formatTimeAgo(timestamp: number, language: string): string {
  const diff = Date.now() - timestamp
  const minutes = Math.floor(diff / 60_000)

  if (minutes < 1) return language === 'pt' ? 'agora mesmo' : 'just now'
  if (minutes < 60) return language === 'pt' ? `há ${minutes} min` : `${minutes}m ago`
  const hours = Math.floor(minutes / 60)
  if (hours < 24) return language === 'pt' ? `há ${hours}h` : `${hours}h ago`
  const days = Math.floor(hours / 24)
  return language === 'pt' ? `há ${days} dia${days > 1 ? 's' : ''}` : `${days}d ago`
}
