import { Shield, AlertTriangle } from 'lucide-react'
import Button from '@/components/ui/Button'
import { useTranslation } from '@/i18n/translations'

export default function PrivacyTab() {
  const t = useTranslation()

  return (
    <div className="space-y-8">
      <section>
        <h3 className="text-base font-semibold text-gray-900 mb-1">{t.privacy.title}</h3>
        <p className="text-sm text-gray-500 mb-5">{t.privacy.desc}</p>

        <div className="space-y-5">
          <div className="flex items-start gap-3 p-4 bg-gray-50 rounded-xl border border-gray-100">
            <Shield className="w-5 h-5 text-brand-500 mt-0.5 shrink-0" />
            <div>
              <p className="text-sm font-medium text-gray-900">{t.privacy.dataRetention}</p>
              <p className="text-sm text-gray-500 mt-1">
                {t.privacy.dataRetentionDesc}
              </p>
            </div>
          </div>

          <div className="flex items-start gap-3 p-4 bg-gray-50 rounded-xl border border-gray-100">
            <Shield className="w-5 h-5 text-brand-500 mt-0.5 shrink-0" />
            <div>
              <p className="text-sm font-medium text-gray-900">{t.privacy.encryption}</p>
              <p className="text-sm text-gray-500 mt-1">
                {t.privacy.encryptionDesc}
              </p>
            </div>
          </div>
        </div>
      </section>

      {/* Delete Account */}
      <section>
        <h3 className="text-base font-semibold text-gray-900 mb-1">{t.privacy.dangerZone}</h3>
        <p className="text-sm text-gray-500 mb-5">{t.privacy.dangerZoneDesc}</p>

        <div className="flex items-start gap-3 p-4 bg-red-50 rounded-xl border border-red-100">
          <AlertTriangle className="w-5 h-5 text-red-500 mt-0.5 shrink-0" />
          <div className="flex-1">
            <p className="text-sm font-medium text-red-900">{t.privacy.deleteAccount}</p>
            <p className="text-sm text-red-600 mt-1">
              {t.privacy.deleteAccountDesc}
            </p>
            <Button variant="danger" size="sm" className="mt-3" disabled>
              {t.privacy.deleteAccountBtn}
            </Button>
          </div>
        </div>
      </section>
    </div>
  )
}
