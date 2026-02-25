import { create } from 'zustand'
import { api } from '@/api/client'

export type ActionType =
  | 'create_job'
  | 'estimate_cost'
  | 'cancel_job'
  | 'delete_job'
  | 'import_hf_dataset'
  | 'import_url_dataset'
  | 'split_dataset'
  | 'convert_dataset'
  | 'delete_dataset'
  | 'filter_dataset'
  | 'register_model'
  | 'promote_model'
  | 'deploy_model'
  | 'compare_models'
  | 'create_monitor'
  | 'acknowledge_alert'
  | 'create_experiment'
  | 'create_pipeline'
  | 'run_pipeline'
  | 'search_hf_datasets'
  | 'navigate'
  | 'set_spending_limit'

export type ActionStatus = 'pending' | 'executing' | 'done' | 'declined' | 'failed'

export interface ChatAction {
  id: string
  type: ActionType
  label: string
  description: string
  params: Record<string, unknown>
  status: ActionStatus
}

export interface ChatMessage {
  id: string
  role: 'user' | 'assistant'
  content: string
  action?: ChatAction
  actions?: ChatAction[]
  timestamp: number
}

interface ChatState {
  messages: ChatMessage[]
  isOpen: boolean
  isMinimized: boolean
  isLoading: boolean
  toggleOpen: () => void
  minimize: () => void
  restore: () => void
  close: () => void
  sendMessage: (text: string, currentPage: string) => Promise<void>
  confirmAction: (id: string) => void
  rejectAction: (id: string) => void
  setActionResult: (id: string, status: 'done' | 'failed') => void
  addAssistantMessage: (content: string, actions?: Array<{ type: ActionType; label: string; description: string; params: Record<string, unknown> }>) => void
  clearHistory: () => void
}

const MAX_MESSAGES = 50

function getStorageKey(): string {
  try {
    const raw = localStorage.getItem('elysium-auth')
    if (raw) {
      const parsed = JSON.parse(raw)
      const uid = parsed?.state?.user?.wallet_id
      if (uid) return `elysium-chat:${uid}`
    }
  } catch { /* ignore */ }
  return 'elysium-chat'
}

function resetStalActions(m: ChatMessage): ChatMessage {
  const resetAction = (a: ChatAction): ChatAction =>
    a.status === 'pending' || a.status === 'executing'
      ? { ...a, status: 'declined' as ActionStatus }
      : a
  return {
    ...m,
    ...(m.action && (m.action.status === 'pending' || m.action.status === 'executing')
      ? { action: resetAction(m.action) }
      : {}),
    ...(m.actions
      ? { actions: m.actions.map(resetAction) }
      : {}),
  }
}

function loadMessages(): ChatMessage[] {
  try {
    const raw = localStorage.getItem(getStorageKey())
    if (raw) {
      const msgs = JSON.parse(raw) as ChatMessage[]
      return msgs.map(resetStalActions)
    }
  } catch { /* ignore */ }
  return []
}

function saveMessages(messages: ChatMessage[]) {
  try {
    localStorage.setItem(getStorageKey(), JSON.stringify(messages.slice(-MAX_MESSAGES)))
  } catch { /* ignore */ }
}

function updateActionInMessage(m: ChatMessage, actionId: string, patch: Partial<ChatAction>): ChatMessage {
  if (m.action?.id === actionId) {
    return { ...m, action: { ...m.action, ...patch } as ChatAction }
  }
  if (m.actions) {
    const idx = m.actions.findIndex((a) => a.id === actionId)
    if (idx !== -1) {
      const updated = [...m.actions]
      updated[idx] = { ...updated[idx], ...patch } as ChatAction
      return { ...m, actions: updated }
    }
  }
  return m
}

