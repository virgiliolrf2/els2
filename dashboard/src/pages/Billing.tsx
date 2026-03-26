import { useState, useMemo } from 'react'
import {
  Wallet, Plus, Zap, Crown, CreditCard,
  Shield, CheckCircle, XCircle, AlertTriangle,
  Sparkles, ArrowRight, Check, Minus, ChevronDown,
  Send, Building2,
} from 'lucide-react'
import { motion, AnimatePresence } from 'framer-motion'
import { loadStripe } from '@stripe/stripe-js'
import { Elements, CardElement, useStripe, useElements } from '@stripe/react-stripe-js'
import PageShell from '@/components/layout/PageShell'
import Card from '@/components/ui/Card'
import Button from '@/components/ui/Button'
import Modal from '@/components/ui/Modal'
import Input from '@/components/ui/Input'
import Badge from '@/components/ui/Badge'
import { useAuthStore } from '@/store/auth'
import { useAccount } from '@/api/account'
import { api } from '@/api/client'
import {
  useBillingOverview,
  useSetupIntent,
  useSavePaymentMethod,
  useDeletePaymentMethod,
  useChargeCredits,
  useSubscribe,
  useCancelSubscription,
} from '@/api/billing'

/* ─── Plan Catalog ───────────────────────────────────────────────── */

const PLANS = [
  {
    id: 'free',
    name: 'Starter',
    tagline: 'For individuals getting started with GPU compute',
    price: 0,
    priceLabel: 'Free',
    gpu_hours: 0,
    ctaCurrent: 'Current Plan',
    ctaAction: 'Get Started',
    icon: Zap,
    color: 'text-gray-400',
    bg: 'bg-gray-800/60',
    features: [
      'Pay-per-use GPU hours',
      'LoRA fine-tuning',
      'Models up to 7B',
      'Community support',
    ],
  },
  {
    id: 'pro',
    name: 'Pro',
    tagline: 'For power users and ML researchers',
    price: 29,
    priceLabel: '$29',
    gpu_hours: 50,
    ctaCurrent: 'Current Plan',
    ctaAction: 'Upgrade to Pro',
    icon: Crown,
    color: 'text-brand-400',
    bg: 'bg-brand-500/15',
    popular: true,
    features: [
      '50 GPU hours per month',
      'All training methods',
      'Priority GPU access',
      'All models up to 70B+',
      'Extra training @ $0.45/h',
    ],
  },
  {
    id: 'enterprise',
    name: 'Enterprise',
    tagline: 'For teams with heavy workloads and SLA needs',
    price: 199,
    priceLabel: '$199',
    gpu_hours: 250,
    ctaCurrent: 'Current Plan',
    ctaAction: 'Contact Sales',
    icon: Shield,
    color: 'text-amber-400',
    bg: 'bg-amber-500/15',
    features: [
      '250 GPU hours per month',
      'Dedicated GPU clusters',
      'Custom model training',
      'Priority queue & SLA',
      'Extra training @ $0.35/h',
      'Team management',
    ],
  },
]

/* ─── Comparison Table Data ──────────────────────────────────────── */

type CellValue = boolean | string

interface ComparisonRow { feature: string; starter: CellValue; pro: CellValue; enterprise: CellValue }

const COMPARISON_GROUPS: { category: string; rows: ComparisonRow[] }[] = [
  {
    category: 'Compute',
    rows: [
      { feature: 'GPU hours included',  starter: 'Pay per use',   pro: '50 / mo',   enterprise: '250 / mo' },
      { feature: 'Priority GPU access', starter: false,       pro: true,         enterprise: true },
      { feature: 'Dedicated clusters',  starter: false,       pro: false,        enterprise: true },
      { feature: 'Extra training rate', starter: '$0.50 / h',  pro: '$0.45 / h',  enterprise: '$0.35 / h' },
    ],
  },
  {
    category: 'Training',
    rows: [
      { feature: 'LoRA fine-tuning',   starter: true,  pro: true,  enterprise: true },
      { feature: 'Full fine-tuning',   starter: false, pro: true,  enterprise: true },
      { feature: 'Models up to 7B',    starter: true,  pro: true,  enterprise: true },
      { feature: 'Models 7B – 70B+',   starter: false, pro: true,  enterprise: true },
    ],
  },
  {
    category: 'Support & Team',
    rows: [
      { feature: 'Team management', starter: false,       pro: false,      enterprise: true },
      { feature: 'Support',         starter: 'Community', pro: 'Priority', enterprise: 'Dedicated SLA' },
    ],
  },
]

