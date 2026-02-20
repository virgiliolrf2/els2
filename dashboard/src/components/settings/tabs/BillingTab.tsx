import { CreditCard, ExternalLink } from 'lucide-react'
import { useNavigate } from 'react-router-dom'
import Badge from '@/components/ui/Badge'
import Button from '@/components/ui/Button'
import Spinner from '@/components/ui/Spinner'
import { useBillingOverview } from '@/api/billing'
import { useUIStore } from '@/store/ui'

function formatCurrency(amount: number) {
  return new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD' }).format(amount)
}

function formatDate(ts: number | string | null | undefined) {
  if (!ts) return '—'
  const d = typeof ts === 'number' ? new Date(ts * 1000) : new Date(ts)
  return d.toLocaleDateString('pt-BR', { day: 'numeric', month: 'short', year: 'numeric' })
}

export default function BillingTab() {
  const { data: billing, isLoading } = useBillingOverview()
  const navigate = useNavigate()
  const closeSettings = useUIStore((s) => s.closeSettings)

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
            <h3 className="text-base font-semibold text-gray-900">
              Plano {planDetails?.name ?? plan}
            </h3>
            {planDetails && planDetails.price_monthly > 0 && (
              <p className="text-sm text-gray-500">
                {planDetails.gpu_hours_included} GPU hours incluidas
              </p>
            )}
          </div>
          <Badge variant={plan === 'pro' ? 'purple' : plan === 'enterprise' ? 'warning' : 'default'}>
            {plan === 'free' ? 'Free' : formatCurrency(planDetails?.price_monthly ?? 0) + '/mes'}
          </Badge>
        </div>

        {sub && (
          <p className="text-sm text-gray-500">
            Sua assinatura sera renovada automaticamente em{' '}
            <span className="font-medium text-gray-700">{formatDate(sub.current_period_end)}</span>.
          </p>
        )}
      </section>

      {/* Payment Method */}
      <section>
        <h3 className="text-sm font-semibold text-gray-900 mb-3">Pagamento</h3>
        {hasCard && pm ? (
          <div className="flex items-center gap-3 p-3 bg-gray-50 rounded-xl border border-gray-100">
            <div className="w-10 h-7 rounded bg-gradient-to-br from-gray-700 to-gray-900 flex items-center justify-center">
              <CreditCard className="w-4 h-4 text-white" />
            </div>
            <span className="text-sm text-gray-900 font-medium">
              {pm.brand} •••• {pm.last4}
            </span>
          </div>
        ) : (
          <p className="text-sm text-gray-500">Nenhum metodo de pagamento cadastrado.</p>
        )}
      </section>

      {/* Extra Usage */}
      {billing && (billing.extra_hours > 0 || billing.extra_cost > 0) && (
        <section>
          <h3 className="text-sm font-semibold text-gray-900 mb-3">Uso extra</h3>
          <div className="flex items-center justify-between p-3 bg-gray-50 rounded-xl border border-gray-100">
            <span className="text-sm text-gray-700">
              {billing.extra_hours.toFixed(1)}h extras @ {formatCurrency(billing.extra_rate)}/h
            </span>
            <span className="text-sm font-semibold text-gray-900">{formatCurrency(billing.extra_cost)}</span>
          </div>
        </section>
      )}

      {/* Spending Limit */}
      <section>
        <h3 className="text-sm font-semibold text-gray-900 mb-3">Limite de gastos</h3>
        <p className="text-sm text-gray-500">
          {billing?.spending_limit
            ? `${formatCurrency(billing.spending_limit)}/mes`
            : 'Nenhum limite configurado'}
        </p>
      </section>

      {/* Recent Invoices */}
      {transactions.length > 0 && (
        <section>
          <h3 className="text-sm font-semibold text-gray-900 mb-3">Faturas recentes</h3>
          <div className="rounded-xl border border-gray-100 overflow-hidden">
            <table className="w-full text-sm">
              <thead>
                <tr className="bg-gray-50/80">
                  <th className="text-left px-4 py-2 text-[11px] font-medium text-gray-500 uppercase tracking-wider">Data</th>
                  <th className="text-left px-4 py-2 text-[11px] font-medium text-gray-500 uppercase tracking-wider">Total</th>
                  <th className="text-left px-4 py-2 text-[11px] font-medium text-gray-500 uppercase tracking-wider">Status</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-gray-100">
                {transactions.map((tx) => (
                  <tr key={tx.id} className="hover:bg-gray-50 transition-colors">
                    <td className="px-4 py-2.5 text-gray-700">{formatDate(tx.created_at)}</td>
                    <td className="px-4 py-2.5 font-medium tabular-nums text-gray-900">{formatCurrency(Math.abs(tx.amount))}</td>
                    <td className="px-4 py-2.5">
                      <Badge variant={tx.status === 'completed' ? 'success' : tx.status === 'pending' ? 'warning' : 'error'}>
                        {tx.status === 'completed' ? 'Paid' : tx.status}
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
        Ver cobranca completa
      </Button>

      {/* Cancel */}
      {plan !== 'free' && (
        <section className="pt-4 border-t border-gray-100">
          <button
            onClick={goToBilling}
            className="text-sm text-red-500 hover:text-red-600 transition-colors"
          >
            Cancelar plano
          </button>
        </section>
      )}
    </div>
  )
}
