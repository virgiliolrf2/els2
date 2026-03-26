import { useState, useRef, useCallback, useEffect, useMemo } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { motion, AnimatePresence } from 'framer-motion'
import {
    MessageSquare, Code2, Eye, Mic, Tag, Send, Sparkles, ArrowLeft,
    Upload, X, ImageIcon, FileAudio, Trash2, Clock, Settings2, Copy,
    Check, AlertTriangle, Bot, User,
} from 'lucide-react'
import PageShell from '@/components/layout/PageShell'
import Card from '@/components/ui/Card'
import Button from '@/components/ui/Button'
import Slider from '@/components/ui/Slider'
import Spinner from '@/components/ui/Spinner'
import { runTextInference, runVisionInference, runAudioInference, runClassifyInference, runStreamingInference } from '@/api/inference'
import type { InferenceParams, InferenceResponse } from '@/api/inference'
import { useJobs } from '@/api/jobs'
import { useRegistryModels } from '@/api/registry'
import { useAuthStore } from '@/store/auth'

/* ── Types ── */

type StudioType = 'llm' | 'code' | 'vision' | 'audio' | 'classification'

const STUDIOS: { key: StudioType; label: string; icon: React.ElementType; color: string; gradient: string; banner: string; desc: string }[] = [
    { key: 'llm', label: 'Chat', icon: MessageSquare, color: 'text-emerald-500', gradient: 'from-emerald-500 to-teal-500', banner: 'bg-emerald-50 dark:bg-emerald-900/20', desc: 'Conversational AI — chat with your LLM' },
    { key: 'code', label: 'Code', icon: Code2, color: 'text-blue-500', gradient: 'from-blue-500 to-indigo-500', banner: 'bg-blue-50 dark:bg-blue-900/20', desc: 'Code generation, completion & explanation' },
    { key: 'vision', label: 'Vision', icon: Eye, color: 'text-purple-500', gradient: 'from-purple-500 to-pink-500', banner: 'bg-purple-50 dark:bg-purple-900/20', desc: 'Upload an image — your model analyzes it' },
    { key: 'audio', label: 'Audio', icon: Mic, color: 'text-amber-500', gradient: 'from-amber-500 to-orange-500', banner: 'bg-amber-50 dark:bg-amber-900/20', desc: 'Upload audio and get it transcribed' },
    { key: 'classification', label: 'Classify', icon: Tag, color: 'text-rose-500', gradient: 'from-rose-500 to-red-500', banner: 'bg-rose-50 dark:bg-rose-900/20', desc: 'Text classification with confidence scores' },
]

interface ChatMessage {
    role: 'user' | 'assistant' | 'system'
    content: string
    timestamp: number
}

/* ── Helpers ── */

function getResponseText(res: InferenceResponse): string {
    return res.response ?? res.text ?? res.output ?? res.transcription ?? JSON.stringify(res)
}

function copyToClipboard(text: string) {
    navigator.clipboard.writeText(text).catch(() => { })
}

/* ── Sub-Components ── */

function ParametersSidebar({ params, onChange }: { params: InferenceParams; onChange: (p: InferenceParams) => void }) {
    return (
        <Card padding="md">
            <h3 className="text-sm font-semibold text-gray-700 dark:text-gray-200 mb-4 flex items-center gap-2">
                <Settings2 className="w-4 h-4 text-brand-500" />
                Parameters
            </h3>
            <div className="space-y-5">
                <Slider
                    label="Temperature"
                    value={params.temperature ?? 0.7}
                    onChange={(v) => onChange({ ...params, temperature: v })}
                    min={0} max={2} step={0.1}
                    hint="Higher = more creative"
                />
                <Slider
                    label="Top P"
                    value={params.top_p ?? 0.9}
                    onChange={(v) => onChange({ ...params, top_p: v })}
                    min={0} max={1} step={0.05}
                    hint="Nucleus sampling threshold"
                />
                <Slider
                    label="Max Tokens"
                    value={params.max_tokens ?? 512}
                    onChange={(v) => onChange({ ...params, max_tokens: v })}
                    min={1} max={4096} step={1}
                    hint="Maximum tokens to generate"
                />
                <Slider
                    label="Repetition Penalty"
                    value={params.repetition_penalty ?? 1.15}
                    onChange={(v) => onChange({ ...params, repetition_penalty: v })}
                    min={1} max={2} step={0.05}
                    hint="Higher = less repetitive"
                />
            </div>
        </Card>
    )
}

interface ModelOption {
    id: string
    label: string
    sublabel: string
    type: 'job' | 'registry'
}

