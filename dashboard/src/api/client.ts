import { useAuthStore } from '@/store/auth'

const BASE = '/api'

class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message)
    this.name = 'ApiError'
  }
}

// Track consecutive 401s — only logout after multiple failures to avoid
// race conditions where a single stale request triggers premature logout.
let consecutive401s = 0

async function request<T>(path: string, options: RequestInit = {}): Promise<T> {
  const token = useAuthStore.getState().token
  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
    ...(options.headers as Record<string, string>),
  }
  if (token) {
    headers['X-API-Key'] = token
  }

  const res = await fetch(`${BASE}${path}`, { ...options, headers })

  if (!res.ok) {
    if (res.status === 401 && path === '/client/login') {
      // Login failed — don't logout, just throw
      const body = await res.json().catch(() => ({ error: res.statusText }))
      throw new ApiError(res.status, body.error || body.message || 'Invalid credentials')
    }
    if (res.status === 401) {
      consecutive401s++
      // Only logout after 2+ consecutive 401s to handle transient failures
      const store = useAuthStore.getState()
      if (consecutive401s >= 2 && store.token && !window.location.pathname.includes('/login')) {
        consecutive401s = 0
        store.logout()
      }
    }
    const body = await res.json().catch(() => ({ error: res.statusText }))
    throw new ApiError(res.status, body.error || body.message || res.statusText)
  }

  // Reset on any successful request
  consecutive401s = 0

  if (res.status === 204) return undefined as T
  return res.json()
}

async function downloadFile(path: string, fallbackName = 'download') {
  const token = useAuthStore.getState().token
  const headers: Record<string, string> = {}
  if (token) {
    headers['X-API-Key'] = token
  }

  const res = await fetch(`${BASE}${path}`, { headers })

  if (!res.ok) {
    const body = await res.json().catch(() => ({ error: res.statusText }))
    throw new ApiError(res.status, body.error || body.message || res.statusText)
  }

  const blob = await res.blob()

  // Extract filename from Content-Disposition header if available
  const disposition = res.headers.get('Content-Disposition')
  let filename = fallbackName
  if (disposition) {
    const match = disposition.match(/filename[^;=\n]*=(['"]?)([^'"\n]*)\1/)
    if (match?.[2]) filename = match[2]
  }

  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  document.body.appendChild(a)
  a.click()
  a.remove()
  URL.revokeObjectURL(url)
}

export const api = {
  get: <T>(path: string, signal?: AbortSignal) => request<T>(path, { signal }),
  post: <T>(path: string, body?: unknown, signal?: AbortSignal) =>
    request<T>(path, { method: 'POST', body: body ? JSON.stringify(body) : undefined, signal }),
  put: <T>(path: string, body?: unknown) =>
    request<T>(path, { method: 'PUT', body: body ? JSON.stringify(body) : undefined }),
  delete: <T>(path: string) => request<T>(path, { method: 'DELETE' }),
  upload: <T>(path: string, formData: FormData, signal?: AbortSignal) =>
    request<T>(path, {
      method: 'POST',
      body: formData,
      headers: {},  // let browser set Content-Type for multipart
      signal,
    }),
  download: downloadFile,
}

export { ApiError }
