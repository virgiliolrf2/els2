import { useState } from 'react'
import { Search, Check, Cpu, Eye, Code2, Mic, Link, Sparkles } from 'lucide-react'
import { motion } from 'framer-motion'

interface Model {
  id: string
  name: string
  params: string
  family: string
  vram: string
  category: string
}

const CURATED_MODELS: Model[] = [
  { id: 'meta-llama/Meta-Llama-3.1-8B-Instruct', name: 'Llama 3.1 8B', params: '8B', family: 'llama', vram: '~6GB', category: 'popular' },
  { id: 'mistralai/Mistral-7B-Instruct-v0.3', name: 'Mistral 7B', params: '7B', family: 'mistral', vram: '~5GB', category: 'popular' },
  { id: 'Qwen/Qwen2.5-7B-Instruct', name: 'Qwen 2.5 7B', params: '7B', family: 'qwen', vram: '~5GB', category: 'popular' },
  { id: 'google/gemma-2-9b-it', name: 'Gemma 2 9B', params: '9B', family: 'gemma', vram: '~7GB', category: 'popular' },
  { id: 'microsoft/Phi-3.5-mini-instruct', name: 'Phi 3.5 Mini', params: '3.8B', family: 'phi', vram: '~3GB', category: 'small' },
  { id: 'TinyLlama/TinyLlama-1.1B-Chat-v1.0', name: 'TinyLlama 1.1B', params: '1.1B', family: 'llama', vram: '~2GB', category: 'small' },
  { id: 'codellama/CodeLlama-7b-Instruct-hf', name: 'CodeLlama 7B', params: '7B', family: 'codellama', vram: '~5GB', category: 'code' },
  { id: 'bigcode/starcoder2-7b', name: 'StarCoder2 7B', params: '7B', family: 'starcoder', vram: '~5GB', category: 'code' },
  { id: 'llava-hf/llava-v1.6-mistral-7b-hf', name: 'LLaVA 1.6 7B', params: '7B', family: 'llava', vram: '~6GB', category: 'vision' },
  { id: 'openai/whisper-large-v3', name: 'Whisper Large', params: '1.5B', family: 'whisper', vram: '~4GB', category: 'audio' },
]

const CATEGORIES = [
  { key: 'all', label: 'All', icon: null },
  { key: 'popular', label: 'Popular', icon: null },
  { key: 'small', label: 'Small', icon: Cpu },
  { key: 'code', label: 'Code', icon: Code2 },
  { key: 'vision', label: 'Vision', icon: Eye },
  { key: 'audio', label: 'Audio', icon: Mic },
]

interface Props {
  value: string
  onChange: (modelId: string) => void
}