function ModelInput({ value, onChange }: { value: string; onChange: (v: string) => void }) {
    const { data: jobs } = useJobs()
    const { data: registryModels } = useRegistryModels()
    const [open, setOpen] = useState(false)
    const [filter, setFilter] = useState('')
    const wrapperRef = useRef<HTMLDivElement>(null)

    const options = useMemo<ModelOption[]>(() => {
        const opts: ModelOption[] = []
        if (jobs) {
            for (const j of jobs) {
                if (j.status === 'COMPLETED') {
                    opts.push({
                        id: j.job_id,
                        label: j.job_id,
                        sublabel: `${j.model} · ${j.training_method || 'fine-tune'}`,
                        type: 'job',
                    })
                }
            }
        }
        if (registryModels) {
            for (const m of registryModels) {
                opts.push({
                    id: m.job_id || m.name,
                    label: m.name,
                    sublabel: `v${m.version} · ${m.stage}`,
                    type: 'registry',
                })
            }
        }
        return opts
    }, [jobs, registryModels])

    const filtered = useMemo(() => {
        if (!filter) return options
        const q = filter.toLowerCase()
        return options.filter((o) => o.label.toLowerCase().includes(q) || o.sublabel.toLowerCase().includes(q))
    }, [options, filter])

    useEffect(() => {
        function handleClickOutside(e: MouseEvent) {
            if (wrapperRef.current && !wrapperRef.current.contains(e.target as Node)) setOpen(false)
        }
        document.addEventListener('mousedown', handleClickOutside)
        return () => document.removeEventListener('mousedown', handleClickOutside)
    }, [])

    return (
        <div ref={wrapperRef} className="relative flex items-center gap-2">
            <div className="relative flex-1">
                <Bot className="absolute left-3 top-1/2 -translate-y-1/2 w-4 h-4 text-gray-400 dark:text-gray-500" />
                <input
                    type="text"
                    value={value}
                    onChange={(e) => { onChange(e.target.value); setFilter(e.target.value); setOpen(true) }}
                    onFocus={() => setOpen(true)}
                    placeholder="Model name or Job ID — type to search"
                    className="w-full pl-10 pr-4 py-2.5 bg-gray-50 dark:bg-gray-800 rounded-xl border border-gray-200 dark:border-gray-700 text-sm font-mono text-gray-900 dark:text-gray-100 placeholder:text-gray-400 dark:placeholder:text-gray-500 focus:outline-none focus:ring-2 focus:ring-brand-500 focus:border-transparent"
                />
            </div>

            <AnimatePresence>
                {open && filtered.length > 0 && (
                    <motion.div
                        initial={{ opacity: 0, y: -4 }}
                        animate={{ opacity: 1, y: 0 }}
                        exit={{ opacity: 0, y: -4 }}
                        className="absolute top-full left-0 right-0 mt-1 z-50 max-h-60 overflow-y-auto rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 shadow-xl"
                    >
                        {filtered.map((opt) => (
                            <button
                                key={`${opt.type}-${opt.id}`}
                                type="button"
                                onClick={() => { onChange(opt.id); setOpen(false) }}
                                className="w-full text-left px-4 py-2.5 hover:bg-gray-50 dark:hover:bg-gray-700 transition-colors border-b border-gray-100 dark:border-gray-700 last:border-0"
                            >
                                <div className="flex items-center gap-2">
                                    <span className={`text-[10px] font-bold uppercase px-1.5 py-0.5 rounded ${opt.type === 'job' ? 'bg-emerald-100 dark:bg-emerald-900/30 text-emerald-700 dark:text-emerald-400' : 'bg-blue-100 dark:bg-blue-900/30 text-blue-700 dark:text-blue-400'}`}>
                                        {opt.type === 'job' ? 'Job' : 'Model'}
                                    </span>
                                    <span className="text-sm font-mono text-gray-900 dark:text-gray-100 truncate">{opt.label}</span>
                                </div>
                                <p className="text-xs text-gray-500 dark:text-gray-400 mt-0.5 ml-[52px]">{opt.sublabel}</p>
                            </button>
                        ))}
                    </motion.div>
                )}
            </AnimatePresence>
        </div>
    )
}

/* ─────────────────────── LLM CHAT STUDIO ─────────────────────── */