export const useChatStore = create<ChatState>((set, get) => ({
  messages: loadMessages(),
  isOpen: false,
  isMinimized: false,
  isLoading: false,

  toggleOpen: () =>
    set((s) => {
      if (s.isMinimized) return { isMinimized: false, isOpen: true }
      return { isOpen: !s.isOpen }
    }),

  minimize: () => set({ isMinimized: true }),
  restore: () => set({ isMinimized: false, isOpen: true }),
  close: () => set({ isOpen: false, isMinimized: false }),

  sendMessage: async (text: string, currentPage: string) => {
    const userMsg: ChatMessage = {
      id: `${Date.now()}-u`,
      role: 'user',
      content: text,
      timestamp: Date.now(),
    }

    const history = get().messages.map((m) => ({
      role: m.role,
      content: m.content,
    }))

    set((s) => {
      const msgs = [...s.messages, userMsg].slice(-MAX_MESSAGES)
      saveMessages(msgs)
      return { messages: msgs, isLoading: true }
    })

    try {
      const res = await api.post<{
        text: string
        action?: { type: ActionType; label: string; description: string; params: Record<string, unknown> }
        actions?: Array<{ type: ActionType; label: string; description: string; params: Record<string, unknown> }>
      }>(
        '/client/ai-chat',
        { message: text, history, context: { current_page: currentPage } },
      )

      const assistantMsg: ChatMessage = {
        id: `${Date.now()}-a`,
        role: 'assistant',
        content: res.text,
        timestamp: Date.now(),
      }

      // Multi-action support
      if (res.actions && res.actions.length > 0) {
        assistantMsg.actions = res.actions.map((a, i) => ({
          id: `${Date.now()}-act-${i}`,
          type: a.type,
          label: a.label,
          description: a.description,
          params: a.params,
          status: 'pending' as ActionStatus,
        }))
        // Backward compat: also set single action to first
        assistantMsg.action = assistantMsg.actions[0]
      } else if (res.action) {
        const singleAction: ChatAction = {
          id: `${Date.now()}-act`,
          type: res.action.type,
          label: res.action.label,
          description: res.action.description,
          params: res.action.params,
          status: 'pending',
        }
        assistantMsg.action = singleAction
        assistantMsg.actions = [singleAction]
      }

      set((s) => {
        const msgs = [...s.messages, assistantMsg].slice(-MAX_MESSAGES)
        saveMessages(msgs)
        return { messages: msgs, isLoading: false }
      })
    } catch (err) {
      const errorMsg: ChatMessage = {
        id: `${Date.now()}-e`,
        role: 'assistant',
        content: err instanceof Error ? err.message : 'Something went wrong. Please try again.',
        timestamp: Date.now(),
      }

      set((s) => {
        const msgs = [...s.messages, errorMsg].slice(-MAX_MESSAGES)
        saveMessages(msgs)
        return { messages: msgs, isLoading: false }
      })
    }
  },

  confirmAction: (id: string) =>
    set((s) => {
      const msgs = s.messages.map((m) => updateActionInMessage(m, id, { status: 'executing' as ActionStatus }))
      saveMessages(msgs)
      return { messages: msgs }
    }),

  rejectAction: (id: string) =>
    set((s) => {
      const msgs = s.messages.map((m) => updateActionInMessage(m, id, { status: 'declined' as ActionStatus }))
      saveMessages(msgs)
      return { messages: msgs }
    }),

  setActionResult: (id: string, status: 'done' | 'failed') =>
    set((s) => {
      const msgs = s.messages.map((m) => updateActionInMessage(m, id, { status }))
      saveMessages(msgs)
      return { messages: msgs }
    }),

  addAssistantMessage: (content, actions) =>
    set((s) => {
      const msg: ChatMessage = {
        id: `${Date.now()}-inject`,
        role: 'assistant',
        content,
        timestamp: Date.now(),
      }
      if (actions && actions.length > 0) {
        msg.actions = actions.map((a, i) => ({
          id: `${Date.now()}-injact-${i}`,
          type: a.type,
          label: a.label,
          description: a.description,
          params: a.params,
          status: 'pending' as ActionStatus,
        }))
        msg.action = msg.actions[0]
      }
      const msgs = [...s.messages, msg].slice(-MAX_MESSAGES)
      saveMessages(msgs)
      return { messages: msgs }
    }),

  clearHistory: () => {
    set({ messages: [] })
    try { localStorage.removeItem(getStorageKey()) } catch { /* ignore */ }
  },
}))
