import { useState } from 'react'
import {
  Folder, FileText, ChevronRight, Download,
  CheckCircle2, AlertCircle, Loader2, Settings,
} from 'lucide-react'
import Button from '@/components/ui/Button'
import Select from '@/components/ui/Select'
import {
  useCloudAccounts,
  useBrowseCloudAccount,
  useImportFromCloud,
  type BrowseItem,
} from '@/api/cloud-accounts'
import { useUIStore } from '@/store/ui'

export default function CloudBrowseTab() {
  const { data: accounts, isLoading: loadingAccounts } = useCloudAccounts()
  const openSettings = useUIStore((s) => s.openSettings)

  const [selectedAccountId, setSelectedAccountId] = useState<number | null>(null)
  const [prefix, setPrefix] = useState('')
  const [browseType, setBrowseType] = useState('datasets')
  const [selectedFile, setSelectedFile] = useState<string | null>(null)

  const selectedAccount = accounts?.find((a) => a.id === selectedAccountId) ?? null

  const { data: browseResult, isLoading: loadingBrowse } = useBrowseCloudAccount(
    selectedAccountId,
    prefix,
    browseType,
  )

  const importFromCloud = useImportFromCloud()

  // Build breadcrumbs from prefix
  const breadcrumbs = prefix ? prefix.split('/').filter(Boolean) : []

  function navigateToFolder(folderName: string) {
    const newPrefix = prefix ? `${prefix}${folderName}/` : `${folderName}/`
    setPrefix(newPrefix)
    setSelectedFile(null)
  }

  function navigateToBreadcrumb(index: number) {
    if (index < 0) {
      setPrefix('')
    } else {
      setPrefix(breadcrumbs.slice(0, index + 1).join('/') + '/')
    }
    setSelectedFile(null)
  }

  function handleImport() {
    if (!selectedAccountId || !selectedFile) return
    const fileKey = prefix ? `${prefix}${selectedFile}` : selectedFile
    importFromCloud.mutate({ accountId: selectedAccountId, file_key: fileKey })
  }

  function handleItemClick(item: BrowseItem) {
    if (item.type === 'folder') {
      navigateToFolder(item.name)
    } else {
      setSelectedFile(selectedFile === item.name ? null : item.name)
    }
  }

  // No accounts connected
  if (!loadingAccounts && (!accounts || accounts.length === 0)) {
    return (
      <div className="flex flex-col items-center justify-center py-10 text-center">
        <div className="w-12 h-12 rounded-2xl bg-white/[0.06] flex items-center justify-center mb-3">
          <Settings className="w-5 h-5 text-gray-400" />
        </div>
        <p className="text-sm font-medium text-gray-300 mb-1">
          No cloud accounts connected
        </p>
        <p className="text-xs text-gray-500 mb-4">
          Connect an AWS S3, GCS, or HuggingFace account in Settings
        </p>
        <Button
          size="sm"
          variant="secondary"
          onClick={() => openSettings('cloud-accounts')}
        >
          Open Cloud Accounts Settings
        </Button>
      </div>
    )
  }

  const providerPrefix: Record<string, string> = {
    huggingface: 'HF',
    s3: 'S3',
    gcs: 'GCS',
  }
  const accountOptions = (accounts || [])
    .filter((a) => a.status === 'active')
    .map((a) => ({
      value: String(a.id),
      label: `[${providerPrefix[a.provider] || a.provider}] ${a.label}`,
    }))

  return (
    <div className="space-y-4">
      {/* Account selector */}
      <div className="flex gap-3">
        <div className="flex-1">
          <Select
            label="Cloud Account"
            options={[{ value: '', label: 'Select an account...' }, ...accountOptions]}
            value={selectedAccountId ? String(selectedAccountId) : ''}
            onChange={(e) => {
              const id = e.target.value ? Number(e.target.value) : null
              setSelectedAccountId(id)
              setPrefix('')
              setSelectedFile(null)
            }}
          />
        </div>
        {selectedAccount?.provider === 'huggingface' && (
          <div className="w-32">
            <Select
              label="Type"
              options={[
                { value: 'datasets', label: 'Datasets' },
                { value: 'models', label: 'Models' },
              ]}
              value={browseType}
              onChange={(e) => {
                setBrowseType(e.target.value)
                setPrefix('')
                setSelectedFile(null)
              }}
            />
          </div>
        )}
      </div>

      {/* Breadcrumbs */}
      {selectedAccountId && (
        <div className="flex items-center gap-1 text-xs text-gray-500 flex-wrap">
          <button
            onClick={() => navigateToBreadcrumb(-1)}
            className="hover:text-brand-600 font-medium"
          >
            {selectedAccount?.provider === 's3' ? (selectedAccount.meta?.bucket || 'Root') :
             selectedAccount?.provider === 'gcs' ? (selectedAccount.meta?.bucket || 'Root') :
             'Root'}
          </button>
          {breadcrumbs.map((crumb, i) => (
            <span key={i} className="flex items-center gap-1">
              <ChevronRight className="w-3 h-3" />
              <button
                onClick={() => navigateToBreadcrumb(i)}
                className="hover:text-brand-600 font-medium"
              >
                {crumb}
              </button>
            </span>
          ))}
        </div>
      )}

      {/* File/folder list */}
      {selectedAccountId && (
        <div className="border border-white/10 rounded-xl overflow-hidden max-h-[280px] overflow-y-auto">
          {loadingBrowse ? (
            <div className="flex items-center justify-center py-8">
              <Loader2 className="w-5 h-5 animate-spin text-gray-400" />
            </div>
          ) : browseResult?.items && browseResult.items.length > 0 ? (
            <div className="divide-y divide-white/[0.06]">
              {browseResult.items.map((item) => {
                const isSelected = item.type === 'file' && selectedFile === item.name
                return (
                  <button
                    key={item.name}
                    onClick={() => handleItemClick(item)}
                    className={`w-full flex items-center gap-3 px-4 py-2.5 text-left transition-colors ${
                      isSelected
                        ? 'bg-brand-500/10 border-brand-200'
                        : 'hover:bg-white/[0.06]'
                    }`}
                  >
                    {item.type === 'folder' ? (
                      <Folder className="w-4 h-4 text-brand-500 shrink-0" />
                    ) : (
                      <FileText className="w-4 h-4 text-gray-400 shrink-0" />
                    )}
                    <span className="text-sm text-white flex-1 truncate">
                      {item.name}
                    </span>
                    {item.type === 'file' && item.size != null && (
                      <span className="text-xs text-gray-400 shrink-0">
                        {item.size > 1048576
                          ? `${(item.size / 1048576).toFixed(1)} MB`
                          : item.size > 1024
                          ? `${(item.size / 1024).toFixed(1)} KB`
                          : `${item.size} B`}
                      </span>
                    )}
                    {item.type === 'folder' && (
                      <ChevronRight className="w-4 h-4 text-gray-300 shrink-0" />
                    )}
                    {isSelected && (
                      <CheckCircle2 className="w-4 h-4 text-brand-500 shrink-0" />
                    )}
                  </button>
                )
              })}
            </div>
          ) : (
            <div className="flex items-center justify-center py-8 text-sm text-gray-400">
              No files found
            </div>
          )}
        </div>
      )}

      {/* Import button */}
      {selectedFile && (
        <div className="flex justify-end pt-2">
          <Button
            icon={<Download className="w-4 h-4" />}
            loading={importFromCloud.isPending}
            onClick={handleImport}
          >
            Import Selected
          </Button>
        </div>
      )}

      {/* Success */}
      {importFromCloud.isSuccess && importFromCloud.data && (
        <div className="p-3 rounded-xl bg-emerald-500/10 border border-emerald-200/50">
          <div className="flex items-center gap-2 text-sm text-emerald-700">
            <CheckCircle2 className="w-4 h-4" />
            <span>
              Imported <strong>{importFromCloud.data.filename}</strong>
              {importFromCloud.data.size > 0 && ` (${(importFromCloud.data.size / 1024).toFixed(1)} KB)`}
            </span>
          </div>
        </div>
      )}

      {/* Error */}
      {importFromCloud.isError && (
        <div className="p-3 rounded-xl bg-red-500/10 border border-red-200/50">
          <div className="flex items-center gap-2 text-sm text-red-700">
            <AlertCircle className="w-4 h-4" />
            <span>{importFromCloud.error instanceof Error ? importFromCloud.error.message : 'Import failed'}</span>
          </div>
        </div>
      )}
    </div>
  )
}
