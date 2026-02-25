import { useState } from 'react'
import { Copy, Check } from 'lucide-react'
import Badge from '@/components/ui/Badge'
import { useAuthStore } from '@/store/auth'
import { useTranslation } from '@/i18n/translations'

export default function AccountTab() {
  const user = useAuthStore((s) => s.user)
  const [copied, setCopied] = useState(false)
  const t = useTranslation()

  const copyWalletId = () => {
    if (!user?.wallet_id) return
    navigator.clipboard.writeText(user.wallet_id)
    setCopied(true)
    setTimeout(() => setCopied(false), 2000)
  }

  return (
    <div className="space-y-8">
      <section>
        <h3 className="text-base font-semibold text-gray-900 mb-1">{t.account.title}</h3>
        <p className="text-sm text-gray-500 mb-5">{t.account.desc}</p>

        <div className="space-y-5">
          {/* Email */}
          <div>
            <label className="block text-xs font-medium text-gray-500 mb-1">{t.account.email}</label>
            <p className="text-sm font-medium text-gray-900">{user?.email ?? '—'}</p>
          </div>

          {/* Wallet ID */}
          <div>
            <label className="block text-xs font-medium text-gray-500 mb-1">{t.account.walletId}</label>
            <div className="flex items-center gap-2">
              <code className="text-sm font-mono text-gray-900 bg-gray-50 px-3 py-1.5 rounded-lg border border-gray-100 truncate flex-1">
                {user?.wallet_id ?? '—'}
              </code>
              <button
                onClick={copyWalletId}
                className="p-2 rounded-lg text-gray-400 hover:text-gray-600 hover:bg-gray-100 transition-colors shrink-0"
              >
                {copied ? <Check className="w-4 h-4 text-emerald-500" /> : <Copy className="w-4 h-4" />}
              </button>
            </div>
          </div>

          {/* Plan */}
          <div>
            <label className="block text-xs font-medium text-gray-500 mb-1">{t.account.plan}</label>
            <div className="flex items-center gap-2">
              <span className="text-sm font-semibold text-gray-900 capitalize">{user?.plan ?? 'free'}</span>
              <Badge variant={user?.plan === 'pro' ? 'purple' : user?.plan === 'enterprise' ? 'warning' : 'default'}>
                {user?.plan === 'free' || !user?.plan ? t.account.freeTier : t.account.active}
              </Badge>
            </div>
          </div>
        </div>
      </section>
    </div>
  )
}
