import { Sun, Moon, Monitor } from 'lucide-react'
import Input from '@/components/ui/Input'
import Select from '@/components/ui/Select'
import Toggle from '@/components/ui/Toggle'
import { useSettingsStore } from '@/store/settings'
import { useAuthStore } from '@/store/auth'

const JOB_ROLES = [
  { value: '', label: 'Selecione sua funcao' },
  { value: 'developer', label: 'Desenvolvedor' },
  { value: 'ml-engineer', label: 'ML Engineer' },
  { value: 'researcher', label: 'Pesquisador' },
  { value: 'student', label: 'Estudante' },
  { value: 'manager', label: 'Gestor' },
  { value: 'other', label: 'Outro' },
]

const FONT_OPTIONS = [
  { value: 'default', label: 'Padrao' },
  { value: 'sans', label: 'Sans' },
  { value: 'system', label: 'Sistema' },
  { value: 'dyslexia', label: 'Amigavel para dislexia' },
]

const LANGUAGE_OPTIONS = [
  { value: 'pt', label: 'Portugues' },
  { value: 'en', label: 'English' },
]

const THEME_CARDS: { value: 'light' | 'dark' | 'auto'; label: string; icon: typeof Sun }[] = [
  { value: 'light', label: 'Claro', icon: Sun },
  { value: 'dark', label: 'Escuro', icon: Moon },
  { value: 'auto', label: 'Auto', icon: Monitor },
]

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

  const emailPrefix = user?.email?.split('@')[0] ?? ''

  return (
    <div className="space-y-10">
      {/* Perfil */}
      <section>
        <h3 className="text-base font-semibold text-gray-900 mb-1">Perfil</h3>
        <p className="text-sm text-gray-500 mb-5">Informacoes sobre voce para personalizar a experiencia.</p>
        <div className="space-y-4">
          <Input
            label="Nome completo"
            value={displayName || emailPrefix}
            onChange={(e) => setDisplayName(e.target.value)}
          />
          <Input
            label="Como o Elysium deveria te chamar?"
            value={displayName || emailPrefix}
            onChange={(e) => setDisplayName(e.target.value)}
            hint="Esse nome sera usado nas saudacoes e interacoes"
          />
          <Select
            label="O que melhor descreve seu trabalho?"
            options={JOB_ROLES}
            value={jobRole}
            onChange={(e) => setJobRole(e.target.value)}
          />
          <div className="space-y-1.5">
            <label className="block text-sm font-medium text-gray-700">
              Quais preferencias o Elysium deve considerar?
            </label>
            <textarea
              className="w-full rounded-xl border border-gray-200 bg-white px-4 py-2.5 text-sm focus:outline-none focus:ring-2 focus:ring-brand-500 focus:border-transparent resize-none"
              rows={3}
              placeholder="ex. Eu programo principalmente em Python (nao sou iniciante em programacao)"
              value={preferences}
              onChange={(e) => setPreferences(e.target.value)}
            />
            <p className="text-xs text-gray-500">Suas preferencias serao aplicadas a todas as interacoes.</p>
          </div>
        </div>
      </section>

      {/* Notificacoes */}
      <section>
        <h3 className="text-base font-semibold text-gray-900 mb-1">Notificacoes</h3>
        <p className="text-sm text-gray-500 mb-5">Gerencie como voce recebe atualizacoes.</p>
        <div className="space-y-4">
          <div>
            <Toggle label="Notificacoes por email" enabled={emailNotifs} onChange={setEmailNotifs} />
            <p className="text-xs text-gray-400 mt-1 ml-14">Receba atualizacoes sobre sua conta e novidades.</p>
          </div>
          <div>
            <Toggle label="Alertas de job concluido" enabled={jobCompleteAlerts} onChange={setJobCompleteAlerts} />
            <p className="text-xs text-gray-400 mt-1 ml-14">Seja notificado quando um treinamento terminar.</p>
          </div>
          <div>
            <Toggle label="Alertas de job com falha" enabled={jobFailedAlerts} onChange={setJobFailedAlerts} />
            <p className="text-xs text-gray-400 mt-1 ml-14">Seja notificado quando um treinamento falhar.</p>
          </div>
        </div>
      </section>

      {/* Aparencia */}
      <section>
        <h3 className="text-base font-semibold text-gray-900 mb-1">Aparencia</h3>
        <p className="text-sm text-gray-500 mb-5">Personalize a interface visual.</p>

        <div className="space-y-5">
          {/* Theme cards */}
          <div>
            <label className="block text-sm font-medium text-gray-700 mb-3">Modo de cor</label>
            <div className="grid grid-cols-3 gap-3">
              {THEME_CARDS.map((t) => (
                <button
                  key={t.value}
                  onClick={() => setTheme(t.value)}
                  className={`flex flex-col items-center gap-2 p-4 rounded-xl border-2 transition-all ${
                    theme === t.value
                      ? 'border-brand-500 bg-brand-50/50'
                      : 'border-gray-200 hover:border-gray-300 bg-white'
                  }`}
                >
                  <div className={`w-10 h-10 rounded-lg flex items-center justify-center ${
                    theme === t.value ? 'bg-brand-100' : 'bg-gray-100'
                  }`}>
                    <t.icon className={`w-5 h-5 ${theme === t.value ? 'text-brand-600' : 'text-gray-500'}`} />
                  </div>
                  <span className={`text-sm font-medium ${theme === t.value ? 'text-brand-700' : 'text-gray-700'}`}>
                    {t.label}
                  </span>
                </button>
              ))}
            </div>
          </div>

          {/* Font selector */}
          <Select
            label="Fonte do chat"
            options={FONT_OPTIONS}
            value={chatFont}
            onChange={(e) => setChatFont(e.target.value as typeof chatFont)}
          />

          {/* Language */}
          <Select
            label="Idioma"
            options={LANGUAGE_OPTIONS}
            value={language}
            onChange={(e) => setLanguage(e.target.value as typeof language)}
          />
        </div>
      </section>
    </div>
  )
}