function renderCell(val: CellValue, highlight = false) {
  if (val === true)  return <Check className={`w-[18px] h-[18px] mx-auto ${highlight ? 'text-brand-400' : 'text-brand-500'}`} />
  if (val === false) return <Minus className="w-[18px] h-[18px] text-gray-600 mx-auto" />
  return <span className={`text-[13px] font-medium ${highlight ? 'text-brand-400' : 'text-gray-300'}`}>{val}</span>
}

/* ─── FAQ ─────────────────────────────────────────────────────────── */

const FAQ = [
  {
    q: 'Can I switch plans at any time?',
    a: 'Yes. You can upgrade instantly and get immediate access to more GPU hours and features. Downgrades take effect at the end of your billing cycle.',
  },
  {
    q: 'What happens when I exceed my GPU hours?',
    a: 'On paid plans, extra GPU hours are automatically billed at your plan\'s per-hour rate. On the Starter plan, training pauses until your next monthly cycle.',
  },
  {
    q: 'How do credits work?',
    a: 'Credits are pre-paid funds added to your balance. They cover extra GPU hours beyond your plan\'s included allocation. Credits never expire.',
  },
  {
    q: 'Can I cancel anytime?',
    a: 'Yes. Cancel with one click — no penalties, no questions asked. You keep access to your plan\'s features until the end of your billing period.',
  },
]

/* ─── Quick-Add Amounts ──────────────────────────────────────────── */

const QUICK_AMOUNTS = [10, 25, 50, 100]

/* ─── Helpers ─────────────────────────────────────────────────────── */

function formatCurrency(amount: number) {
  return new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD' }).format(amount)
}

/* ─── Card Form (Stripe Elements) ─────────────────────────────────── */

const CARD_ELEMENT_OPTIONS = {
  style: {
    base: {
      fontSize: '16px',
      fontFamily: 'Inter, system-ui, sans-serif',
      color: '#e5e7eb',
      '::placeholder': { color: '#6b7280' },
    },
    invalid: { color: '#ef4444' },
  },
}

function CardForm({ onSuccess, onCancel }: { onSuccess: () => void; onCancel: () => void }) {
  const stripe = useStripe()
  const elements = useElements()
  const setupIntent = useSetupIntent()
  const savePaymentMethod = useSavePaymentMethod()
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!stripe || !elements) return

    setLoading(true)
    setError('')

    try {
      const { client_secret } = await setupIntent.mutateAsync()
      const cardElement = elements.getElement(CardElement)
      if (!cardElement) throw new Error('Card element not found')

      const result = await stripe.confirmCardSetup(client_secret, {
        payment_method: { card: cardElement },
      })

      if (result.error) {
        setError(result.error.message || 'Card setup failed')
        setLoading(false)
        return
      }

      const pmId = result.setupIntent?.payment_method
      if (typeof pmId === 'string') {
        await savePaymentMethod.mutateAsync({ payment_method_id: pmId })
      }

      onSuccess()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Something went wrong')
    } finally {
      setLoading(false)
    }
  }

  return (
    <form onSubmit={handleSubmit} className="space-y-5">
      <p className="text-sm text-gray-500 leading-relaxed">
        Secured by Stripe. We never see your full card number.
      </p>
      <div className="rounded-xl border border-gray-700 px-4 py-3.5 bg-gray-800">
        <CardElement options={CARD_ELEMENT_OPTIONS} />
      </div>
      {error && (
        <p className="text-sm text-red-500 flex items-center gap-1.5">
          <XCircle className="w-4 h-4" /> {error}
        </p>
      )}
      <div className="flex gap-3 pt-1">
        <Button variant="ghost" className="flex-1" onClick={onCancel} type="button">
          Cancel
        </Button>
        <Button type="submit" className="flex-1" loading={loading} disabled={!stripe} icon={<CreditCard className="w-4 h-4" />}>
          Save Card
        </Button>
      </div>
    </form>
  )
}

/* ─── Animation ──────────────────────────────────────────────────── */

