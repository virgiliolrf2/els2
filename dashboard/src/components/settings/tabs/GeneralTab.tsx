import { Sun, Moon, Monitor } from 'lucide-react'
import Input from '@/components/ui/Input'
import Select from '@/components/ui/Select'
import Toggle from '@/components/ui/Toggle'
import { useSettingsStore } from '@/store/settings'
import { useAuthStore } from '@/store/auth'
import { useTranslation } from '@/i18n/translations'

const THEME_ICONS = { light: Sun, dark: Moon, auto: Monitor } as const

export default function GeneralTab() {
  const user = useAuthStore((s) => s.user)
  const displayName = useSettingsStore((s) => s.displayName)
  const setDisplayName = useSettingsStore((s) => s.setDisplayName)
  const jobRole = useSettingsStore((s) => s.jobRole)
  const setJobRole = useSettingsStore((s) => s.setJobRole)
  const preferences = useSettingsStore((s) => s.preferences)
  const setPreferences = useSettingsStore((s) => s.setPreferences)
  const theme = useSettingsStore((s) => s.theme)
  const setTheme = useSettingsStore((s) => s.setTheme)
  const chatFont = useSettingsStore((s) => s.chatFont)
  const setChatFont = useSettingsStore((s) => s.setChatFont)
  const language = useSettingsStore((s) => s.language)
  const setLanguage = useSettingsStore((s) => s.setLanguage)
  const emailNotifs = useSettingsStore((s) => s.emailNotifs)
  const setEmailNotifs = useSettingsStore((s) => s.setEmailNotifs)
  const jobCompleteAlerts = useSettingsStore((s) => s.jobCompleteAlerts)
  const setJobCompleteAlerts = useSettingsStore((s) => s.setJobCompleteAlerts)
  const jobFailedAlerts = useSettingsStore((s) => s.jobFailedAlerts)
  const setJobFailedAlerts = useSettingsStore((s) => s.setJobFailedAlerts)

  const t = useTranslation()

  const emailPrefix = user?.email?.split('@')[0] ?? ''

  const JOB_ROLES = [
    { value: '', label: t.general.jobRoleDefault },
    { value: 'developer', label: t.general.jobRoles.developer },
    { value: 'ml-engineer', label: t.general.jobRoles.mlEngineer },
    { value: 'researcher', label: t.general.jobRoles.researcher },
    { value: 'student', label: t.general.jobRoles.student },
    { value: 'manager', label: t.general.jobRoles.manager },
    { value: 'other', label: t.general.jobRoles.other },
  ]

  const FONT_OPTIONS = [
    { value: 'default', label: t.general.fontDefault },
    { value: 'sans', label: t.general.fontSans },
    { value: 'system', label: t.general.fontSystem },
    { value: 'dyslexia', label: t.general.fontDyslexia },
  ]

  const LANGUAGE_OPTIONS = [
    { value: 'pt', label: t.general.langPt },
    { value: 'en', label: t.general.langEn },
  ]

  const THEME_CARDS: { value: 'light' | 'dark' | 'auto'; label: string }[] = [
    { value: 'light', label: t.general.themeLight },
    { value: 'dark', label: t.general.themeDark },
    { value: 'auto', label: t.general.themeAuto },
  ]

  return (
    <div className="space-y-10">
      {/* Perfil */}
      <section>
        <h3 className="text-base font-semibold text-white mb-1">{t.general.profile}</h3>
        <p className="text-sm text-gray-500 mb-5">{t.general.profileDesc}</p>
        <div className="space-y-4">
          <Input
            label={t.general.fullName}
            value={displayName || emailPrefix}
            onChange={(e) => setDisplayName(e.target.value)}
          />
          <Input
            label={t.general.nickname}
            value={displayName || emailPrefix}
            onChange={(e) => setDisplayName(e.target.value)}
            hint={t.general.nicknameHint}
          />
          <Select
            label={t.general.jobRole}
            options={JOB_ROLES}
            value={jobRole}
            onChange={(e) => setJobRole(e.target.value)}
          />
          <div className="space-y-1.5">
            <label className="block text-sm font-medium text-gray-300">
              {t.general.preferencesLabel}
            </label>
            <textarea
              className="w-full rounded-xl border border-gray-600/50 bg-gray-800/50 px-4 py-2.5 text-sm text-white placeholder:text-gray-500 focus:outline-none focus:ring-2 focus:ring-brand-500 focus:border-transparent resize-none"
              rows={3}
              placeholder={t.general.preferencesPlaceholder}
              value={preferences}
              onChange={(e) => setPreferences(e.target.value)}
            />
            <p className="text-xs text-gray-500">{t.general.preferencesHint}</p>
          </div>
        </div>
      </section>

      {/* Notificações */}
      <section>
        <h3 className="text-base font-semibold text-white mb-1">{t.general.notifications}</h3>
        <p className="text-sm text-gray-500 mb-5">{t.general.notificationsDesc}</p>
        <div className="space-y-4">
          <div>
            <Toggle label={t.general.emailNotifs} enabled={emailNotifs} onChange={setEmailNotifs} />
            <p className="text-xs text-gray-400 mt-1 ml-14">{t.general.emailNotifsDesc}</p>
          </div>
          <div>
            <Toggle label={t.general.jobCompleteAlerts} enabled={jobCompleteAlerts} onChange={setJobCompleteAlerts} />
            <p className="text-xs text-gray-400 mt-1 ml-14">{t.general.jobCompleteAlertsDesc}</p>
          </div>
          <div>
            <Toggle label={t.general.jobFailedAlerts} enabled={jobFailedAlerts} onChange={setJobFailedAlerts} />
            <p className="text-xs text-gray-400 mt-1 ml-14">{t.general.jobFailedAlertsDesc}</p>
          </div>
        </div>
      </section>

      {/* Aparência */}
      <section>
        <h3 className="text-base font-semibold text-white mb-1">{t.general.appearance}</h3>
        <p className="text-sm text-gray-500 mb-5">{t.general.appearanceDesc}</p>

        <div className="space-y-5">
          {/* Theme cards */}
          <div>
            <label className="block text-sm font-medium text-gray-300 mb-3">{t.general.colorMode}</label>
            <div className="grid grid-cols-3 gap-3">
              {THEME_CARDS.map((tc) => {
                const Icon = THEME_ICONS[tc.value]
                return (
                  <button
                    key={tc.value}
                    onClick={() => setTheme(tc.value)}
                    className={`flex flex-col items-center gap-2 p-4 rounded-xl border-2 transition-all ${theme === tc.value
                        ? 'border-brand-500 bg-brand-500/10'
                        : 'border-gray-600/50 hover:border-gray-500 bg-gray-800/50'
                      }`}
                  >
                    <div className={`w-10 h-10 rounded-lg flex items-center justify-center ${theme === tc.value ? 'bg-brand-500/20' : 'bg-gray-700/50'
                      }`}>
                      <Icon className={`w-5 h-5 ${theme === tc.value ? 'text-brand-600' : 'text-gray-500'}`} />
                    </div>
                    <span className={`text-sm font-medium ${theme === tc.value ? 'text-brand-400' : 'text-gray-300'}`}>
                      {tc.label}
                    </span>
                  </button>
                )
              })}
            </div>
          </div>

          {/* Font selector */}
          <Select
            label={t.general.chatFont}
            options={FONT_OPTIONS}
            value={chatFont}
            onChange={(e) => setChatFont(e.target.value as typeof chatFont)}
          />

          {/* Language */}
          <Select
            label={t.general.language}
            options={LANGUAGE_OPTIONS}
            value={language}
            onChange={(e) => setLanguage(e.target.value as typeof language)}
          />
        </div>
      </section>
    </div>
  )
}