function LLMStudio({ model, params }: { model: string; params: InferenceParams }) {
    const [messages, setMessages] = useState<ChatMessage[]>([])
    const [input, setInput] = useState('')
    const [systemPrompt, setSystemPrompt] = useState('')
    const [showSystem, setShowSystem] = useState(false)
    const [loading, setLoading] = useState(false)
    const [streamEnabled, setStreamEnabled] = useState(false)
    const scrollRef = useRef<HTMLDivElement>(null)
    const abortRef = useRef<AbortController | null>(null)

    const scrollToBottom = () => {
        setTimeout(() => scrollRef.current?.scrollTo({ top: scrollRef.current.scrollHeight, behavior: 'smooth' }), 100)
    }

    const handleCancel = () => {
        abortRef.current?.abort()
        abortRef.current = null
        setLoading(false)
    }

    const handleSend = async () => {
        if (!input.trim() || loading) return
        const userMsg: ChatMessage = { role: 'user', content: input.trim(), timestamp: Date.now() }
        setMessages((prev) => [...prev, userMsg])
        setInput('')
        setLoading(true)
        scrollToBottom()

        abortRef.current = new AbortController()
        try {
            if (streamEnabled) {
                // Streaming mode — use mesh gateway
                const apiMessages = [
                    ...(systemPrompt ? [{ role: 'system', content: systemPrompt }] : []),
                    ...messages.map((m) => ({ role: m.role, content: m.content })),
                    { role: 'user', content: userMsg.content },
                ]
                const placeholderMsg: ChatMessage = { role: 'assistant', content: '', timestamp: Date.now() }
                setMessages((prev) => [...prev, placeholderMsg])

                await runStreamingInference(
                    { model, messages: apiMessages, stream: true, ...params },
                    (token) => {
                        setMessages((prev) => {
                            const updated = [...prev]
                            const last = updated[updated.length - 1]
                            if (last && last.role === 'assistant') {
                                updated[updated.length - 1] = { ...last, content: last.content + token }
                            }
                            return updated
                        })
                        scrollToBottom()
                    },
                    abortRef.current!.signal,
                )
            } else {
                // Non-streaming mode — original path
                const fullPrompt = messages.map((m) => `${m.role === 'user' ? 'User' : 'Assistant'}: ${m.content}`).join('\n') + `\nUser: ${userMsg.content}\nAssistant:`
                const res = await runTextInference({
                    model,
                    prompt: fullPrompt,
                    system_prompt: systemPrompt || undefined,
                    ...params,
                }, abortRef.current.signal)
                const assistantMsg: ChatMessage = { role: 'assistant', content: getResponseText(res), timestamp: Date.now() }
                setMessages((prev) => [...prev, assistantMsg])
            }
        } catch (err) {
            if (err instanceof DOMException && err.name === 'AbortError') return
            const errMsg: ChatMessage = { role: 'assistant', content: `Error: ${err instanceof Error ? err.message : 'Inference failed'}`, timestamp: Date.now() }
            setMessages((prev) => [...prev, errMsg])
        } finally {
            abortRef.current = null
            setLoading(false)
            scrollToBottom()
        }
    }

    return (
        <div className="flex flex-col h-full">
            {/* System prompt toggle */}
            <div className="mb-3">
                <div className="flex items-center gap-4">
                    <button
                        onClick={() => setShowSystem(!showSystem)}
                        className="text-xs text-gray-500 hover:text-gray-700 dark:text-gray-400 dark:hover:text-gray-200 flex items-center gap-1 transition-colors"
                    >
                        <Settings2 className="w-3 h-3" />
                        {showSystem ? 'Hide' : 'Show'} System Prompt
                    </button>
                    <label className="text-xs text-gray-500 dark:text-gray-400 flex items-center gap-1.5 cursor-pointer select-none">
                        <input
                            type="checkbox"
                            checked={streamEnabled}
                            onChange={(e) => setStreamEnabled(e.target.checked)}
                            className="w-3 h-3 rounded border-gray-300 dark:border-gray-600 text-brand-500 focus:ring-brand-500"
                        />
                        Stream tokens
                    </label>
                </div>
                <AnimatePresence>
                    {showSystem && (
                        <motion.div initial={{ height: 0, opacity: 0 }} animate={{ height: 'auto', opacity: 1 }} exit={{ height: 0, opacity: 0 }}>
                            <textarea
                                value={systemPrompt}
                                onChange={(e) => setSystemPrompt(e.target.value)}
                                placeholder="You are a helpful assistant..."
                                rows={2}
                                className="w-full mt-2 px-3 py-2 text-xs font-mono bg-gray-50 dark:bg-gray-800 border border-gray-200 dark:border-gray-700 text-gray-900 dark:text-gray-100 rounded-lg resize-none focus:outline-none focus:ring-2 focus:ring-brand-500"
                            />
                        </motion.div>
                    )}
                </AnimatePresence>
            </div>

            {/* Chat area */}
            <div ref={scrollRef} className="flex-1 overflow-y-auto space-y-3 min-h-[350px] max-h-[500px] p-4 bg-gradient-to-b from-gray-50/50 to-white dark:from-gray-800/50 dark:to-gray-900 rounded-xl border border-gray-100 dark:border-gray-700">
                {messages.length === 0 && !loading && (
                    <div className="flex flex-col items-center justify-center h-full text-gray-400 dark:text-gray-500 py-16">
                        <MessageSquare className="w-10 h-10 mb-3 opacity-30" />
                        <p className="text-sm font-medium">Start a conversation</p>
                        <p className="text-xs mt-1">Type a message below to chat with your model</p>
                    </div>
                )}

                {messages.map((msg, i) => (
                    <motion.div
                        key={i}
                        initial={{ opacity: 0, y: 8 }}
                        animate={{ opacity: 1, y: 0 }}
                        className={`flex gap-3 ${msg.role === 'user' ? 'justify-end' : 'justify-start'}`}
                    >
                        {msg.role === 'assistant' && (
                            <div className="w-7 h-7 rounded-full bg-gradient-to-br from-emerald-500 to-teal-500 flex items-center justify-center flex-shrink-0 mt-1">
                                <Bot className="w-4 h-4 text-white" />
                            </div>
                        )}
                        <div className={`group relative max-w-[75%] px-4 py-3 rounded-2xl text-sm leading-relaxed ${msg.role === 'user'
                            ? 'bg-brand-gradient text-white rounded-br-md'
                            : 'bg-white dark:bg-gray-800 border border-gray-200 dark:border-gray-700 text-gray-800 dark:text-gray-200 rounded-bl-md shadow-sm'
                            }`}>
                            <p className="whitespace-pre-wrap">{msg.content}</p>
                            <button
                                onClick={() => copyToClipboard(msg.content)}
                                className="absolute -top-2 -right-2 opacity-0 group-hover:opacity-100 transition-opacity w-6 h-6 bg-white dark:bg-gray-700 border border-gray-200 dark:border-gray-600 rounded-full flex items-center justify-center shadow-sm"
                            >
                                <Copy className="w-3 h-3 text-gray-500" />
                            </button>
                        </div>
                        {msg.role === 'user' && (
                            <div className="w-7 h-7 rounded-full bg-gray-200 dark:bg-gray-700 flex items-center justify-center flex-shrink-0 mt-1">
                                <User className="w-4 h-4 text-gray-600 dark:text-gray-300" />
                            </div>
                        )}
                    </motion.div>
                ))}

                {loading && (
                    <motion.div initial={{ opacity: 0 }} animate={{ opacity: 1 }} className="flex gap-3 items-start">
                        <div className="w-7 h-7 rounded-full bg-gradient-to-br from-emerald-500 to-teal-500 flex items-center justify-center flex-shrink-0">
                            <Bot className="w-4 h-4 text-white" />
                        </div>
                        <div className="px-4 py-3 bg-white dark:bg-gray-800 border border-gray-200 dark:border-gray-700 rounded-2xl rounded-bl-md shadow-sm">
                            <div className="flex gap-1.5">
                                <div className="w-2 h-2 bg-gray-300 dark:bg-gray-600 rounded-full animate-bounce" style={{ animationDelay: '0ms' }} />
                                <div className="w-2 h-2 bg-gray-300 dark:bg-gray-600 rounded-full animate-bounce" style={{ animationDelay: '150ms' }} />
                                <div className="w-2 h-2 bg-gray-300 dark:bg-gray-600 rounded-full animate-bounce" style={{ animationDelay: '300ms' }} />
                            </div>
                        </div>
                        <button onClick={handleCancel} className="mt-1 p-1.5 rounded-lg text-gray-400 hover:text-red-500 hover:bg-red-50 dark:hover:bg-red-900/20 transition-colors" title="Cancel">
                            <X className="w-4 h-4" />
                        </button>
                    </motion.div>
                )}
            </div>

            {/* Input bar */}
            <div className="flex gap-2 mt-3">
                <button
                    onClick={() => { setMessages([]); setInput('') }}
                    className="p-2.5 rounded-xl text-gray-400 hover:text-red-500 hover:bg-red-50 dark:hover:bg-red-900/20 transition-colors"
                    title="Clear chat"
                >
                    <Trash2 className="w-4 h-4" />
                </button>
                <div className="relative flex-1">
                    <input
                        value={input}
                        onChange={(e) => setInput(e.target.value)}
                        onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); handleSend() } }}
                        placeholder="Type your message..."
                        className="w-full px-4 py-2.5 pr-12 bg-white dark:bg-gray-800 rounded-xl border border-gray-200 dark:border-gray-700 text-sm text-gray-900 dark:text-gray-100 placeholder:text-gray-400 dark:placeholder:text-gray-500 focus:outline-none focus:ring-2 focus:ring-brand-500 focus:border-transparent"
                    />
                    <button
                        onClick={handleSend}
                        disabled={!input.trim() || loading}
                        className="absolute right-2 top-1/2 -translate-y-1/2 p-1.5 rounded-lg bg-brand-gradient text-white disabled:opacity-40 transition-opacity hover:shadow-brand-sm"
                    >
                        <Send className="w-4 h-4" />
                    </button>
                </div>
            </div>
        </div>
    )
}

