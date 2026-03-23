import { CreditCard, ExternalLink } from 'lucide-react'
import { useNavigate } from 'react-router-dom'
import Badge from '@/components/ui/Badge'
import Button from '@/components/ui/Button'
import Spinner from '@/components/ui/Spinner'
import { useBillingOverview } from '@/api/billing'
import { useUIStore } from '@/store/ui'
import { useTranslation } from '@/i18n/translations'
import { useSettingsStore } from '@/store/settings'

function formatCurrency(amount: number) {
  return new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD' }).format(amount)
}

function formatDate(ts: number | string | null | undefined, locale: string) {
  if (!ts) return '—'
  const d = typeof ts === 'number' ? new Date(ts * 1000) : new Date(ts)
  return d.toLocaleDateString(locale, { day: 'numeric', month: 'short', year: 'numeric' })
}

const PLAN_PRICES: Record<string, number> = {
  free: 0,
  pro: 29,
  enterprise: 199,
}

const PLAN_HOURS: Record<string, number> = {
  free: 0,
  pro: 50,
  enterprise: 250,
}

export default function BillingTab() {
  const { data: billing, isLoading } = useBillingOverview()
  const navigate = useNavigate()
  const closeSettings = useUIStore((s) => s.closeSettings)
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

  const plan = billing?.plan ?? 'free'
  const planDetails = billing?.plan_details
  const sub = billing?.subscription
  const pm = billing?.payment_method
  const hasCard = pm?.has_card ?? false
  const transactions = billing?.transactions?.slice(0, 5) ?? []

  const goToBilling = () => {
    closeSettings()
    navigate('/billing')
  }

  return (
    <div className="space-y-8">
      {/* Current Plan */}
      <section>
        <div className="flex items-center justify-between mb-4">
          <div>
            <h3 className="text-base font-semibold text-white">
              {t.billing.plan} {planDetails?.name ?? (plan === 'free' ? 'Starter' : plan.charAt(0).toUpperCase() + plan.slice(1))}
            </h3>
            {(planDetails?.gpu_hours_included || PLAN_HOURS[plan]) > 0 && plan !== 'free' && (
              <p className="text-sm text-gray-500">
                {planDetails?.gpu_hours_included ?? PLAN_HOURS[plan]} {t.billing.gpuHoursIncluded}
              </p>
            )}
          </div>
          <Badge variant={plan === 'pro' ? 'purple' : plan === 'enterprise' ? 'warning' : 'default'}>
            {plan === 'free' ? 'Free' : formatCurrency(planDetails?.price_monthly || PLAN_PRICES[plan] || 0) + t.billing.perMonth}
          </Badge>
        </div>

        {sub && (
          <p className="text-sm text-gray-500">
            {t.billing.subscriptionRenew}{' '}
            <span className="font-medium text-gray-300">{formatDate(sub.current_period_end, locale)}</span>.
          </p>
        )}
      </section>

      {/* Payment Method */}
      <section>
        <h3 className="text-sm font-semibold text-white mb-3">{t.billing.payment}</h3>
        {hasCard && pm ? (
          <div className="flex items-center gap-3 p-3 bg-gray-800/30 rounded-xl border border-gray-700/50">
            <div className="w-10 h-7 rounded bg-gradient-to-br from-gray-700 to-gray-900 flex items-center justify-center">
              <CreditCard className="w-4 h-4 text-white" />
            </div>
            <span className="text-sm text-white font-medium">
              {pm.brand} •••• {pm.last4}
            </span>
          </div>
        ) : (
          <p className="text-sm text-gray-500">{t.billing.noPaymentMethod}</p>
        )}
      </section>

      {/* Extra Usage */}
      {billing && (billing.extra_hours > 0 || billing.extra_cost > 0) && (
        <section>
          <h3 className="text-sm font-semibold text-white mb-3">{t.billing.extraUsage}</h3>
          <div className="flex items-center justify-between p-3 bg-gray-800/30 rounded-xl border border-gray-700/50">
            <span className="text-sm text-gray-300">
              {billing.extra_hours.toFixed(1)}h extras @ {formatCurrency(billing.extra_rate)}/h
            </span>
            <span className="text-sm font-semibold text-white">{formatCurrency(billing.extra_cost)}</span>
          </div>
        </section>
      )}

      {/* Spending Limit */}
      <section>
        <h3 className="text-sm font-semibold text-white mb-3">{t.billing.spendingLimit}</h3>
        <p className="text-sm text-gray-500">
          {billing?.spending_limit
            ? `${formatCurrency(billing.spending_limit)}${t.billing.perMonth}`
            : t.billing.noLimit}
        </p>
      </section>

      {/* Recent Invoices */}
      {transactions.length > 0 && (
        <section>
          <h3 className="text-sm font-semibold text-white mb-3">{t.billing.recentInvoices}</h3>
          <div className="rounded-xl border border-gray-700/50 overflow-hidden">
            <table className="w-full text-sm">
              <thead>
                <tr className="bg-gray-800/30/80">
                  <th className="text-left px-4 py-2 text-[11px] font-medium text-gray-500 uppercase tracking-wider">{t.billing.date}</th>
                  <th className="text-left px-4 py-2 text-[11px] font-medium text-gray-500 uppercase tracking-wider">{t.billing.total}</th>
                  <th className="text-left px-4 py-2 text-[11px] font-medium text-gray-500 uppercase tracking-wider">{t.billing.status}</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-gray-700/50">
                {transactions.map((tx) => (
                  <tr key={tx.id} className="hover:bg-gray-800/30 transition-colors">
                    <td className="px-4 py-2.5 text-gray-300">{formatDate(tx.created_at, locale)}</td>
                    <td className="px-4 py-2.5 font-medium tabular-nums text-white">{formatCurrency(Math.abs(tx.amount))}</td>
                    <td className="px-4 py-2.5">
                      <Badge variant={tx.status === 'completed' ? 'success' : tx.status === 'pending' ? 'warning' : 'error'}>
                        {tx.status === 'completed' ? t.billing.paid : tx.status}
                      </Badge>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {/* Link to full billing */}
      <Button variant="secondary" size="sm" icon={<ExternalLink className="w-3.5 h-3.5" />} onClick={goToBilling}>
        {t.billing.viewBilling}
      </Button>

      {/* Cancel */}
      {plan !== 'free' && (
        <section className="pt-4 border-t border-gray-700/50">
          <button
            onClick={goToBilling}
            className="text-sm text-red-500 hover:text-red-600 transition-colors"
          >
            {t.billing.cancelPlan}
          </button>
        </section>
      )}
    </div>
  )
}
