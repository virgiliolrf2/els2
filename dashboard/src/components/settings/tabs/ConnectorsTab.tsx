import { useState } from 'react'
import { Plus, Trash2, Copy, Check, Eye, EyeOff } from 'lucide-react'
import Input from '@/components/ui/Input'
import Button from '@/components/ui/Button'
import { useWebhooks, useCreateWebhook, useDeleteWebhook } from '@/api/settings'
import { useTranslation } from '@/i18n/translations'

export default function ConnectorsTab() {
  const { data: webhooks } = useWebhooks()
  const createWebhook = useCreateWebhook()
  const deleteWebhook = useDeleteWebhook()
  const [newWebhookUrl, setNewWebhookUrl] = useState('')
  const [copiedId, setCopiedId] = useState<number | null>(null)
  const [revealedIds, setRevealedIds] = useState<Set<number>>(new Set())
  const t = useTranslation()

  const handleAddWebhook = () => {
    if (!newWebhookUrl.trim()) return
    createWebhook.mutate(
      { url: newWebhookUrl.trim(), events: 'job.completed,job.failed' },
      { onSuccess: () => setNewWebhookUrl('') },
    )
  }

  const handleCopySecret = (secret: string, id: number) => {
    navigator.clipboard.writeText(secret)
    setCopiedId(id)
    setTimeout(() => setCopiedId(null), 2000)
  }

  const toggleReveal = (id: number) => {
    setRevealedIds((prev) => {
      const next = new Set(prev)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  }

  return (
    <div className="space-y-8">
      <section>
        <h3 className="text-base font-semibold text-gray-900 mb-1">{t.connectors.title}</h3>
        <p className="text-sm text-gray-500 mb-5">
          {t.connectors.desc}
        </p>

        {/* Existing webhooks */}
        {webhooks && webhooks.length > 0 && (
          <div className="space-y-2 mb-5">
            {webhooks.map((wh) => {
              const revealed = revealedIds.has(wh.id)
              return (
                <div
                  key={wh.id}
                  className="flex items-center gap-3 p-3 bg-gray-50 rounded-xl border border-gray-100"
                >
                  <div className="flex-1 min-w-0">
                    <p className="text-sm font-medium text-gray-900 truncate">{wh.url}</p>
                    <div className="flex items-center gap-2 mt-1">
                      <code className="text-xs font-mono text-gray-400">
                        {revealed ? wh.secret : wh.secret.slice(0, 6) + '••••••••••••'}
                      </code>
                      <button
                        onClick={() => toggleReveal(wh.id)}
                        className="p-0.5 text-gray-400 hover:text-gray-600"
                      >
                        {revealed ? <EyeOff className="w-3 h-3" /> : <Eye className="w-3 h-3" />}
                      </button>
                      <button
                        onClick={() => handleCopySecret(wh.secret, wh.id)}
                        className="p-0.5 text-gray-400 hover:text-gray-600"
                      >
                        {copiedId === wh.id ? (
                          <Check className="w-3 h-3 text-emerald-500" />
                        ) : (
                          <Copy className="w-3 h-3" />
                        )}
                      </button>
                    </div>
                    <p className="text-xs text-gray-400 mt-1">{wh.events}</p>
                  </div>
                  <button
                    onClick={() => deleteWebhook.mutate(wh.id)}
                    className="p-2 rounded-lg text-gray-400 hover:text-red-500 hover:bg-red-50 transition-colors"
                  >
                    <Trash2 className="w-4 h-4" />
                  </button>
                </div>
              )
            })}
          </div>
        )}

        {/* Add webhook */}
        <div className="flex gap-2">
          <div className="flex-1">
            <Input
              placeholder="https://your-server.com/webhook"
              value={newWebhookUrl}
              onChange={(e) => setNewWebhookUrl(e.target.value)}
              hint={t.connectors.addHint}
            />
          </div>
          <Button
            size="sm"
            icon={<Plus className="w-4 h-4" />}
            loading={createWebhook.isPending}
            disabled={!newWebhookUrl.trim()}
            onClick={handleAddWebhook}
            className="self-start mt-0.5"
          >
            {t.connectors.add}
          </Button>
        </div>
      </section>
    </div>
  )
}