/* ─────────────────────── CODE STUDIO ─────────────────────── */

function CodeStudio({ model, params }: { model: string; params: InferenceParams }) {
    const [code, setCode] = useState('')
    const [mode, setMode] = useState<'generate' | 'complete' | 'explain'>('generate')
    const [language, setLanguage] = useState('python')
    const [result, setResult] = useState<string | null>(null)
    const [loading, setLoading] = useState(false)
    const [error, setError] = useState<string | null>(null)
    const [copied, setCopied] = useState(false)
    const abortRef = useRef<AbortController | null>(null)

    const handleCancel = () => { abortRef.current?.abort(); abortRef.current = null; setLoading(false) }

    const LANGUAGES = ['python', 'javascript', 'typescript', 'java', 'cpp', 'rust', 'go', 'html', 'sql']
    const MODES = [
        { key: 'generate', label: 'Generate', desc: 'Generate code from description' },
        { key: 'complete', label: 'Complete', desc: 'Complete the code below' },
        { key: 'explain', label: 'Explain', desc: 'Explain what this code does' },
    ] as const

    const handleRun = async () => {
        if (!code.trim() || loading) return
        setLoading(true); setError(null); setResult(null)
        abortRef.current = new AbortController()

        const prompts: Record<string, string> = {
            generate: `Generate ${language} code for the following request:\n${code}\n\nCode:`,
            complete: `Complete the following ${language} code:\n\`\`\`${language}\n${code}\n\`\`\`\n\nCompleted code:`,
            explain: `Explain the following ${language} code:\n\`\`\`${language}\n${code}\n\`\`\`\n\nExplanation:`,
        }

        try {
            const res = await runTextInference({ model, prompt: prompts[mode], ...params }, abortRef.current.signal)
            setResult(getResponseText(res))
        } catch (err) {
            if (err instanceof DOMException && err.name === 'AbortError') return
            setError(err instanceof Error ? err.message : 'Code inference failed')
        } finally {
            abortRef.current = null
            setLoading(false)
        }
    }

    const handleCopy = () => {
        if (result) { copyToClipboard(result); setCopied(true); setTimeout(() => setCopied(false), 2000) }
    }

    return (
        <div className="space-y-4">
            {/* Mode + Language */}
            <div className="flex flex-wrap items-center gap-3">
                <div className="flex bg-gray-100 dark:bg-gray-800 rounded-xl p-1 gap-0.5">
                    {MODES.map((m) => (
                        <button
                            key={m.key}
                            onClick={() => setMode(m.key)}
                            className={`px-3 py-1.5 rounded-lg text-xs font-medium transition-all ${mode === m.key ? 'bg-white dark:bg-gray-700 text-gray-900 dark:text-gray-100 shadow-sm' : 'text-gray-500 dark:text-gray-400 hover:text-gray-700 dark:hover:text-gray-200'}`}
                        >
                            {m.label}
                        </button>
                    ))}
                </div>
                <select
                    value={language}
                    onChange={(e) => setLanguage(e.target.value)}
                    className="px-3 py-1.5 rounded-lg bg-gray-100 dark:bg-gray-800 text-xs font-medium text-gray-700 dark:text-gray-300 border-0 focus:ring-2 focus:ring-brand-500"
                >
                    {LANGUAGES.map((l) => <option key={l} value={l}>{l}</option>)}
                </select>
            </div>

            {/* Input */}
            <div className="relative">
                <textarea
                    value={code}
                    onChange={(e) => setCode(e.target.value)}
                    rows={10}
                    placeholder={mode === 'generate' ? 'Describe what code you need...' : 'Paste your code here...'}
                    className="w-full px-4 py-3 bg-gray-900 text-green-400 rounded-xl text-sm font-mono placeholder:text-gray-600 resize-none focus:outline-none focus:ring-2 focus:ring-brand-500 leading-relaxed"
                    onKeyDown={(e) => { if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) { e.preventDefault(); handleRun() } }}
                />
                <span className="absolute top-2 right-3 text-[10px] font-mono text-gray-500 dark:text-gray-400">{language}</span>
            </div>

            {/* Run button */}
            <div className="flex items-center justify-between">
                <p className="text-xs text-gray-400 dark:text-gray-500">Ctrl+Enter to run</p>
                <div className="flex items-center gap-2">
                    {loading && (
                        <Button variant="ghost" onClick={handleCancel}>
                            Cancel
                        </Button>
                    )}
                    <Button icon={<Sparkles className="w-4 h-4" />} onClick={handleRun} loading={loading} disabled={!code.trim()}>
                        {MODES.find((m) => m.key === mode)?.label}
                    </Button>
                </div>
            </div>

            {/* Output */}
            {(result || error || loading) && (
                <div className="relative">
                    <div className="flex items-center justify-between mb-2">
                        <span className="text-xs font-medium text-gray-500 dark:text-gray-400">Output</span>
                        {result && (
                            <button onClick={handleCopy} className="text-xs text-gray-400 hover:text-gray-700 dark:hover:text-gray-200 flex items-center gap-1 transition-colors">
                                {copied ? <Check className="w-3 h-3 text-emerald-500" /> : <Copy className="w-3 h-3" />}
                                {copied ? 'Copied!' : 'Copy'}
                            </button>
                        )}
                    </div>
                    <div className="rounded-xl bg-gray-900 p-4 min-h-[120px]">
                        {loading && (
                            <div className="flex items-center justify-center py-8">
                                <Spinner size="lg" />
                            </div>
                        )}
                        {!loading && error && <p className="text-sm text-red-400 font-mono">{error}</p>}
                        {!loading && result && (
                            <motion.pre initial={{ opacity: 0 }} animate={{ opacity: 1 }} className="text-sm text-green-400 font-mono whitespace-pre-wrap leading-relaxed">
                                {result}
                            </motion.pre>
                        )}
                    </div>
                </div>
            )}
        </div>
    )
}

/* ─────────────────────── VISION STUDIO ─────────────────────── */