export default function ModelPicker({ value, onChange }: Props) {
  const [search, setSearch] = useState('')
  const [category, setCategory] = useState('all')
  const [customId, setCustomId] = useState('')
  const [mode, setMode] = useState<'browse' | 'custom'>('browse')

  const filtered = CURATED_MODELS.filter((m) => {
    const matchSearch =
      !search || m.name.toLowerCase().includes(search.toLowerCase()) || m.id.toLowerCase().includes(search.toLowerCase())
    const matchCat = category === 'all' || m.category === category
    return matchSearch && matchCat
  })

  const isCustom = value && !CURATED_MODELS.some((m) => m.id === value)

  const handleCustomSubmit = () => {
    const trimmed = customId.trim()
    if (trimmed) {
      onChange(trimmed)
    }
  }

  return (
    <div className="space-y-5">
      {/* Mode tabs */}
      <div className="flex bg-gray-800/60 rounded-xl p-1 gap-1 border border-gray-700/50">
        <button
          onClick={() => setMode('browse')}
          className={`flex-1 flex items-center justify-center gap-2 px-4 py-2.5 rounded-lg text-sm font-medium transition-all ${
            mode === 'browse'
              ? 'bg-gray-700 text-white shadow-sm'
              : 'text-gray-400 hover:text-gray-200'
          }`}
        >
          <Sparkles className="w-4 h-4" />
          Browse Models
        </button>
        <button
          onClick={() => setMode('custom')}
          className={`flex-1 flex items-center justify-center gap-2 px-4 py-2.5 rounded-lg text-sm font-medium transition-all ${
            mode === 'custom'
              ? 'bg-gray-700 text-white shadow-sm'
              : 'text-gray-400 hover:text-gray-200'
          }`}
        >
          <Link className="w-4 h-4" />
          Use Model ID
        </button>
      </div>

      {mode === 'custom' ? (
        <div className="space-y-4">
          <div className="p-4 bg-gray-800/40 rounded-xl border border-gray-700/50 space-y-3">
            <p className="text-sm text-gray-200 font-medium">
              Paste any model identifier
            </p>
            <p className="text-xs text-gray-400">
              Supports HuggingFace (e.g. <code className="bg-gray-700 px-1 rounded text-gray-300">meta-llama/Llama-3.1-8B</code>),
              local paths, or any model repository URL.
            </p>
            <div className="flex gap-2">
              <input
                type="text"
                value={customId}
                onChange={(e) => setCustomId(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') handleCustomSubmit()
                }}
                placeholder="org/model-name or /path/to/local/model"
                className="flex-1 px-3 py-2.5 bg-gray-900/60 rounded-lg border border-gray-600 text-sm font-mono text-white placeholder:text-gray-500 focus:outline-none focus:ring-2 focus:ring-brand-500 focus:border-transparent"
              />
              <button
                onClick={handleCustomSubmit}
                disabled={!customId.trim()}
                className="px-4 py-2.5 bg-brand-500 text-white text-sm font-medium rounded-lg hover:bg-brand-600 disabled:opacity-40 disabled:cursor-not-allowed transition-colors"
              >
                Use
              </button>
            </div>
          </div>

          {/* Show selected custom model */}
          {isCustom && (
            <div className="flex items-center gap-2 px-4 py-3 bg-brand-500/10 rounded-xl border border-brand-500/30">
              <Check className="w-4 h-4 text-brand-400 shrink-0" />
              <span className="text-sm text-brand-300 font-medium truncate">
                Selected: <span className="font-mono">{value}</span>
              </span>
            </div>
          )}
        </div>
      ) : (
        <>
          {/* Search */}
          <div className="relative">
            <Search className="absolute left-3 top-1/2 -translate-y-1/2 w-4 h-4 text-gray-400" />
            <input
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Search curated models..."
              className="w-full pl-10 pr-4 py-2.5 bg-gray-800/60 rounded-xl border border-gray-700/50 text-sm text-white placeholder:text-gray-500 focus:outline-none focus:ring-2 focus:ring-brand-500 focus:border-transparent"
            />
          </div>

          {/* Category pills */}
          <div className="flex gap-2 flex-wrap">
            {CATEGORIES.map((cat) => (
              <button
                key={cat.key}
                onClick={() => setCategory(cat.key)}
                className={`
                  px-3 py-1.5 rounded-lg text-sm font-medium transition-colors flex items-center gap-1.5
                  ${category === cat.key
                    ? 'bg-brand-500 text-white'
                    : 'bg-gray-800/60 text-gray-400 hover:bg-gray-700/60'
                  }
                `}
              >
                {cat.icon && <cat.icon className="w-3.5 h-3.5" />}
                {cat.label}
              </button>
            ))}
          </div>

          {/* Model grid */}
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            {filtered.map((model) => {
              const selected = value === model.id
              return (
                <motion.button
                  key={model.id}
                  whileHover={{ scale: 1.01 }}
                  whileTap={{ scale: 0.99 }}
                  onClick={() => onChange(model.id)}
                  className={`
                    relative flex items-start gap-4 p-4 rounded-xl border-2 text-left transition-colors
                    ${selected
                      ? 'border-brand-500 bg-brand-500/10'
                      : 'border-gray-700/50 bg-gray-800/40 hover:border-gray-600'
                    }
                  `}
                >
                  {selected && (
                    <div className="absolute top-3 right-3 w-5 h-5 bg-brand-500 rounded-full flex items-center justify-center">
                      <Check className="w-3 h-3 text-white" />
                    </div>
                  )}
                  <div className="flex-1 min-w-0">
                    <p className="text-sm font-semibold text-white">{model.name}</p>
                    <p className="text-xs text-gray-400 truncate mt-0.5">{model.id}</p>
                    <div className="flex gap-2 mt-2">
                      <span className="text-xs px-2 py-0.5 bg-gray-700/60 rounded-md text-gray-300 font-medium">
                        {model.params}
                      </span>
                      <span className="text-xs px-2 py-0.5 bg-gray-700/60 rounded-md text-gray-300 font-medium">
                        {model.vram}
                      </span>
                    </div>
                  </div>
                </motion.button>
              )
            })}
          </div>

          {/* Custom model indicator when browsing */}
          {isCustom && (
            <div className="flex items-center gap-2 px-4 py-3 bg-brand-500/10 rounded-xl border border-brand-500/30">
              <Check className="w-4 h-4 text-brand-400 shrink-0" />
              <span className="text-sm text-brand-300 font-medium truncate">
                Custom model selected: <span className="font-mono">{value}</span>
              </span>
            </div>
          )}
        </>
      )}
    </div>
  )
}
