import { useEffect, useRef, useState, useCallback } from 'react'
import { createPortal } from 'react-dom'
import { motion, AnimatePresence } from 'framer-motion'
import { Minus, X, Send, Trash2 } from 'lucide-react'
import { useLocation, useNavigate } from 'react-router-dom'
import { useChatStore } from '@/store/chat'
import { useCreateJob, useEstimateCost, useCancelJob, useDeleteJob } from '@/api/jobs'
import { useImportHFDataset, useImportURLDataset, useSplitDataset, useConvertDataset, useDeleteDataset, useFilterRows, useSearchHFDatasets } from '@/api/datasets'
import { useRegisterModel, usePromoteModel, useDeployModel, useCompareModels } from '@/api/registry'
import { useCreateMonitor, useAcknowledgeAlert } from '@/api/monitoring'
import { useCreateExperiment } from '@/api/experiments'
import { useCreatePipeline, useRunPipeline } from '@/api/pipelines'
import { useSetSpendingLimit } from '@/api/billing'
import { useToast } from '@/hooks/useToast'
import ChatMessage from './ChatMessage'
import ElysiumAIIcon from './ElysiumAIIcon'
import type { ChatAction } from '@/store/chat'

export default function ChatBubble() {
  const isOpen = useChatStore((s) => s.isOpen)
  const isMinimized = useChatStore((s) => s.isMinimized)
  const isLoading = useChatStore((s) => s.isLoading)
  const messages = useChatStore((s) => s.messages)
  const toggleOpen = useChatStore((s) => s.toggleOpen)
  const minimize = useChatStore((s) => s.minimize)
  const close = useChatStore((s) => s.close)
  const sendMessage = useChatStore((s) => s.sendMessage)
  const confirmAction = useChatStore((s) => s.confirmAction)
  const rejectAction = useChatStore((s) => s.rejectAction)
  const setActionResult = useChatStore((s) => s.setActionResult)
  const addAssistantMessage = useChatStore((s) => s.addAssistantMessage)
  const clearHistory = useChatStore((s) => s.clearHistory)

  const [input, setInput] = useState('')
  const messagesEndRef = useRef<HTMLDivElement>(null)
  const textareaRef = useRef<HTMLTextAreaElement>(null)
  const location = useLocation()
  const navigate = useNavigate()
  const { showSuccess, showError } = useToast()

  // Job hooks
  const createJob = useCreateJob()
  const estimateCost = useEstimateCost()
  const cancelJob = useCancelJob()
  const deleteJob = useDeleteJob()

  // Dataset hooks
  const importHFDataset = useImportHFDataset()
  const importURLDataset = useImportURLDataset()
  const splitDataset = useSplitDataset()
  const convertDataset = useConvertDataset()
  const deleteDataset = useDeleteDataset()
  const filterRows = useFilterRows()
  const searchHFDatasets = useSearchHFDatasets()

  // Registry hooks
  const registerModel = useRegisterModel()
  const promoteModel = usePromoteModel()
  const deployModel = useDeployModel()
  const compareModels = useCompareModels()

  // Monitoring hooks
  const createMonitor = useCreateMonitor()
  const acknowledgeAlert = useAcknowledgeAlert()

  // Experiment hooks
  const createExperiment = useCreateExperiment()

  // Pipeline hooks
  const createPipeline = useCreatePipeline()
  const runPipeline = useRunPipeline()

  // Billing hooks
  const setSpendingLimit = useSetSpendingLimit()

  // Auto-scroll to bottom on new messages
  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [messages, isLoading])

  // Focus input when chat opens
  useEffect(() => {
    if (isOpen && !isMinimized) {
      setTimeout(() => textareaRef.current?.focus(), 100)
    }
  }, [isOpen, isMinimized])

  // Escape key to close
  useEffect(() => {
    if (!isOpen || isMinimized) return
    const handleKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') close()
    }
    window.addEventListener('keydown', handleKey)
    return () => window.removeEventListener('keydown', handleKey)
  }, [isOpen, isMinimized, close])

  const handleSend = useCallback(() => {
    const text = input.trim()
    if (!text || isLoading) return
    setInput('')
    sendMessage(text, location.pathname)
    // Reset textarea height
    if (textareaRef.current) textareaRef.current.style.height = 'auto'
  }, [input, isLoading, sendMessage, location.pathname])

  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault()
      handleSend()
    }
  }

  const handleTextareaChange = (e: React.ChangeEvent<HTMLTextAreaElement>) => {
    setInput(e.target.value)
    // Auto-resize
    const ta = e.target
    ta.style.height = 'auto'
    ta.style.height = Math.min(ta.scrollHeight, 120) + 'px'
  }

  const findActionById = useCallback((actionId: string): ChatAction | undefined => {
    for (const m of messages) {
      if (m.action?.id === actionId) return m.action
      if (m.actions) {
        const found = m.actions.find((a) => a.id === actionId)
        if (found) return found
      }
    }
    return undefined
  }, [messages])

  const handleConfirm = useCallback(async (actionId: string) => {
    const action = findActionById(actionId)
    if (!action) return

    confirmAction(actionId)

    try {
      switch (action.type) {
        case 'create_job': {
          const p = action.params as Record<string, unknown>
          await createJob.mutateAsync({
            model_id: p.model_id as string,
            dataset: p.dataset as string,
            training_method: p.training_method as string | undefined,
            epochs: p.epochs as number | undefined,
            batch_size: p.batch_size as number | undefined,
            learning_rate: p.learning_rate as number | undefined,
            lora_r: p.lora_r as number | undefined,
            lora_alpha: p.lora_alpha as number | undefined,
            lora_dropout: p.lora_dropout as number | undefined,
            scheduler: p.scheduler as string | undefined,
            max_steps: p.max_steps as number | undefined,
            model_type: p.model_type as string | undefined,
            optimizer: p.optimizer as string | undefined,
            precision: p.precision as string | undefined,
            quantization: p.quantization as string | undefined,
            gradient_accumulation: p.gradient_accumulation as number | undefined,
            max_seq_length: p.max_seq_length as number | undefined,
            warmup_steps: p.warmup_steps as number | undefined,
            gradient_clipping: p.gradient_clipping as number | undefined,
            seed: p.seed as number | undefined,
            weight_decay: p.weight_decay as number | undefined,
            dpo_beta: p.dpo_beta as number | undefined,
            max_prompt_length: p.max_prompt_length as number | undefined,
            privacy_level: p.privacy_level as string | undefined,
            hf_dataset_id: p.hf_dataset_id as string | undefined,
            hf_dataset_config: p.hf_dataset_config as string | undefined,
            preset: p.preset as string | undefined,
          })
          setActionResult(actionId, 'done')
          showSuccess('Job created successfully!')
          break
        }
        case 'estimate_cost': {
          const p = action.params as Record<string, unknown>
          const estimate = await estimateCost.mutateAsync({
            model_id: p.model_id as string,
            dataset: p.dataset as string,
            epochs: p.epochs as number | undefined,
            batch_size: p.batch_size as number | undefined,
            training_method: p.training_method as string | undefined,
          })
          setActionResult(actionId, 'done')
          showSuccess(`Estimated cost: $${estimate.estimated_cost.toFixed(2)} (${estimate.estimated_time})`)
          break
        }
        case 'cancel_job': {
          await cancelJob.mutateAsync(action.params.job_id as string)
          setActionResult(actionId, 'done')
          showSuccess('Job cancelled')
          break
        }
        case 'delete_job': {
          await deleteJob.mutateAsync(action.params.job_id as string)
          setActionResult(actionId, 'done')
          showSuccess('Job deleted')
          break
        }
        case 'import_hf_dataset': {
          const p = action.params as Record<string, unknown>
          const res = await importHFDataset.mutateAsync({
            dataset_id: p.dataset_id as string,
            split: p.split as string | undefined,
            subset: p.subset as string | undefined,
          })
          setActionResult(actionId, 'done')
          showSuccess(`Imported ${res.filename} (${res.rows} rows)`)
          break
        }
        case 'import_url_dataset': {
          const p = action.params as Record<string, unknown>
          const res = await importURLDataset.mutateAsync({
            url: p.url as string,
            filename: p.filename as string | undefined,
          })
          setActionResult(actionId, 'done')
          showSuccess(`Imported ${res.filename}`)
          break
        }
        case 'split_dataset': {
          const p = action.params as Record<string, unknown>
          const res = await splitDataset.mutateAsync({
            filename: p.filename as string,
            train_ratio: p.train_ratio as number | undefined,
            val_ratio: p.val_ratio as number | undefined,
            test_ratio: p.test_ratio as number | undefined,
            seed: p.seed as number | undefined,
          })
          setActionResult(actionId, 'done')
          showSuccess(`Split into ${res.splits.length} files`)
          break
        }
        case 'convert_dataset': {
          const p = action.params as Record<string, unknown>
          const res = await convertDataset.mutateAsync({
            filename: p.filename as string,
            target_format: p.target_format as string,
          })
          setActionResult(actionId, 'done')
          showSuccess(`Converted to ${res.new_filename}`)
          break
        }
        case 'delete_dataset': {
          await deleteDataset.mutateAsync(action.params.filename as string)
          setActionResult(actionId, 'done')
          showSuccess('Dataset deleted')
          break
        }
        case 'filter_dataset': {
          const p = action.params as Record<string, unknown>
          const res = await filterRows.mutateAsync({
            filename: p.filename as string,
            column: p.column as string,
            operator: p.operator as string,
            value: p.value as string,
            save_as: p.save_as as string,
          })
          setActionResult(actionId, 'done')
          showSuccess(`Filtered to ${res.rows} rows → ${res.new_filename}`)
          break
        }
        case 'register_model': {
          const p = action.params as Record<string, unknown>
          const res = await registerModel.mutateAsync({
            name: p.name as string,
            description: p.description as string | undefined,
            job_id: p.job_id as string | undefined,
            metrics: p.metrics as Record<string, number> | undefined,
            tags: p.tags as string[] | undefined,
            config: p.config as Record<string, unknown> | undefined,
          })
          setActionResult(actionId, 'done')
          showSuccess(`Model registered (id: ${res.id}, v${res.version})`)
          break
        }
        case 'promote_model': {
          const p = action.params as Record<string, unknown>
          await promoteModel.mutateAsync({
            id: p.id as number,
            stage: p.stage as string,
          })
          setActionResult(actionId, 'done')
          showSuccess(`Model promoted to ${p.stage}`)
          break
        }
        case 'deploy_model': {
          const p = action.params as Record<string, unknown>
          await deployModel.mutateAsync({
            id: p.id as number,
            endpoint_name: p.endpoint_name as string | undefined,
            instance_type: p.instance_type as string | undefined,
            min_instances: p.min_instances as number | undefined,
            max_instances: p.max_instances as number | undefined,
            auto_scaling: p.auto_scaling as boolean | undefined,
          })
          setActionResult(actionId, 'done')
          showSuccess('Model deployed successfully!')
          break
        }
        case 'compare_models': {
          await compareModels.mutateAsync(action.params.model_ids as number[])
          setActionResult(actionId, 'done')
          showSuccess('Model comparison ready')
          navigate('/models')
          break
        }
        case 'create_monitor': {
          const p = action.params as Record<string, unknown>
          await createMonitor.mutateAsync({
            model_id: p.model_id as number,
            baseline: p.baseline as Record<string, unknown> | undefined,
            alert_threshold: p.alert_threshold as number | undefined,
            check_interval: p.check_interval as number | undefined,
          })
          setActionResult(actionId, 'done')
          showSuccess('Monitor created')
          break
        }
        case 'acknowledge_alert': {
          await acknowledgeAlert.mutateAsync(action.params.alert_id as number)
          setActionResult(actionId, 'done')
          showSuccess('Alert acknowledged')
          break
        }
        case 'create_experiment': {
          const p = action.params as Record<string, unknown>
          const res = await createExperiment.mutateAsync({
            name: p.name as string,
            description: p.description as string | undefined,
            tags: p.tags as string[] | undefined,
            config: p.config as Record<string, unknown> | undefined,
            job_id: p.job_id as string | undefined,
          })
          setActionResult(actionId, 'done')
          showSuccess(`Experiment created (id: ${res.id})`)
          break
        }
        case 'create_pipeline': {
          const p = action.params as Record<string, unknown>
          const res = await createPipeline.mutateAsync({
            name: p.name as string,
            description: p.description as string | undefined,
            template: p.template as string | undefined,
            steps: p.steps as Array<{ id: string; type: string; label: string; config?: Record<string, unknown> }> | undefined,
            schedule: p.schedule as string | undefined,
          })
          setActionResult(actionId, 'done')
          showSuccess(`Pipeline created (id: ${res.id})`)
          break
        }
        case 'run_pipeline': {
          const res = await runPipeline.mutateAsync(action.params.id as number)
          setActionResult(actionId, 'done')
          showSuccess(`Pipeline run started (run: ${res.run_id})`)
          break
        }
        case 'search_hf_datasets': {
          const res = await searchHFDatasets.mutateAsync({
            query: action.params.query as string,
            limit: (action.params.limit as number) || 8,
          })
          setActionResult(actionId, 'done')
          if (res.results.length === 0) {
            const altSearches = [
              { type: 'search_hf_datasets' as const, label: 'Search "conversational"', description: 'Search for conversational/dialogue datasets', params: { query: 'conversational', limit: 8 } },
              { type: 'search_hf_datasets' as const, label: 'Search "customer support"', description: 'Search for customer support chat datasets', params: { query: 'customer support dialogue', limit: 8 } },
              { type: 'search_hf_datasets' as const, label: 'Search "instruction"', description: 'Search for instruction-following datasets', params: { query: 'instruction tuning chat', limit: 8 } },
            ]
            addAssistantMessage(
              `No datasets found for "${res.query}". HuggingFace works better with ML terminology. Try one of these broader searches, or upload your own dataset:`,
              altSearches,
            )
          } else {
            const fallbackNote = res.fallback_query
              ? `\n\n*(Original search "${res.query}" had no results — showing results for "${res.fallback_query}")*`
              : ''
            const lines = res.results.map((d, i) =>
              `**${i + 1}. ${d.id}** — ${d.description || 'No description'} (${d.downloads.toLocaleString()} downloads)`
            )
            const importActions = res.results.slice(0, 5).map((d) => ({
              type: 'import_hf_dataset' as const,
              label: `Import ${d.id.split('/').pop()}`,
              description: `Import ${d.id} from HuggingFace`,
              params: { dataset_id: d.id },
            }))
            addAssistantMessage(
              `Found ${res.results.length} datasets for "${res.fallback_query || res.query}":\n\n${lines.join('\n')}${fallbackNote}\n\nClick an import button below, or ask me to search for something more specific.`,
              importActions,
            )
          }
          break
        }
        case 'navigate': {
          const path = action.params.path as string
          if (path) navigate(path)
          setActionResult(actionId, 'done')
          break
        }
        case 'set_spending_limit': {
          await setSpendingLimit.mutateAsync({
            limit: action.params.limit as number | null,
          })
          setActionResult(actionId, 'done')
          showSuccess(action.params.limit != null ? `Spending limit set to $${action.params.limit}` : 'Spending limit removed')
          break
        }
        default:
          setActionResult(actionId, 'failed')
      }
    } catch (err) {
      setActionResult(actionId, 'failed')
      showError(err instanceof Error ? err.message : 'Action failed')
    }
  }, [
    findActionById, confirmAction, setActionResult, addAssistantMessage, navigate, showSuccess, showError,
    createJob, estimateCost, cancelJob, deleteJob,
    importHFDataset, importURLDataset, splitDataset, convertDataset, deleteDataset, filterRows, searchHFDatasets,
    registerModel, promoteModel, deployModel, compareModels,
    createMonitor, acknowledgeAlert,
    createExperiment,
    createPipeline, runPipeline,
    setSpendingLimit,
  ])

  const handleReject = useCallback((actionId: string) => {
    rejectAction(actionId)
  }, [rejectAction])

  // Pulse when minimized and there are unread messages
  const showPulse = isMinimized && messages.length > 0 && messages[messages.length - 1]?.role === 'assistant'

  return createPortal(
    <div className="fixed bottom-0 right-0 z-[60] pointer-events-none">
      {/* Chat window */}
      <AnimatePresence>
        {isOpen && !isMinimized && (
          <motion.div
            initial={{ opacity: 0, y: 20, scale: 0.95 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, y: 20, scale: 0.95 }}
            transition={{ duration: 0.2 }}
            className="pointer-events-auto fixed bottom-24 right-6 w-[400px] h-[560px] max-sm:right-2 max-sm:left-2 max-sm:bottom-20 max-sm:w-auto max-sm:h-[calc(100vh-6rem)] bg-white dark:bg-gray-800 rounded-2xl shadow-elevated flex flex-col overflow-hidden border border-gray-200/50 dark:border-gray-700/50"
          >
            {/* Header */}
            <div className="shrink-0 bg-gradient-to-r from-brand-500 to-brand-600 px-4 py-3 flex items-center justify-between">
              <div className="flex items-center gap-2">
                <ElysiumAIIcon size={18} className="text-white/80" />
                <span className="text-sm font-semibold text-white">Elysium AI</span>
              </div>
              <div className="flex items-center gap-1">
                <button
                  onClick={() => clearHistory()}
                  className="p-1.5 rounded-lg text-white/70 hover:text-white hover:bg-white/10 transition-colors"
                  title="Clear history"
                >
                  <Trash2 className="w-3.5 h-3.5" />
                </button>
                <button
                  onClick={minimize}
                  className="p-1.5 rounded-lg text-white/70 hover:text-white hover:bg-white/10 transition-colors"
                  title="Minimize"
                >
                  <Minus className="w-4 h-4" />
                </button>
                <button
                  onClick={close}
                  className="p-1.5 rounded-lg text-white/70 hover:text-white hover:bg-white/10 transition-colors"
                  title="Close"
                >
                  <X className="w-4 h-4" />
                </button>
              </div>
            </div>

            {/* Messages area */}
            <div className="flex-1 overflow-y-auto p-4 space-y-3">
              {messages.length === 0 && (
                <div className="text-center text-sm text-gray-400 dark:text-gray-500 mt-8">
                  <ElysiumAIIcon size={32} className="mx-auto mb-3 text-brand-300" />
                  <p className="font-medium text-gray-600 dark:text-gray-300">Hi! I'm Elysium AI</p>
                  <p className="mt-1">Ask me about training models, managing jobs, or navigating the platform.</p>
                </div>
              )}

              {messages.map((msg) => (
                <ChatMessage
                  key={msg.id}
                  message={msg}
                  onConfirm={handleConfirm}
                  onReject={handleReject}
                />
              ))}

              {/* Loading indicator */}
              {isLoading && (
                <div className="flex justify-start">
                  <div className="bg-gray-100 dark:bg-gray-700 rounded-2xl rounded-bl-sm px-4 py-3 flex gap-1.5">
                    <span className="w-1.5 h-1.5 rounded-full bg-gray-400 animate-bounce" style={{ animationDelay: '0ms' }} />
                    <span className="w-1.5 h-1.5 rounded-full bg-gray-400 animate-bounce" style={{ animationDelay: '150ms' }} />
                    <span className="w-1.5 h-1.5 rounded-full bg-gray-400 animate-bounce" style={{ animationDelay: '300ms' }} />
                  </div>
                </div>
              )}

              <div ref={messagesEndRef} />
            </div>

            {/* Input bar */}
            <div className="shrink-0 border-t border-gray-100 dark:border-gray-700 p-3">
              <div className="flex items-end gap-2">
                <textarea
                  ref={textareaRef}
                  value={input}
                  onChange={handleTextareaChange}
                  onKeyDown={handleKeyDown}
                  placeholder="Ask me anything..."
                  rows={1}
                  className="flex-1 resize-none rounded-xl border border-gray-200 dark:border-gray-600 bg-gray-50 dark:bg-gray-700 px-3 py-2 text-sm text-gray-900 dark:text-gray-100 placeholder-gray-400 dark:placeholder-gray-500 focus:outline-none focus:ring-2 focus:ring-brand-500/40 focus:border-brand-400 transition-colors"
                  maxLength={2000}
                />
                <button
                  onClick={handleSend}
                  disabled={!input.trim() || isLoading}
                  className="p-2.5 rounded-xl bg-brand-500 text-white hover:bg-brand-600 disabled:opacity-40 disabled:cursor-not-allowed transition-colors shrink-0"
                >
                  <Send className="w-4 h-4" />
                </button>
              </div>
            </div>
          </motion.div>
        )}
      </AnimatePresence>

      {/* Floating bubble */}
      <button
        onClick={toggleOpen}
        className={`pointer-events-auto fixed bottom-6 right-6 w-14 h-14 rounded-full bg-gradient-to-br from-brand-500 to-brand-600 text-white shadow-lg hover:shadow-xl hover:scale-105 transition-all flex items-center justify-center ${
          showPulse ? 'animate-pulse' : ''
        }`}
        aria-label="Open AI assistant"
      >
        <ElysiumAIIcon size={24} className="text-white" />
      </button>
    </div>,
    document.body,
  )
}