function VisionStudio({ model, params }: { model: string; params: InferenceParams }) {
    const [image, setImage] = useState<File | null>(null)
    const [preview, setPreview] = useState<string | null>(null)
    const [prompt, setPrompt] = useState('')
    const [result, setResult] = useState<string | null>(null)
    const [loading, setLoading] = useState(false)
    const [error, setError] = useState<string | null>(null)
    const [dragOver, setDragOver] = useState(false)
    const fileRef = useRef<HTMLInputElement>(null)
    const abortRef = useRef<AbortController | null>(null)

    const handleCancel = () => { abortRef.current?.abort(); abortRef.current = null; setLoading(false) }

    const handleFile = useCallback((file: File) => {
        if (!file.type.startsWith('image/')) return
        setImage(file)
        const reader = new FileReader()
        reader.onloadend = () => setPreview(reader.result as string)
        reader.readAsDataURL(file)
        setResult(null); setError(null)
    }, [])

    const handleDrop = (e: React.DragEvent) => {
        e.preventDefault(); setDragOver(false)
        const file = e.dataTransfer.files[0]
        if (file) handleFile(file)
    }

    const handleAnalyze = async () => {
        if (!image || loading) return
        setLoading(true); setError(null); setResult(null)
        abortRef.current = new AbortController()
        try {
            const res = await runVisionInference(model, image, prompt || 'Describe this image in detail', params, abortRef.current.signal)
            setResult(getResponseText(res))
        } catch (err) {
            if (err instanceof DOMException && err.name === 'AbortError') return
            setError(err instanceof Error ? err.message : 'Vision inference failed')
        } finally {
            abortRef.current = null
            setLoading(false)
        }
    }

    const clearImage = () => { setImage(null); setPreview(null); setResult(null); setError(null) }

    return (
        <div className="space-y-4">
            {/* Upload zone */}
            {!preview ? (
                <div
                    onDragOver={(e) => { e.preventDefault(); setDragOver(true) }}
                    onDragLeave={() => setDragOver(false)}
                    onDrop={handleDrop}
                    onClick={() => fileRef.current?.click()}
                    className={`
            relative flex flex-col items-center justify-center gap-4 py-16 rounded-2xl border-2 border-dashed cursor-pointer transition-all duration-200
            ${dragOver
                            ? 'border-purple-400 bg-purple-50 dark:bg-purple-900/20 scale-[1.01]'
                            : 'border-gray-200 dark:border-gray-700 bg-gray-50/60 dark:bg-gray-800/60 hover:border-purple-300 hover:bg-purple-50/40 dark:hover:bg-purple-900/10'
                        }
          `}
                >
                    <div className={`w-16 h-16 rounded-2xl flex items-center justify-center transition-colors ${dragOver ? 'bg-purple-100 dark:bg-purple-900/30' : 'bg-gray-100 dark:bg-gray-700'}`}>
                        <ImageIcon className={`w-8 h-8 ${dragOver ? 'text-purple-500' : 'text-gray-400 dark:text-gray-500'}`} />
                    </div>
                    <div className="text-center">
                        <p className="text-sm font-medium text-gray-700 dark:text-gray-300">Drop an image here or <span className="text-purple-600 dark:text-purple-400">browse</span></p>
                        <p className="text-xs text-gray-400 dark:text-gray-500 mt-1">Supports PNG, JPG, WEBP • Max 10MB</p>
                    </div>
                    <input ref={fileRef} type="file" accept="image/*" hidden onChange={(e) => { const f = e.target.files?.[0]; if (f) handleFile(f) }} />
                </div>
            ) : (
                <div className="relative group">
                    <img src={preview} alt="Uploaded" className="w-full max-h-[400px] object-contain rounded-2xl border border-gray-200 dark:border-gray-700 bg-gray-50 dark:bg-gray-800" />
                    <button onClick={clearImage} className="absolute top-3 right-3 w-8 h-8 bg-black/50 backdrop-blur rounded-full flex items-center justify-center text-white opacity-0 group-hover:opacity-100 transition-opacity hover:bg-black/70">
                        <X className="w-4 h-4" />
                    </button>
                    <div className="absolute bottom-3 left-3 px-3 py-1.5 bg-black/50 backdrop-blur rounded-lg text-xs text-white font-mono">
                        {image?.name} · {((image?.size || 0) / 1024).toFixed(0)}KB
                    </div>
                </div>
            )}

            {/* Prompt */}
            <div className="flex gap-2">
                <input
                    value={prompt}
                    onChange={(e) => setPrompt(e.target.value)}
                    placeholder="Ask something about the image... (optional)"
                    className="flex-1 px-4 py-2.5 bg-white dark:bg-gray-800 rounded-xl border border-gray-200 dark:border-gray-700 text-sm text-gray-900 dark:text-gray-100 placeholder:text-gray-400 dark:placeholder:text-gray-500 focus:outline-none focus:ring-2 focus:ring-purple-500"
                    onKeyDown={(e) => { if (e.key === 'Enter') handleAnalyze() }}
                />
                {loading && (
                    <Button variant="ghost" onClick={handleCancel}>
                        Cancel
                    </Button>
                )}
                <Button icon={<Eye className="w-4 h-4" />} onClick={handleAnalyze} loading={loading} disabled={!image}>
                    Analyze
                </Button>
            </div>

            {/* Result */}
            {(result || error || loading) && (
                <Card padding="md" className="bg-purple-50/30 dark:bg-purple-900/10 border-purple-200/30 dark:border-purple-800/30">
                    <label className="text-xs font-medium text-purple-600 dark:text-purple-400 mb-2 block">AI Analysis</label>
                    {loading && <div className="flex items-center justify-center py-8"><Spinner size="lg" /></div>}
                    {!loading && error && <p className="text-sm text-red-500">{error}</p>}
                    {!loading && result && (
                        <motion.p initial={{ opacity: 0 }} animate={{ opacity: 1 }} className="text-sm text-gray-800 dark:text-gray-200 leading-relaxed whitespace-pre-wrap">
                            {result}
                        </motion.p>
                    )}
                </Card>
            )}
        </div>
    )
}

/* ─────────────────────── AUDIO STUDIO ─────────────────────── */

