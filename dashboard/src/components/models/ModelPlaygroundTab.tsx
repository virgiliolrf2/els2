import { useState, useRef } from 'react'
import { motion, AnimatePresence } from 'framer-motion'
import { Sparkles, Send, Clock, Trash2, MessageSquare, Settings2 } from 'lucide-react'
import Card from '@/components/ui/Card'
import Button from '@/components/ui/Button'
import Slider from '@/components/ui/Slider'
import Spinner from '@/components/ui/Spinner'
import type { RegistryModel } from '@/api/registry'
import { api } from '@/api/client'

interface ModelPlaygroundTabProps {
  model: RegistryModel
}

interface HistoryEntry {
  id: number
  prompt: string
  response: string
  latencyMs: number
  timestamp: number
  temperature: number
  topP: number
  maxTokens: number
}

export default function ModelPlaygroundTab({ model }: ModelPlaygroundTabProps) {
  const [prompt, setPrompt] = useState('')
  const [response, setResponse] = useState<string | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)

  // Parameters
  const [temperature, setTemperature] = useState(0.7)
  const [topP, setTopP] = useState(0.9)
  const [maxTokens, setMaxTokens] = useState(512)

  // History
  const [history, setHistory] = useState<HistoryEntry[]>([])
  const nextId = useRef(1)

  async function handleRun() {
    if (!prompt.trim() || loading) return

    setLoading(true)
    setError(null)
    setResponse(null)

    const startTime = performance.now()

    try {
      const result = await api.post<{ response?: string; text?: string; output?: string }>(
        '/v1/inference',
        {
          model: model.name,
          prompt: prompt.trim(),
          temperature,
          top_p: topP,
          max_tokens: maxTokens,
        },
      )

      const endTime = performance.now()
      const latencyMs = Math.round(endTime - startTime)
      const responseText = result.response ?? result.text ?? result.output ?? JSON.stringify(result)

      setResponse(responseText)

      const entry: HistoryEntry = {
        id: nextId.current++,
        prompt: prompt.trim(),
        response: responseText,
        latencyMs,
        timestamp: Date.now(),
        temperature,
        topP,
        maxTokens,
      }
      setHistory((prev) => [entry, ...prev])
    } catch (err) {
      const message = err instanceof Error ? err.message : 'Inference failed'
      setError(message)
    } finally {
      setLoading(false)
    }
  }

  function handleHistorySelect(entry: HistoryEntry) {
    setPrompt(entry.prompt)
    setResponse(entry.response)
    setTemperature(entry.temperature)
    setTopP(entry.topP)
    setMaxTokens(entry.maxTokens)
  }

  function handleClearHistory() {
    setHistory([])
  }

  function handleKeyDown(e: React.KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) {
      e.preventDefault()
      handleRun()
    }
  }

  function formatTime(ts: number): string {
    return new Date(ts).toLocaleTimeString('en-US', {
      hour: '2-digit',
      minute: '2-digit',
    })
  }

  return (
    <motion.div
      initial={{ opacity: 0, y: 12 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.3 }}
      className="grid grid-cols-1 lg:grid-cols-3 gap-4"
    >
      {/* Left column: Prompt & Response */}
      <div className="lg:col-span-2 space-y-4">
        {/* Prompt */}
        <Card padding="md">
          <label className="block text-sm font-medium text-gray-700 mb-2">
            Prompt
          </label>
          <textarea
            value={prompt}
            onChange={(e) => setPrompt(e.target.value)}
            onKeyDown={handleKeyDown}
            rows={5}
            placeholder="Enter your prompt..."
            className="
              w-full rounded-xl border border-gray-200 bg-white px-4 py-3 text-sm
              placeholder:text-gray-400 resize-none font-mono
              focus:outline-none focus:ring-2 focus:ring-brand-500 focus:border-transparent
            "
          />
          <div className="flex items-center justify-between mt-3">
            <p className="text-xs text-gray-400">
              Press Ctrl+Enter to run
            </p>
            <Button
              icon={<Sparkles className="w-4 h-4" />}
              loading={loading}
              disabled={!prompt.trim()}
              onClick={handleRun}
            >
              Run Inference
            </Button>
          </div>
        </Card>

        {/* Response */}
        <Card padding="md">
          <div className="flex items-center justify-between mb-3">
            <label className="text-sm font-medium text-gray-700">
              Response
            </label>
            {response && !loading && (
              <span className="text-xs text-gray-400 font-mono">
                {history[0]?.latencyMs ? `${history[0].latencyMs}ms` : ''}
              </span>
            )}
          </div>

          <div
            className={`
              min-h-[200px] rounded-xl border border-gray-200 bg-gray-50 px-4 py-3
              ${loading ? 'flex items-center justify-center' : ''}
            `}
          >
            {loading && (
              <div className="flex flex-col items-center gap-3 py-8">
                <Spinner size="lg" />
                <p className="text-sm text-gray-400">Running inference...</p>
              </div>
            )}

            {!loading && error && (
              <div className="text-sm text-red-500 font-mono whitespace-pre-wrap">
                Error: {error}
              </div>
            )}

            {!loading && !error && response && (
              <motion.pre
                initial={{ opacity: 0 }}
                animate={{ opacity: 1 }}
                className="text-sm text-gray-800 font-mono whitespace-pre-wrap leading-relaxed"
              >
                {response}
              </motion.pre>
            )}

            {!loading && !error && !response && (
              <div className="flex flex-col items-center justify-center py-10 text-gray-400">
                <MessageSquare className="w-8 h-8 mb-2 opacity-40" />
                <p className="text-sm">No response yet</p>
                <p className="text-xs mt-1">Write a prompt and click Run Inference</p>
              </div>
            )}
          </div>
        </Card>
      </div>

      {/* Right column: Parameters & History */}
      <div className="space-y-4">
        {/* Parameters */}
        <Card padding="md">
          <h3 className="text-sm font-semibold text-gray-700 mb-4 flex items-center gap-2">
            <Settings2 className="w-4 h-4 text-brand-500" />
            Parameters
          </h3>
          <div className="space-y-5">
            <Slider
              label="Temperature"
              value={temperature}
              onChange={setTemperature}
              min={0}
              max={2}
              step={0.1}
              hint="Higher values produce more creative output"
            />
            <Slider
              label="Top P"
              value={topP}
              onChange={setTopP}
              min={0}
              max={1}
              step={0.05}
              hint="Nucleus sampling threshold"
            />
            <Slider
              label="Max Tokens"
              value={maxTokens}
              onChange={setMaxTokens}
              min={1}
              max={2048}
              step={1}
              hint="Maximum tokens to generate"
            />
          </div>
        </Card>

        {/* History */}
        <Card padding="md">
          <div className="flex items-center justify-between mb-3">
            <h3 className="text-sm font-semibold text-gray-700 flex items-center gap-2">
              <Clock className="w-4 h-4 text-brand-500" />
              History
            </h3>
            {history.length > 0 && (
              <button
                type="button"
                onClick={handleClearHistory}
                className="text-xs text-gray-400 hover:text-red-500 transition-colors flex items-center gap-1"
              >
                <Trash2 className="w-3 h-3" />
                Clear
              </button>
            )}
          </div>

          <div className="space-y-2 max-h-80 overflow-y-auto">
            <AnimatePresence mode="popLayout">
              {history.map((entry) => (
                <motion.button
                  key={entry.id}
                  type="button"
                  initial={{ opacity: 0, y: -8 }}
                  animate={{ opacity: 1, y: 0 }}
                  exit={{ opacity: 0, scale: 0.95 }}
                  onClick={() => handleHistorySelect(entry)}
                  className="
                    w-full text-left p-3 rounded-xl border border-gray-100 bg-gray-50
                    hover:bg-brand-50 hover:border-brand-200/50
                    transition-colors duration-200
                  "
                >
                  <p className="text-xs font-mono text-gray-700 truncate mb-1.5">
                    {entry.prompt}
                  </p>
                  <div className="flex items-center gap-3 text-[11px] text-gray-400">
                    <span className="flex items-center gap-1">
                      <Clock className="w-2.5 h-2.5" />
                      {formatTime(entry.timestamp)}
                    </span>
                    <span className="font-mono">{entry.latencyMs}ms</span>
                    <span className="font-mono">T={entry.temperature}</span>
                  </div>
                </motion.button>
              ))}
            </AnimatePresence>

            {history.length === 0 && (
              <div className="text-center py-6 text-gray-400">
                <p className="text-xs">No history yet</p>
              </div>
            )}
          </div>
        </Card>
      </div>
    </motion.div>
  )
}
