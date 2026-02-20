import { Key, ExternalLink } from 'lucide-react'
import { useNavigate } from 'react-router-dom'
import Button from '@/components/ui/Button'
import Spinner from '@/components/ui/Spinner'
import { useApiKeys } from '@/api/keys'
import { useUIStore } from '@/store/ui'

export default function ApiKeysTab() {
  const { data: keys, isLoading } = useApiKeys()
  const navigate = useNavigate()
  const closeSettings = useUIStore((s) => s.closeSettings)

  const goToKeys = () => {
    closeSettings()
    navigate('/api-keys')
  }

  if (isLoading) {
    return (
      <div className="flex items-center justify-center py-16">
        <Spinner size="md" />
      </div>
    )
  }

  const keyCount = keys?.length ?? 0

  return (
    <div className="space-y-8">
      <section>
        <h3 className="text-base font-semibold text-gray-900 mb-1">API Keys</h3>
        <p className="text-sm text-gray-500 mb-5">
          Gerencie suas chaves de acesso a API Elysium.
        </p>

        <div className="flex items-center gap-4 p-4 bg-gray-50 rounded-xl border border-gray-100">
          <div className="w-10 h-10 rounded-xl bg-brand-100 flex items-center justify-center">
            <Key className="w-5 h-5 text-brand-600" />
          </div>
          <div className="flex-1">
            <p className="text-sm font-medium text-gray-900">
              {keyCount === 0
                ? 'Nenhuma chave criada'
                : `${keyCount} chave${keyCount > 1 ? 's' : ''} ativa${keyCount > 1 ? 's' : ''}`}
            </p>
            <p className="text-xs text-gray-500">
              Crie e gerencie chaves para acessar a API programaticamente.
            </p>
          </div>
        </div>

        <Button
          variant="secondary"
          size="sm"
          icon={<ExternalLink className="w-3.5 h-3.5" />}
          onClick={goToKeys}
          className="mt-4"
        >
          Gerenciar API Keys
        </Button>
      </section>
    </div>
  )
}