function AudioStudio({ model, params }: { model: string; params: InferenceParams }) {
    const [audio, setAudio] = useState<File | null>(null)
    const [result, setResult] = useState<string | null>(null)
    const [loading, setLoading] = useState(false)
    const [error, setError] = useState<string | null>(null)
    const [dragOver, setDragOver] = useState(false)
    const fileRef = useRef<HTMLInputElement>(null)
    const [audioUrl, setAudioUrl] = useState<string | null>(null)
    const abortRef = useRef<AbortController | null>(null)

    const handleCancel = () => { abortRef.current?.abort(); abortRef.current = null; setLoading(false) }

    const handleFile = useCallback((file: File) => {
        if (!file.type.startsWith('audio/') && !file.name.match(/\.(wav|mp3|ogg|flac|m4a|webm)$/i)) return
        if (audioUrl) URL.revokeObjectURL(audioUrl)
        setAudio(file)
        setAudioUrl(URL.createObjectURL(file))
        setResult(null); setError(null)
    }, [audioUrl])

    const handleDrop = (e: React.DragEvent) => {
        e.preventDefault(); setDragOver(false)
        const file = e.dataTransfer.files[0]
        if (file) handleFile(file)
    }

    const handleTranscribe = async () => {
        if (!audio || loading) return
        setLoading(true); setError(null); setResult(null)
        abortRef.current = new AbortController()
        try {
            const res = await runAudioInference(model, audio, params, abortRef.current.signal)
            setResult(res.transcription ?? getResponseText(res))
        } catch (err) {
            if (err instanceof DOMException && err.name === 'AbortError') return
            setError(err instanceof Error ? err.message : 'Transcription failed')
        } finally {
            abortRef.current = null
            setLoading(false)
        }
    }

    const clearAudio = () => {
        if (audioUrl) URL.revokeObjectURL(audioUrl)
        setAudio(null); setAudioUrl(null); setResult(null); setError(null)
    }

    return (
        <div className="space-y-4">
            {/* Upload zone */}
            {!audio ? (
                <div
                    onDragOver={(e) => { e.preventDefault(); setDragOver(true) }}
                    onDragLeave={() => setDragOver(false)}
                    onDrop={handleDrop}
                    onClick={() => fileRef.current?.click()}
                    className={`
            relative flex flex-col items-center justify-center gap-4 py-16 rounded-2xl border-2 border-dashed cursor-pointer transition-all duration-200
            ${dragOver
                            ? 'border-amber-400 bg-amber-50 dark:bg-amber-900/20 scale-[1.01]'
                            : 'border-gray-200 dark:border-gray-700 bg-gray-50/60 dark:bg-gray-800/60 hover:border-amber-300 hover:bg-amber-50/40 dark:hover:bg-amber-900/10'
                        }
          `}
                >
                    <div className={`w-16 h-16 rounded-2xl flex items-center justify-center transition-colors ${dragOver ? 'bg-amber-100 dark:bg-amber-900/30' : 'bg-gray-100 dark:bg-gray-700'}`}>
                        <FileAudio className={`w-8 h-8 ${dragOver ? 'text-amber-500' : 'text-gray-400 dark:text-gray-500'}`} />
                    </div>
                    <div className="text-center">
                        <p className="text-sm font-medium text-gray-700 dark:text-gray-300">Drop an audio file here or <span className="text-amber-600 dark:text-amber-400">browse</span></p>
                        <p className="text-xs text-gray-400 dark:text-gray-500 mt-1">Supports WAV, MP3, OGG, FLAC, M4A</p>
                    </div>
                    <input ref={fileRef} type="file" accept="audio/*,.wav,.mp3,.ogg,.flac,.m4a" hidden onChange={(e) => { const f = e.target.files?.[0]; if (f) handleFile(f) }} />
                </div>
            ) : (
                <Card padding="md" className="bg-amber-50/30 dark:bg-amber-900/10 border-amber-200/30 dark:border-amber-800/30">
                    <div className="flex items-center justify-between mb-3">
                        <div className="flex items-center gap-3">
                            <div className="w-10 h-10 rounded-xl bg-gradient-to-br from-amber-500 to-orange-500 flex items-center justify-center">
                                <FileAudio className="w-5 h-5 text-white" />
                            </div>
                            <div>
                                <p className="text-sm font-medium text-gray-900 dark:text-gray-100 truncate max-w-[200px]">{audio.name}</p>
                                <p className="text-xs text-gray-500 dark:text-gray-400">{(audio.size / 1024).toFixed(0)} KB</p>
                            </div>
                        </div>
                        <button onClick={clearAudio} className="p-1.5 rounded-lg text-gray-400 hover:text-red-500 hover:bg-red-50 dark:hover:bg-red-900/20 transition-colors">
                            <X className="w-4 h-4" />
                        </button>
                    </div>
                    {audioUrl && (
                        <audio controls src={audioUrl} className="w-full h-10 rounded-lg" />
                    )}
                </Card>
            )}

            {/* Transcribe button */}
            <div className="flex justify-end gap-2">
                {loading && (
                    <Button variant="ghost" onClick={handleCancel}>
                        Cancel
                    </Button>
                )}
                <Button icon={<Mic className="w-4 h-4" />} onClick={handleTranscribe} loading={loading} disabled={!audio}>
                    Transcribe
                </Button>
            </div>

            {/* Result */}
            {(result || error || loading) && (
                <Card padding="md" className="bg-amber-50/30 dark:bg-amber-900/10 border-amber-200/30 dark:border-amber-800/30">
                    <div className="flex items-center justify-between mb-2">
                        <label className="text-xs font-medium text-amber-600 dark:text-amber-400">Transcription</label>
                        {result && (
                            <button onClick={() => copyToClipboard(result)} className="text-xs text-gray-400 hover:text-gray-700 dark:hover:text-gray-200 flex items-center gap-1">
                                <Copy className="w-3 h-3" /> Copy
                            </button>
                        )}
                    </div>
                    {loading && <div className="flex items-center justify-center py-8"><Spinner size="lg" /></div>}
                    {!loading && error && <p className="text-sm text-red-500">{error}</p>}
                    {!loading && result && (
                        <motion.p initial={{ opacity: 0 }} animate={{ opacity: 1 }} className="text-sm text-gray-800 dark:text-gray-200 leading-relaxed whitespace-pre-wrap">
                            {result}
                        </motion.p>
                    )}
                </Card>
            )}
        </div>
    )
}

/* ─────────────────────── CLASSIFICATION STUDIO ─────────────────────── */

