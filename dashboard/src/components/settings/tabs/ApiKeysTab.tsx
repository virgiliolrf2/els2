import { useState } from 'react'
import {
  Key, Plus, Trash2, Copy, Check, AlertCircle, Clock, Eye, EyeOff,
} from 'lucide-react'
import Button from '@/components/ui/Button'
import Input from '@/components/ui/Input'
import Spinner from '@/components/ui/Spinner'
import ConfirmDialog from '@/components/ui/ConfirmDialog'
import { useApiKeys, useCreateApiKey, useDeleteApiKey, type ApiKey } from '@/api/keys'
import { useTranslation } from '@/i18n/translations'
import { useSettingsStore } from '@/store/settings'

export default function ApiKeysTab() {
  const { data: keys, isLoading } = useApiKeys()
  const createKey = useCreateApiKey()
  const deleteKey = useDeleteApiKey()
  const t = useTranslation()
  const language = useSettingsStore((s) => s.language)
  const locale = language === 'pt' ? 'pt-BR' : 'en-US'

  const [newKeyName, setNewKeyName] = useState('')
  const [showCreate, setShowCreate] = useState(false)
  const [newlyCreatedKey, setNewlyCreatedKey] = useState<string | null>(null)
  const [copied, setCopied] = useState(false)
  const [copiedKeyId, setCopiedKeyId] = useState<string | null>(null)
  const [revealedKeys, setRevealedKeys] = useState<Set<string>>(new Set())
  const [confirmDelete, setConfirmDelete] = useState<ApiKey | null>(null)

  function handleCreate() {
    if (!newKeyName.trim()) return
    createKey.mutate({ name: newKeyName.trim() }, {
      onSuccess: (data) => {
        setNewlyCreatedKey(data.api_key)
        setNewKeyName('')
        setShowCreate(false)
      },
    })
  }

  function handleCopy() {
    if (!newlyCreatedKey) return
    navigator.clipboard.writeText(newlyCreatedKey)
    setCopied(true)
    setTimeout(() => setCopied(false), 2000)
  }

  function handleCopyExisting(key: ApiKey) {
    const value = key.key_value || `${key.key_prefix}...`
    navigator.clipboard.writeText(value)
    setCopiedKeyId(key.id)
    setTimeout(() => setCopiedKeyId(null), 2000)
  }

  function toggleReveal(id: string) {
    setRevealedKeys((prev) => {
      const next = new Set(prev)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  }

  function handleDelete() {
    if (!confirmDelete) return
    deleteKey.mutate(confirmDelete.id, {
      onSuccess: () => setConfirmDelete(null),
    })
  }

  if (isLoading) {
    return (
      <div className="flex items-center justify-center py-16">
        <Spinner size="md" />
      </div>
    )
  }

  const keyList = keys ?? []

  return (
    <div className="space-y-6">
      <section>
        <h3 className="text-base font-semibold text-white mb-1">{t.apiKeys.title}</h3>
        <p className="text-sm text-gray-500 mb-5">{t.apiKeys.desc}</p>

        {/* Newly created key banner */}
        {newlyCreatedKey && (
          <div className="mb-5 p-4 rounded-xl bg-amber-900/20 border border-amber-500/30">
            <div className="flex items-start gap-3">
              <AlertCircle className="w-4 h-4 text-amber-600 mt-0.5 shrink-0" />
              <div className="flex-1 min-w-0">
                <p className="text-sm font-medium text-amber-300 mb-2">
                  {t.apiKeys.copyWarning}
                </p>
                <div className="flex items-center gap-2">
                  <code className="flex-1 text-xs px-3 py-2 rounded-lg font-mono truncate select-all border border-amber-500/30 bg-amber-900/30 text-amber-200">
                    {newlyCreatedKey}
                  </code>
                  <Button
                    size="sm"
                    variant="secondary"
                    icon={copied ? <Check className="w-3.5 h-3.5 text-emerald-500" /> : <Copy className="w-3.5 h-3.5" />}
                    onClick={handleCopy}
                  >
                    {copied ? t.apiKeys.copied : t.apiKeys.copyKey}
                  </Button>
                </div>
              </div>
            </div>
          </div>
        )}

        {/* Create key form */}
        {showCreate ? (
          <div className="mb-5 p-4 bg-gray-800/30 border border-gray-700/50 rounded-xl">
            <p className="text-sm font-medium text-white mb-3">{t.apiKeys.createKey}</p>
            <div className="flex items-end gap-3">
              <div className="flex-1">
                <Input
                  label={t.apiKeys.keyName}
                  placeholder={t.apiKeys.keyNamePlaceholder}
                  value={newKeyName}
                  onChange={(e) => setNewKeyName(e.target.value)}
                  onKeyDown={(e) => e.key === 'Enter' && handleCreate()}
                />
              </div>
              <div className="flex gap-2 pb-px">
                <Button
                  size="sm"
                  variant="secondary"
                  onClick={() => { setShowCreate(false); setNewKeyName('') }}
                >
                  Cancel
                </Button>
                <Button
                  size="sm"
                  loading={createKey.isPending}
                  disabled={!newKeyName.trim()}
                  onClick={handleCreate}
                >
                  {t.apiKeys.create}
                </Button>
              </div>
            </div>
          </div>
        ) : (
          <Button
            size="sm"
            variant="secondary"
            icon={<Plus className="w-3.5 h-3.5" />}
            onClick={() => { setShowCreate(true); setNewlyCreatedKey(null) }}
            className="mb-5"
          >
            {t.apiKeys.createKey}
          </Button>
        )}

        {/* Key list */}
        {keyList.length === 0 ? (
          <div className="flex flex-col items-center justify-center py-10 text-center">
            <div className="w-12 h-12 rounded-2xl bg-gray-700/50 flex items-center justify-center mb-3">
              <Key className="w-5 h-5 text-gray-400" />
            </div>
            <p className="text-sm font-medium text-gray-300 mb-1">{t.apiKeys.noKeys}</p>
            <p className="text-xs text-gray-500">{t.apiKeys.manageHint}</p>
          </div>
        ) : (
          <div className="border border-gray-700/50 rounded-xl overflow-hidden divide-y divide-gray-700/50">
            {keyList.map((k) => {
              const isRevealed = revealedKeys.has(k.id)
              const isCopied = copiedKeyId === k.id
              const displayKey = isRevealed && k.key_value
                ? k.key_value
                : `${k.key_prefix}${'•'.repeat(20)}`

              return (
                <div key={k.id} className="flex items-center gap-4 px-4 py-3 hover:bg-gray-700/30 transition-colors">
                  <div className="w-8 h-8 rounded-lg bg-brand-500/10 flex items-center justify-center shrink-0">
                    <Key className="w-4 h-4 text-brand-500" />
                  </div>
                  <div className="flex-1 min-w-0">
                    <p className="text-sm font-medium text-white truncate">{k.name}</p>
                    <div className="flex items-center gap-3 text-xs text-gray-500">
                      <code className="font-mono text-gray-400 select-all">{displayKey}</code>
                      <span className="flex items-center gap-1">
                        <Clock className="w-3 h-3" />
                        {t.apiKeys.createdAt} {new Date(k.created_at * 1000).toLocaleDateString(locale)}
                      </span>
                    </div>
                  </div>
                  <div className="flex items-center gap-1 shrink-0">
                    {k.key_value && (
                      <button
                        onClick={() => toggleReveal(k.id)}
                        className="p-1.5 rounded-lg text-gray-400 hover:text-white hover:bg-gray-700/50 transition-colors"
                        title={isRevealed ? 'Hide key' : 'Reveal key'}
                      >
                        {isRevealed ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
                      </button>
                    )}
                    <button
                      onClick={() => handleCopyExisting(k)}
                      className="p-1.5 rounded-lg text-gray-400 hover:text-white hover:bg-gray-700/50 transition-colors"
                      title="Copy key"
                    >
                      {isCopied ? <Check className="w-4 h-4 text-emerald-500" /> : <Copy className="w-4 h-4" />}
                    </button>
                    <button
                      onClick={() => setConfirmDelete(k)}
                      className="p-1.5 rounded-lg text-gray-400 hover:text-red-500 hover:bg-red-500/10 transition-colors"
                      title={t.apiKeys.deleteKey}
                    >
                      <Trash2 className="w-4 h-4" />
                    </button>
                  </div>
                </div>
              )
            })}
          </div>
        )}
      </section>

      {/* Delete confirmation */}
      <ConfirmDialog
        open={!!confirmDelete}
        title={t.apiKeys.deleteConfirm}
        description={confirmDelete ? t.apiKeys.deleteConfirmDesc(confirmDelete.name) : ''}
        confirmVariant="danger"
        loading={deleteKey.isPending}
        onConfirm={handleDelete}
        onClose={() => setConfirmDelete(null)}
      />
    </div>
  )
}
