import { useState } from 'react'
import {
  Key, Plus, Trash2, Copy, Check, Clock, Eye, EyeOff,
} from 'lucide-react'
import Card from '@/components/ui/Card'
import Button from '@/components/ui/Button'
import Input from '@/components/ui/Input'
import Spinner from '@/components/ui/Spinner'
import EmptyState from '@/components/ui/EmptyState'
import ConfirmDialog from '@/components/ui/ConfirmDialog'
import { useApiKeys, useCreateApiKey, useDeleteApiKey, type ApiKey } from '@/api/keys'

export default function KeysTab() {
  const { data: keys, isLoading } = useApiKeys()
  const createKey = useCreateApiKey()
  const deleteKey = useDeleteApiKey()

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

  function handleCopy(text: string, keyId?: string) {
    navigator.clipboard.writeText(text)
    if (keyId) {
      setCopiedKeyId(keyId)
      setTimeout(() => setCopiedKeyId(null), 2000)
    } else {
      setCopied(true)
      setTimeout(() => setCopied(false), 2000)
    }
  }

  function toggleReveal(id: string) {
    setRevealedKeys((prev) => {
      const next = new Set(prev)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  }

  if (isLoading) return <div className="flex justify-center py-20"><Spinner /></div>

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex items-center justify-between">
        <div>
          <h3 className="text-body-lg font-medium text-text-primary">API Keys</h3>
          <p className="text-body-sm text-text-tertiary mt-1">
            Use keys to authenticate requests to the inference API
          </p>
        </div>
        <Button size="sm" onClick={() => setShowCreate(true)}>
          <Plus size={14} className="mr-1.5" /> Create Key
        </Button>
      </div>

      {/* Create form */}
      {showCreate && (
        <Card variant="ghost">
          <div className="flex gap-3">
            <Input
              value={newKeyName}
              onChange={(e) => setNewKeyName(e.target.value)}
              placeholder="Key name (e.g. production, staging)"
              onKeyDown={(e) => e.key === 'Enter' && handleCreate()}
              className="flex-1"
            />
            <Button size="sm" onClick={handleCreate} disabled={createKey.isPending || !newKeyName.trim()}>
              {createKey.isPending ? <Spinner className="w-4 h-4" /> : 'Create'}
            </Button>
            <Button size="sm" variant="ghost" onClick={() => setShowCreate(false)}>Cancel</Button>
          </div>
        </Card>
      )}

      {/* Newly created key */}
      {newlyCreatedKey && (
        <Card className="border border-brand-500/20 bg-brand-500/5">
          <div className="flex items-start gap-3">
            <Key size={20} className="text-brand-400 mt-0.5 flex-shrink-0" />
            <div className="flex-1 min-w-0">
              <p className="text-body-sm font-medium text-text-primary mb-1">Key created — copy it now</p>
              <p className="text-caption text-text-tertiary mb-2">
                This is the only time you will see the full key.
              </p>
              <div className="flex items-center gap-2">
                <code className="flex-1 px-3 py-2 rounded-lg bg-surface-2 text-body-sm text-text-primary font-mono truncate">
                  {newlyCreatedKey}
                </code>
                <Button size="sm" variant="secondary" onClick={() => handleCopy(newlyCreatedKey)}>
                  {copied ? <Check size={14} /> : <Copy size={14} />}
                </Button>
              </div>
            </div>
            <button onClick={() => setNewlyCreatedKey(null)} className="text-text-tertiary hover:text-text-secondary">
              &times;
            </button>
          </div>
        </Card>
      )}

      {/* Keys list */}
      {(!keys || keys.length === 0) ? (
        <EmptyState icon={<Key size={24} />} title="No API keys" description="Create an API key to start using the inference API." />
      ) : (
        <div className="space-y-3">
          {keys.map((key) => {
            const revealed = revealedKeys.has(key.id)
            const displayValue = key.key_value
              ? (revealed ? key.key_value : `${key.key_prefix}${'*'.repeat(32)}`)
              : `${key.key_prefix}...`

            return (
              <Card key={key.id} padding="sm">
                <div className="flex items-center gap-4">
                  <div className="p-2 rounded-lg bg-surface-3 text-text-tertiary flex-shrink-0">
                    <Key size={16} />
                  </div>
                  <div className="flex-1 min-w-0">
                    <p className="text-body-sm font-medium text-text-primary">{key.name}</p>
                    <code className="text-micro text-text-tertiary font-mono truncate block">{displayValue}</code>
                  </div>
                  <div className="flex items-center gap-1 text-text-tertiary">
                    <Clock size={12} />
                    <span className="text-micro">
                      {new Date(key.created_at * 1000).toLocaleDateString()}
                    </span>
                  </div>
                  <div className="flex items-center gap-1">
                    {key.key_value && (
                      <button onClick={() => toggleReveal(key.id)} className="p-1.5 rounded-lg hover:bg-surface-3 text-text-tertiary hover:text-text-secondary">
                        {revealed ? <EyeOff size={14} /> : <Eye size={14} />}
                      </button>
                    )}
                    <button
                      onClick={() => handleCopy(key.key_value || `${key.key_prefix}...`, key.id)}
                      className="p-1.5 rounded-lg hover:bg-surface-3 text-text-tertiary hover:text-text-secondary"
                    >
                      {copiedKeyId === key.id ? <Check size={14} className="text-brand-400" /> : <Copy size={14} />}
                    </button>
                    <button
                      onClick={() => setConfirmDelete(key)}
                      className="p-1.5 rounded-lg hover:bg-surface-3 text-text-tertiary hover:text-status-error"
                    >
                      <Trash2 size={14} />
                    </button>
                  </div>
                </div>
              </Card>
            )
          })}
        </div>
      )}

      <ConfirmDialog
        open={!!confirmDelete}
        title="Delete API Key"
        description={`Are you sure you want to delete "${confirmDelete?.name}"? Any applications using this key will lose access.`}
        confirmLabel="Delete"
        confirmVariant="danger"
        onConfirm={() => {
          if (confirmDelete) deleteKey.mutate(confirmDelete.id)
          setConfirmDelete(null)
        }}
        onClose={() => setConfirmDelete(null)}
      />
    </div>
  )
}