function ClassificationStudio({ model, params }: { model: string; params: InferenceParams }) {
    const [text, setText] = useState('')
    const [loading, setLoading] = useState(false)
    const [error, setError] = useState<string | null>(null)
    const [labels, setLabels] = useState<Array<{ label: string; score: number }>>([])
    const abortRef = useRef<AbortController | null>(null)

    const handleCancel = () => { abortRef.current?.abort(); abortRef.current = null; setLoading(false) }

    const handleClassify = async () => {
        if (!text.trim() || loading) return
        setLoading(true); setError(null); setLabels([])
        abortRef.current = new AbortController()

        try {
            const res = await runClassifyInference({
                model,
                prompt: text.trim(),
                ...params,
            }, abortRef.current.signal)

            // Handle various response formats
            if (res.labels && Array.isArray(res.labels)) {
                setLabels(res.labels)
            } else if (res.label) {
                setLabels([{ label: res.label, score: res.confidence ?? 1 }])
            } else {
                // If backend returns raw text, simulate a classification display
                const responseText = getResponseText(res)
                setLabels([{ label: responseText, score: 1 }])
            }
        } catch (err) {
            if (err instanceof DOMException && err.name === 'AbortError') return
            setError(err instanceof Error ? err.message : 'Classification failed')
        } finally {
            abortRef.current = null
            setLoading(false)
        }
    }

    const LABEL_COLORS = [
        'from-rose-500 to-pink-500',
        'from-blue-500 to-indigo-500',
        'from-emerald-500 to-teal-500',
        'from-amber-500 to-orange-500',
        'from-purple-500 to-violet-500',
        'from-cyan-500 to-sky-500',
    ]

    return (
        <div className="space-y-4">
            {/* Text input */}
            <div>
                <label className="block text-sm font-medium text-gray-700 dark:text-gray-300 mb-2">Text to Classify</label>
                <textarea
                    value={text}
                    onChange={(e) => setText(e.target.value)}
                    rows={5}
                    placeholder="Enter text to classify...\n\nExamples:\n• 'I love this product! It's amazing!' → Sentiment\n• 'The server is down and we can't access the database' → Category"
                    className="w-full px-4 py-3 rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 text-sm text-gray-900 dark:text-gray-100 placeholder:text-gray-400 dark:placeholder:text-gray-500 resize-none focus:outline-none focus:ring-2 focus:ring-rose-500 leading-relaxed"
                    onKeyDown={(e) => { if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) { e.preventDefault(); handleClassify() } }}
                />
            </div>

            <div className="flex items-center justify-between">
                <p className="text-xs text-gray-400 dark:text-gray-500">Ctrl+Enter to classify</p>
                <div className="flex items-center gap-2">
                    {loading && (
                        <Button variant="ghost" onClick={handleCancel}>
                            Cancel
                        </Button>
                    )}
                    <Button icon={<Tag className="w-4 h-4" />} onClick={handleClassify} loading={loading} disabled={!text.trim()}>
                        Classify
                    </Button>
                </div>
            </div>

            {/* Results */}
            {error && (
                <div className="flex items-center gap-2 p-3 bg-red-50 dark:bg-red-900/20 rounded-xl border border-red-200/50 dark:border-red-800/30">
                    <AlertTriangle className="w-4 h-4 text-red-500" />
                    <p className="text-sm text-red-600 dark:text-red-400">{error}</p>
                </div>
            )}

            {labels.length > 0 && (
                <Card padding="md" className="bg-rose-50/20 dark:bg-rose-900/10 border-rose-200/30 dark:border-rose-800/30">
                    <label className="text-xs font-medium text-rose-600 dark:text-rose-400 mb-4 block">Classification Results</label>
                    <div className="space-y-3">
                        {labels.map((item, i) => (
                            <motion.div
                                key={i}
                                initial={{ opacity: 0, x: -12 }}
                                animate={{ opacity: 1, x: 0 }}
                                transition={{ delay: i * 0.1 }}
                                className="space-y-1.5"
                            >
                                <div className="flex items-center justify-between">
                                    <span className="text-sm font-semibold text-gray-800 dark:text-gray-200">{item.label}</span>
                                    <span className="text-sm font-mono font-bold text-gray-600 dark:text-gray-400">{(item.score * 100).toFixed(1)}%</span>
                                </div>
                                <div className="w-full h-3 bg-gray-100 dark:bg-gray-700 rounded-full overflow-hidden">
                                    <motion.div
                                        initial={{ width: 0 }}
                                        animate={{ width: `${item.score * 100}%` }}
                                        transition={{ duration: 0.8, ease: 'easeOut', delay: i * 0.1 }}
                                        className={`h-full rounded-full bg-gradient-to-r ${LABEL_COLORS[i % LABEL_COLORS.length]}`}
                                    />
                                </div>
                            </motion.div>
                        ))}
                    </div>
                </Card>
            )}

            {loading && (
                <div className="flex items-center justify-center py-12">
                    <Spinner size="lg" />
                </div>
            )}
        </div>
    )
}

/* ═══════════════════════ MAIN PLAYGROUND PAGE ═══════════════════════ */