import { fadeUp } from '@/utils/animations'
import { useToast } from '@/hooks/useToast'

/* ─── Main Billing Page ──────────────────────────────────────────── */

function BillingContent({ stripePromise }: { stripePromise: ReturnType<typeof loadStripe> | null }) {
  const user = useAuthStore((s) => s.user)
  const updateBalance = useAuthStore((s) => s.updateBalance)
  const updatePlan = useAuthStore((s) => s.updatePlan)
  const { refetch: refetchAccount } = useAccount()
  const { data: billing, refetch: refetchBilling } = useBillingOverview()

  const subscribe = useSubscribe()
  const chargeCredits = useChargeCredits()
  const cancelSub = useCancelSubscription()
  const deleteCard = useDeletePaymentMethod()

  const [showCardModal, setShowCardModal] = useState(false)
  const [showCancelModal, setShowCancelModal] = useState(false)
  const [showRemoveCardModal, setShowRemoveCardModal] = useState(false)
  const [showCreditsModal, setShowCreditsModal] = useState(false)
  const [selectedAmount, setSelectedAmount] = useState<number>(25)
  const [isCustomAmount, setIsCustomAmount] = useState(false)
  const [customAmount, setCustomAmount] = useState('25')
  const { showSuccess, showError } = useToast()
  const [openFaq, setOpenFaq] = useState<number | null>(null)
  const [showEnterpriseModal, setShowEnterpriseModal] = useState(false)
  const [enterpriseForm, setEnterpriseForm] = useState({ company: '', email: user?.email ?? '', gpu_hours: '250', message: '' })
  const [enterpriseLoading, setEnterpriseLoading] = useState(false)

  const currentPlan = billing?.plan || user?.plan || 'free'
  const balance = billing?.balance ?? user?.balance ?? 0
  const pm = billing?.payment_method
  const hasCard = pm?.has_card ?? false
  const chargeAmount = isCustomAmount ? (parseFloat(customAmount) || 0) : selectedAmount

  /* ── Handlers ── */

  const handleBuyCredits = () => {
    if (!chargeAmount || chargeAmount <= 0) return
    if (!hasCard) {
      showError('Add a payment method first')
      setShowCreditsModal(false)
      setShowCardModal(true)
      return
    }
    chargeCredits.mutate(
      { amount: chargeAmount },
      {
        onSuccess: (data) => {
          showSuccess(`${formatCurrency(chargeAmount)} added to your balance`)
          if (data?.balance != null) updateBalance(data.balance)
          refetchBilling()
          setShowCreditsModal(false)
        },
        onError: (err) => {
          showError(err instanceof Error ? err.message : 'Payment failed')
        },
      },
    )
  }

  const handleSubscribe = (planId: string) => {
    if (!hasCard) {
      showError('Add a payment method first')
      setShowCardModal(true)
      return
    }
    subscribe.mutate(
      { plan_id: planId },
      {
        onSuccess: () => {
          showSuccess('Plan upgraded successfully!')
          refetchBilling()
          refetchAccount().then((r) => {
            if (r.data) {
              updateBalance(r.data.balance)
              updatePlan(r.data.plan)
            }
          })
        },
        onError: (err) =>
          showError(err instanceof Error ? err.message : 'Upgrade failed'),
      },
    )
  }

  const handleCancelSub = () => {
    cancelSub.mutate(undefined, {
      onSuccess: () => {
        showSuccess('Subscription cancelled')
        setShowCancelModal(false)
        refetchBilling()
        refetchAccount().then((r) => {
          if (r.data) updatePlan(r.data.plan)
        })
      },
      onError: (err) =>
        showError(err instanceof Error ? err.message : 'Cancel failed'),
    })
  }

  const handleRemoveCard = () => {
    deleteCard.mutate(undefined, {
      onSuccess: () => {
        showSuccess('Card removed')
        setShowRemoveCardModal(false)
        refetchBilling()
      },
      onError: (err) =>
        showError(err instanceof Error ? err.message : 'Failed'),
    })
  }

  const handleEnterpriseContact = async () => {
    if (!enterpriseForm.email.trim()) {
      showError('Email is required')
      return
    }
    setEnterpriseLoading(true)
    try {
      await api.post('/client/billing/contact-sales', enterpriseForm)
      showSuccess('Inquiry sent! Our team will reach out shortly.')
      setShowEnterpriseModal(false)
      setEnterpriseForm({ company: '', email: user?.email ?? '', gpu_hours: '250', message: '' })
    } catch (err) {
      showError(err instanceof Error ? err.message : 'Failed to send inquiry')
    } finally {
      setEnterpriseLoading(false)
    }
  }

  return (
    <PageShell title="Plans & Pricing" subtitle="Choose the right plan for your workload and scale as you grow.">
      {/* ── Balance Strip ── */}
      <motion.div {...fadeUp(0)} className="mb-10 sm:mb-24">
        <Card className="!p-6">
          <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-5">
            <div className="flex items-center gap-5">
              <div className="w-14 h-14 rounded-2xl bg-brand-500/15 flex items-center justify-center shrink-0">
                <Wallet className="w-7 h-7 text-brand-400" />
              </div>
              <div>
                <p className="text-[11px] font-semibold text-gray-400 uppercase tracking-[0.12em] mb-1">Credit Balance</p>
                <p className="text-3xl font-bold text-white font-mono tracking-tight leading-none">{formatCurrency(balance)}</p>
              </div>
            </div>
            <div className="flex items-center gap-5">
              {hasCard && pm && (
                <span className="hidden sm:flex items-center gap-2 text-[13px] text-gray-400">
                  <CreditCard className="w-4 h-4" />
                  {pm.brand} ···· {pm.last4}
                </span>
              )}
              <Button
                size="sm"
                icon={<Plus className="w-4 h-4" />}
                onClick={() => {
                  setIsCustomAmount(false)
                  setSelectedAmount(25)
                  setShowCreditsModal(true)
                }}
              >
                Add Credits
              </Button>
            </div>
          </div>
        </Card>
      </motion.div>

      {/* ── Plan Cards ── */}
      <motion.div {...fadeUp(0.08)} className="mb-16 sm:mb-[20rem]">
        <div className="grid grid-cols-1 sm:grid-cols-3 gap-5 sm:gap-7">
          {PLANS.map((plan) => {
            const isCurrent = currentPlan === plan.id
            const isDowngrade =
              (currentPlan === 'enterprise' && plan.id !== 'enterprise') ||
              (currentPlan === 'pro' && plan.id === 'free')
            const isUpgrade = !isCurrent && !isDowngrade

            return (
              <div
                key={plan.id}
                className={`relative rounded-2xl border transition-all duration-200 ${
                  plan.popular && !isCurrent
                    ? 'border-brand-400 shadow-glow ring-1 ring-brand-400/30'
                    : isCurrent
                      ? 'border-brand-500/50 ring-2 ring-brand-500'
                      : 'border-gray-700/60 hover:border-gray-600 hover:shadow-card'
                }`}
              >
                {/* Most popular badge */}
                {plan.popular && !isCurrent && (
                  <div className="absolute -top-3.5 left-1/2 -translate-x-1/2">
                    <span className="inline-flex items-center gap-1.5 px-3.5 py-1 rounded-full text-xs font-semibold bg-brand-500 text-white shadow-sm whitespace-nowrap">
                      <Sparkles className="w-3 h-3" />
                      Most Popular
                    </span>
                  </div>
                )}

                <div className="p-8 flex flex-col h-full">
                  {/* Icon + Name */}
                  <div className="flex items-center gap-3.5 mb-3">
                    <div className={`w-11 h-11 rounded-xl flex items-center justify-center ${plan.bg}`}>
                      <plan.icon className={`w-5 h-5 ${plan.color}`} />
                    </div>
                    <span className="text-lg font-semibold text-white">{plan.name}</span>
                    {isCurrent && <Badge variant="success" dot>Active</Badge>}
                  </div>

                  {/* Tagline */}
                  <p className="text-[13px] text-gray-500 leading-relaxed mb-8">{plan.tagline}</p>

                  {/* Price */}
                  <div className="mb-8">
                    <div className="flex items-baseline gap-1.5">
                      <span className="text-5xl font-extrabold text-white tracking-tight leading-none">{plan.priceLabel}</span>
                      {plan.price > 0 && <span className="text-lg text-gray-400 font-medium">/mo</span>}
                    </div>
                  </div>

                  {/* CTA */}
                  <Button
                    variant={isCurrent ? 'ghost' : plan.popular ? 'primary' : 'secondary'}
                    size="lg"
                    className={`w-full mb-8 ${plan.popular && !isCurrent ? 'shadow-sm' : ''}`}
                    disabled={isCurrent || isDowngrade}
                    loading={plan.id !== 'enterprise' && subscribe.isPending}
                    onClick={() => {
                      if (!isUpgrade) return
                      if (plan.id === 'enterprise') {
                        setShowEnterpriseModal(true)
                      } else {
                        handleSubscribe(plan.id)
                      }
                    }}
                    icon={
                      isCurrent
                        ? <CheckCircle className="w-4 h-4" />
                        : isUpgrade
                          ? plan.id === 'enterprise' ? <Send className="w-4 h-4" /> : <ArrowRight className="w-4 h-4" />
                          : undefined
                    }
                  >
                    {isCurrent ? plan.ctaCurrent : isDowngrade ? 'Current plan is higher' : plan.id === 'enterprise' ? 'Contact Sales' : plan.ctaAction}
                  </Button>

                  {/* Divider */}
                  <div className="border-t border-gray-700/50 mb-7" />

                  {/* Features */}
                  <ul className="space-y-4 flex-1">
                    {plan.features.map((f) => (
                      <li key={f} className="flex items-start gap-3">
                        <CheckCircle className="w-[18px] h-[18px] text-brand-500 shrink-0 mt-[1px]" />
                        <span className="text-[14px] leading-snug text-gray-300">{f}</span>
                      </li>
                    ))}
                  </ul>

                  {/* Cancel link for current paid plan */}
                  {isCurrent && plan.price > 0 && (
                    <button
                      onClick={() => setShowCancelModal(true)}
                      className="mt-8 text-[13px] text-gray-400 hover:text-red-500 transition-colors"
                    >
                      Cancel subscription
                    </button>
                  )}
                </div>
              </div>
            )
          })}
        </div>
      </motion.div>

      {/* ── Compare All Features ── */}
      <motion.div {...fadeUp(0.16)} className="mb-20">
        <div className="text-center mb-12">
          <h2 className="text-2xl font-bold text-white tracking-tight">Compare all features</h2>
          <p className="text-[14px] text-gray-400 mt-2.5">See exactly what's included in each plan</p>
        </div>

        <Card padding="none" className="overflow-hidden border-gray-700/60">
          {/* Header */}
          <div className="grid grid-cols-4 border-b border-gray-700/60">
            <div className="px-7 py-6 bg-gray-800/50">
              <span className="text-xs font-semibold text-gray-400 uppercase tracking-wider">Feature</span>
            </div>
            {PLANS.map((plan) => {
              const isPro = plan.id === 'pro'
              const isCur = currentPlan === plan.id
              return (
                <div
                  key={plan.id}
                  className={`px-5 py-6 text-center ${
                    isPro ? 'bg-brand-500/10 border-x border-brand-500/20' : 'bg-gray-800/50'
                  }`}
                >
                  <div className="flex items-center justify-center gap-2 mb-1.5">
                    <plan.icon className={`w-4 h-4 ${plan.color}`} />
                    <span className={`text-sm font-bold ${isPro ? 'text-brand-400' : 'text-gray-200'} uppercase tracking-wider`}>
                      {plan.name}
                    </span>
                    {isCur && (
                      <span className="text-[10px] font-semibold text-brand-400 bg-brand-500/20 px-1.5 py-0.5 rounded-full leading-none">
                        You
                      </span>
                    )}
                  </div>
                  <span className={`text-xs ${isPro ? 'text-brand-500' : 'text-gray-400'} font-medium`}>
                    {plan.price === 0 ? 'Free' : `$${plan.price}/mo`}
                  </span>
                </div>
              )
            })}
          </div>

          {/* Grouped rows */}
          {COMPARISON_GROUPS.map((group) => (
            <div key={group.category}>
              {/* Category label */}
              <div className="grid grid-cols-4 border-b border-gray-700/40 bg-gray-800/30">
                <div className="col-span-4 px-7 py-2.5">
                  <span className="text-[11px] font-bold text-gray-400 uppercase tracking-[0.1em]">{group.category}</span>
                </div>
              </div>

              {/* Feature rows */}
              {group.rows.map((row) => (
                <div
                  key={row.feature}
                  className="grid grid-cols-4 border-b border-gray-700/40 last:border-b-0 transition-colors hover:bg-gray-800/40 group"
                >
                  <div className="px-7 py-4 flex items-center">
                    <span className="text-[14px] text-gray-300 group-hover:text-white transition-colors">{row.feature}</span>
                  </div>
                  <div className="px-5 py-4 flex items-center justify-center">
                    {renderCell(row.starter)}
                  </div>
                  <div className="px-5 py-4 flex items-center justify-center bg-brand-500/5 border-x border-brand-500/10">
                    {renderCell(row.pro, true)}
                  </div>
                  <div className="px-5 py-4 flex items-center justify-center">
                    {renderCell(row.enterprise)}
                  </div>
                </div>
              ))}
            </div>
          ))}
        </Card>
      </motion.div>

      {/* ── FAQ ── */}
      <motion.div {...fadeUp(0.24)} className="mb-12">
        <div className="text-center mb-10">
          <h2 className="text-2xl font-bold text-white tracking-tight">Frequently asked questions</h2>
          <p className="text-[14px] text-gray-400 mt-2.5">Everything you need to know about billing and plans</p>
        </div>

        <div className="max-w-2xl mx-auto divide-y divide-gray-700/50 border border-gray-700/60 rounded-2xl overflow-hidden bg-gray-800/30 shadow-sm">
          {FAQ.map((item, i) => {
            const isOpen = openFaq === i
            return (
              <div key={i} className={isOpen ? 'bg-gray-800/50' : ''}>
                <button
                  onClick={() => setOpenFaq(isOpen ? null : i)}
                  className="w-full flex items-center justify-between px-7 py-5 text-left hover:bg-gray-800/40 transition-colors"
                >
                  <div className="flex items-center gap-3.5 pr-8">
                    <span className={`w-7 h-7 rounded-lg flex items-center justify-center text-xs font-bold shrink-0 transition-colors ${
                      isOpen ? 'bg-brand-500/20 text-brand-400' : 'bg-gray-700/60 text-gray-400'
                    }`}>
                      {i + 1}
                    </span>
                    <span className="text-[15px] font-medium text-white">{item.q}</span>
                  </div>
                  <ChevronDown
                    className={`w-5 h-5 text-gray-400 shrink-0 transition-transform duration-200 ${
                      isOpen ? 'rotate-180 text-brand-500' : ''
                    }`}
                  />
                </button>
                <AnimatePresence>
                  {isOpen && (
                    <motion.div
                      initial={{ height: 0, opacity: 0 }}
                      animate={{ height: 'auto', opacity: 1 }}
                      exit={{ height: 0, opacity: 0 }}
                      transition={{ duration: 0.2, ease: [0.25, 0.1, 0.25, 1] }}
                      className="overflow-hidden"
                    >
                      <p className="px-7 pl-[4.25rem] pb-6 text-[14px] text-gray-400 leading-relaxed">{item.a}</p>
                    </motion.div>
                  )}
                </AnimatePresence>
              </div>
            )
          })}
        </div>
      </motion.div>

      {/* ────────────────────── Modals ────────────────────── */}

      {/* Credits Modal */}
      <Modal open={showCreditsModal} onClose={() => setShowCreditsModal(false)} title="Top up your balance" size="sm">
        <div className="space-y-7 pt-1">
          <p className="text-[14px] text-gray-500 leading-relaxed">
            Pre-pay for extra GPU hours beyond your plan. Credits are added instantly and never expire.
          </p>

          {/* Amount selector */}
          <div>
            <label className="block text-[13px] font-semibold text-text-secondary mb-3">Select amount</label>
            <div className="grid grid-cols-4 gap-3">
              {QUICK_AMOUNTS.map((amount) => (
                <button
                  key={amount}
                  onClick={() => {
                    setSelectedAmount(amount)
                    setIsCustomAmount(false)
                  }}
                  className={`py-3.5 rounded-xl border-2 text-[15px] font-bold transition-all active:scale-[0.97] ${
                    !isCustomAmount && selectedAmount === amount
                      ? 'border-brand-500 bg-brand-500/15 text-brand-400'
                      : 'border-white/10 bg-white/5 text-text-primary hover:border-brand-500/40 hover:bg-brand-500/10'
                  }`}
                >
                  ${amount}
                </button>
              ))}
            </div>
            <button
              onClick={() => setIsCustomAmount(true)}
              className={`w-full mt-3 py-3.5 rounded-xl border-2 border-dashed text-sm font-medium transition-all ${
                isCustomAmount
                  ? 'border-brand-500 bg-brand-500/15 text-brand-400'
                  : 'border-white/10 text-text-tertiary hover:border-white/20 hover:text-text-secondary'
              }`}
            >
              Custom amount
            </button>
          </div>

          {/* Custom input */}
          <AnimatePresence>
            {isCustomAmount && (
              <motion.div
                initial={{ height: 0, opacity: 0 }}
                animate={{ height: 'auto', opacity: 1 }}
                exit={{ height: 0, opacity: 0 }}
                transition={{ duration: 0.15 }}
                className="overflow-hidden"
              >
                <Input
                  label="Amount (USD)"
                  type="number"
                  min="1"
                  value={customAmount}
                  onChange={(e) => setCustomAmount(e.target.value)}
                  icon={<CreditCard className="w-4 h-4" />}
                />
              </motion.div>
            )}
          </AnimatePresence>

          {/* Payment info */}
          <div className="flex items-center justify-center gap-2 text-[13px] text-gray-400">
            {hasCard && pm ? (
              <span className="flex items-center gap-1.5">
                <CreditCard className="w-3.5 h-3.5" />
                Charges {pm.brand} ···· {pm.last4}
              </span>
            ) : (
              <button
                onClick={() => {
                  setShowCreditsModal(false)
                  setShowCardModal(true)
                }}
                className="flex items-center gap-1.5 text-brand-500 hover:text-brand-600 transition-colors font-medium"
              >
                <Plus className="w-3.5 h-3.5" />
                Add a payment method first
              </button>
            )}
          </div>

          {/* CTA */}
          <Button
            onClick={handleBuyCredits}
            className="w-full"
            size="lg"
            loading={chargeCredits.isPending}
            disabled={!hasCard || chargeAmount <= 0}
            icon={<Wallet className="w-4 h-4" />}
          >
            Add {formatCurrency(chargeAmount)} to balance
          </Button>
        </div>
      </Modal>

      {/* Card Modal */}
      <Modal open={showCardModal} onClose={() => setShowCardModal(false)} title={hasCard ? 'Update Card' : 'Add Payment Method'} size="sm">
        {stripePromise ? (
          <Elements stripe={stripePromise}>
            <CardForm
              onSuccess={() => {
                setShowCardModal(false)
                showSuccess('Card saved!')
                refetchBilling()
              }}
              onCancel={() => setShowCardModal(false)}
            />
          </Elements>
        ) : (
          <div className="text-center py-8">
            <CreditCard className="w-12 h-12 text-gray-300 mx-auto mb-4" />
            <p className="text-sm text-gray-500">Payment processing unavailable.</p>
            <p className="text-xs text-gray-400 mt-1">Stripe is not configured for this environment.</p>
          </div>
        )}
      </Modal>

      {/* Cancel Modal */}
      <Modal open={showCancelModal} onClose={() => setShowCancelModal(false)} title="Cancel Subscription" size="sm">
        <div className="space-y-6 pt-1">
          <div className="flex items-start gap-3.5 p-4 bg-amber-500/10 rounded-xl border border-amber-500/20">
            <AlertTriangle className="w-5 h-5 text-amber-400 shrink-0 mt-0.5" />
            <p className="text-[14px] text-amber-300 leading-relaxed">
              You'll be downgraded to the Starter plan immediately. Any pending extra-training charges will still be billed.
            </p>
          </div>
          <div className="flex gap-3">
            <Button variant="ghost" className="flex-1" onClick={() => setShowCancelModal(false)}>
              Keep Plan
            </Button>
            <Button variant="danger" className="flex-1" loading={cancelSub.isPending} onClick={handleCancelSub}>
              Cancel Subscription
            </Button>
          </div>
        </div>
      </Modal>

      {/* Remove Card Modal */}
      <Modal open={showRemoveCardModal} onClose={() => setShowRemoveCardModal(false)} title="Remove Card" size="sm">
        <div className="space-y-6 pt-1">
          <div className="flex items-start gap-3.5 p-4 bg-red-500/10 rounded-xl border border-red-500/20">
            <AlertTriangle className="w-5 h-5 text-red-400 shrink-0 mt-0.5" />
            <p className="text-[14px] text-red-300 leading-relaxed">
              This will disable auto-billing and subscriptions. You can add a new card at any time.
            </p>
          </div>
          <div className="flex gap-3">
            <Button variant="ghost" className="flex-1" onClick={() => setShowRemoveCardModal(false)}>
              Keep Card
            </Button>
            <Button variant="danger" className="flex-1" loading={deleteCard.isPending} onClick={handleRemoveCard}>
              Remove Card
            </Button>
          </div>
        </div>
      </Modal>

      {/* Enterprise Contact Modal */}
      <Modal open={showEnterpriseModal} onClose={() => setShowEnterpriseModal(false)} title="Enterprise Partnership" size="md">
        <div className="space-y-6 pt-1">
          <div className="flex items-start gap-3.5 p-4 bg-amber-500/10 rounded-xl border border-amber-500/20">
            <Building2 className="w-5 h-5 text-amber-400 shrink-0 mt-0.5" />
            <div>
              <p className="text-[14px] font-medium text-amber-300 mb-1">Custom enterprise solutions</p>
              <p className="text-[13px] text-amber-200/80 leading-relaxed">
                Our team will work with you on dedicated GPU clusters, custom SLAs, volume pricing, and team management features.
              </p>
            </div>
          </div>

          <div className="space-y-4">
            <div>
              <label className="block text-[13px] font-semibold text-text-secondary mb-1.5">Company</label>
              <Input
                placeholder="Your company name"
                value={enterpriseForm.company}
                onChange={(e) => setEnterpriseForm((f) => ({ ...f, company: e.target.value }))}
              />
            </div>
            <div>
              <label className="block text-[13px] font-semibold text-text-secondary mb-1.5">Email</label>
              <Input
                type="email"
                placeholder="you@company.com"
                value={enterpriseForm.email}
                onChange={(e) => setEnterpriseForm((f) => ({ ...f, email: e.target.value }))}
              />
            </div>
            <div>
              <label className="block text-[13px] font-semibold text-text-secondary mb-1.5">Estimated GPU hours / month</label>
              <Input
                placeholder="e.g. 250, 500, 1000+"
                value={enterpriseForm.gpu_hours}
                onChange={(e) => setEnterpriseForm((f) => ({ ...f, gpu_hours: e.target.value }))}
              />
            </div>
            <div>
              <label className="block text-[13px] font-semibold text-text-secondary mb-1.5">Message (optional)</label>
              <textarea
                className="w-full rounded-xl border border-white/10 bg-surface-2 px-4 py-3 text-sm text-text-primary placeholder-text-tertiary focus:outline-none focus:ring-2 focus:ring-brand-500 focus:border-transparent resize-none"
                rows={3}
                placeholder="Tell us about your use case, team size, or any specific requirements..."
                value={enterpriseForm.message}
                onChange={(e) => setEnterpriseForm((f) => ({ ...f, message: e.target.value }))}
              />
            </div>
          </div>

          <div className="flex gap-3 pt-1">
            <Button variant="ghost" className="flex-1" onClick={() => setShowEnterpriseModal(false)}>
              Cancel
            </Button>
            <Button
              className="flex-1"
              loading={enterpriseLoading}
              disabled={!enterpriseForm.email.trim()}
              onClick={handleEnterpriseContact}
              icon={<Send className="w-4 h-4" />}
            >
              Send Inquiry
            </Button>
          </div>
        </div>
      </Modal>
    </PageShell>
  )
}

/* ─── Wrapper with Stripe Provider ────────────────────────────────── */

export default function Billing() {
  const { data: billing } = useBillingOverview()
  const stripeKey = billing?.stripe_publishable_key || import.meta.env.VITE_STRIPE_PUBLISHABLE_KEY || ''

  const stripePromise = useMemo(
    () => (stripeKey ? loadStripe(stripeKey) : null),
    [stripeKey],
  )

  return <BillingContent stripePromise={stripePromise} />
}
