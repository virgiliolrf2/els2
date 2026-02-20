import { Shield, AlertTriangle } from 'lucide-react'
import Button from '@/components/ui/Button'

export default function PrivacyTab() {
  return (
    <div className="space-y-8">
      <section>
        <h3 className="text-base font-semibold text-gray-900 mb-1">Privacidade</h3>
        <p className="text-sm text-gray-500 mb-5">Como seus dados sao tratados na plataforma.</p>

        <div className="space-y-5">
          <div className="flex items-start gap-3 p-4 bg-gray-50 rounded-xl border border-gray-100">
            <Shield className="w-5 h-5 text-brand-500 mt-0.5 shrink-0" />
            <div>
              <p className="text-sm font-medium text-gray-900">Retencao de dados</p>
              <p className="text-sm text-gray-500 mt-1">
                Seus dados de treinamento sao processados em ambientes isolados e nao sao compartilhados com terceiros.
                Modelos treinados e datasets ficam armazenados apenas na sua conta.
              </p>
            </div>
          </div>

          <div className="flex items-start gap-3 p-4 bg-gray-50 rounded-xl border border-gray-100">
            <Shield className="w-5 h-5 text-brand-500 mt-0.5 shrink-0" />
            <div>
              <p className="text-sm font-medium text-gray-900">Criptografia</p>
              <p className="text-sm text-gray-500 mt-1">
                Todas as comunicacoes sao criptografadas em transito (TLS) e em repouso (AES-256).
                Chaves de API e webhooks secrets sao armazenados com hash seguro.
              </p>
            </div>
          </div>
        </div>
      </section>

      {/* Delete Account */}
      <section>
        <h3 className="text-base font-semibold text-gray-900 mb-1">Zona de perigo</h3>
        <p className="text-sm text-gray-500 mb-5">Acoes irreversiveis na sua conta.</p>

        <div className="flex items-start gap-3 p-4 bg-red-50 rounded-xl border border-red-100">
          <AlertTriangle className="w-5 h-5 text-red-500 mt-0.5 shrink-0" />
          <div className="flex-1">
            <p className="text-sm font-medium text-red-900">Excluir conta</p>
            <p className="text-sm text-red-600 mt-1">
              Ao excluir sua conta, todos os dados, modelos e historico serao permanentemente removidos.
            </p>
            <Button variant="danger" size="sm" className="mt-3" disabled>
              Excluir conta (em breve)
            </Button>
          </div>
        </div>
      </section>
    </div>
  )
}