export default function Playground() {
    const navigate = useNavigate()
    const [searchParams] = useSearchParams()
    const [activeStudio, setActiveStudio] = useState<StudioType>('llm')
    const [model, setModel] = useState(searchParams.get('model') || '')
    const [params, setParams] = useState<InferenceParams>({
        temperature: 0.7,
        top_p: 0.9,
        max_tokens: 512,
        repetition_penalty: 1.15,
    })

    // ── Credit gate: require positive balance to use Test Studio ──
    const { user } = useAuthStore()
    const userBalance = user?.balance ?? 0
    const hasCredits = userBalance > 0

    const studio = STUDIOS.find((s) => s.key === activeStudio)!

    return (
        <PageShell
            title="AI Testing Studio"
            subtitle="Test your trained models with specialized interfaces for every AI type"
            action={
                <Button variant="ghost" icon={<ArrowLeft className="w-4 h-4" />} onClick={() => navigate('/models')}>
                    Back to Models
                </Button>
            }
        >
            {/* ── Credit paywall banner ── */}
            {!hasCredits && (
                <motion.div
                    initial={{ opacity: 0, y: -8 }}
                    animate={{ opacity: 1, y: 0 }}
                    className="flex items-center justify-between gap-4 px-5 py-4 rounded-xl mb-6 bg-amber-500/10 border border-amber-500/20"
                >
                    <div className="flex items-center gap-3">
                        <AlertTriangle className="w-5 h-5 text-amber-400 flex-shrink-0" />
                        <div>
                            <p className="text-sm font-semibold text-amber-300">Credits Required</p>
                            <p className="text-xs text-gray-400 mt-0.5">
                                Test Studio uses inference credits. Each request costs a small amount based on tokens processed.
                            </p>
                        </div>
                    </div>
                    <Button
                        size="sm"
                        onClick={() => navigate('/billing')}
                        icon={<Sparkles className="w-3.5 h-3.5" />}
                    >
                        Add Credits
                    </Button>
                </motion.div>
            )}
            {/* Studio type selector */}
            <motion.div
                initial={{ opacity: 0, y: -8 }}
                animate={{ opacity: 1, y: 0 }}
                className="flex gap-2 mb-6 overflow-x-auto pb-1"
            >
                {STUDIOS.map((s) => {
                    const active = activeStudio === s.key
                    return (
                        <button
                            key={s.key}
                            onClick={() => setActiveStudio(s.key)}
                            className={`
                flex items-center gap-2 px-4 py-2.5 rounded-xl text-sm font-medium whitespace-nowrap transition-all duration-200
                ${active
                                    ? 'bg-gradient-to-r text-white shadow-lg shadow-current/20 ' + s.gradient
                                    : 'bg-white dark:bg-gray-800 border border-gray-200 dark:border-gray-700 text-gray-600 dark:text-gray-300 hover:border-gray-300 dark:hover:border-gray-600 hover:shadow-sm'
                                }
              `}
                        >
                            <s.icon className="w-4 h-4" />
                            {s.label}
                        </button>
                    )
                })}
            </motion.div>

            {/* Description banner */}
            <motion.div
                key={activeStudio}
                initial={{ opacity: 0, y: 6 }}
                animate={{ opacity: 1, y: 0 }}
                className={`flex items-center gap-3 px-5 py-3 rounded-xl mb-6 ${studio.banner}`}
            >
                <studio.icon className={`w-5 h-5 ${studio.color}`} />
                <p className="text-sm text-gray-700 dark:text-gray-300">{studio.desc}</p>
            </motion.div>

            {/* Main layout */}
            <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
                {/* Studio area */}
                <div className="lg:col-span-2">
                    <Card padding="lg">
                        {/* Gradient line at top */}
                        <div className={`absolute top-0 left-0 right-0 h-[2px] bg-gradient-to-r ${studio.gradient} rounded-t-2xl`} />

                        {/* Model selector */}
                        <div className="mb-6">
                            <label className="block text-xs font-medium text-gray-500 dark:text-gray-400 mb-2">Model</label>
                            <ModelInput value={model} onChange={setModel} />
                        </div>

                        {/* Studio content */}
                        <AnimatePresence mode="wait">
                            <motion.div
                                key={activeStudio}
                                initial={{ opacity: 0, x: 16 }}
                                animate={{ opacity: 1, x: 0 }}
                                exit={{ opacity: 0, x: -16 }}
                                transition={{ duration: 0.2 }}
                            >
                                {activeStudio === 'llm' && <LLMStudio model={model} params={params} />}
                                {activeStudio === 'code' && <CodeStudio model={model} params={params} />}
                                {activeStudio === 'vision' && <VisionStudio model={model} params={params} />}
                                {activeStudio === 'audio' && <AudioStudio model={model} params={params} />}
                                {activeStudio === 'classification' && <ClassificationStudio model={model} params={params} />}
                            </motion.div>
                        </AnimatePresence>
                    </Card>
                </div>

                {/* Right sidebar */}
                <div className="space-y-4">
                    <ParametersSidebar params={params} onChange={setParams} />

                    {/* Quick tips */}
                    <Card padding="md">
                        <h3 className="text-sm font-semibold text-gray-700 dark:text-gray-200 mb-3 flex items-center gap-2">
                            <Sparkles className="w-4 h-4 text-brand-500" />
                            Quick Tips
                        </h3>
                        <ul className="space-y-2 text-xs text-gray-500 dark:text-gray-400">
                            {activeStudio === 'llm' && (
                                <>
                                    <li className="flex items-start gap-2"><span className="text-brand-500 mt-0.5">•</span>Press Enter to send messages</li>
                                    <li className="flex items-start gap-2"><span className="text-brand-500 mt-0.5">•</span>Use System Prompt for context</li>
                                    <li className="flex items-start gap-2"><span className="text-brand-500 mt-0.5">•</span>Lower temperature = more focused</li>
                                </>
                            )}
                            {activeStudio === 'code' && (
                                <>
                                    <li className="flex items-start gap-2"><span className="text-brand-500 mt-0.5">•</span>Use Generate to create code from text</li>
                                    <li className="flex items-start gap-2"><span className="text-brand-500 mt-0.5">•</span>Use Complete to finish partial code</li>
                                    <li className="flex items-start gap-2"><span className="text-brand-500 mt-0.5">•</span>Use Explain to understand code</li>
                                </>
                            )}
                            {activeStudio === 'vision' && (
                                <>
                                    <li className="flex items-start gap-2"><span className="text-brand-500 mt-0.5">•</span>Drag & drop images directly</li>
                                    <li className="flex items-start gap-2"><span className="text-brand-500 mt-0.5">•</span>Add a prompt for specific questions</li>
                                    <li className="flex items-start gap-2"><span className="text-brand-500 mt-0.5">•</span>Supports PNG, JPG, WEBP formats</li>
                                </>
                            )}
                            {activeStudio === 'audio' && (
                                <>
                                    <li className="flex items-start gap-2"><span className="text-brand-500 mt-0.5">•</span>Upload WAV, MP3, OGG, FLAC, M4A</li>
                                    <li className="flex items-start gap-2"><span className="text-brand-500 mt-0.5">•</span>Whisper models work best</li>
                                    <li className="flex items-start gap-2"><span className="text-brand-500 mt-0.5">•</span>Preview audio before transcribing</li>
                                </>
                            )}
                            {activeStudio === 'classification' && (
                                <>
                                    <li className="flex items-start gap-2"><span className="text-brand-500 mt-0.5">•</span>Enter any text for classification</li>
                                    <li className="flex items-start gap-2"><span className="text-brand-500 mt-0.5">•</span>Results show labels + confidence</li>
                                    <li className="flex items-start gap-2"><span className="text-brand-500 mt-0.5">•</span>Ctrl+Enter to classify</li>
                                </>
                            )}
                        </ul>
                    </Card>
                </div>
            </div>
        </PageShell>
    )
}
