import { api } from './client'
import { useAuthStore } from '@/store/auth'

export interface InferenceParams {
    temperature?: number
    top_p?: number
    max_tokens?: number
    repetition_penalty?: number
}

export interface TextInferenceRequest extends InferenceParams {
    model: string
    job_id?: string
    prompt: string
    system_prompt?: string
}

export interface InferenceResponse {
    response?: string
    text?: string
    output?: string
    label?: string
    labels?: Array<{ label: string; score: number }>
    transcription?: string
    confidence?: number
    type?: string
    note?: string
    model_used?: string
    error?: string
}

/* ── Streaming Inference (SSE) ───────────────────────────────────── */

export interface StreamingInferenceRequest {
    model: string
    messages: Array<{ role: string; content: string }>
    max_tokens?: number
    temperature?: number
    top_p?: number
    stream: true
}

/**
 * Run streaming inference via the mesh gateway (/v1/chat/completions).
 * Calls onChunk(text) for each token as it arrives.
 * Returns the full accumulated text when done.
 */
export async function runStreamingInference(
    req: StreamingInferenceRequest,
    onChunk: (text: string) => void,
    signal?: AbortSignal,
): Promise<string> {
    const token = useAuthStore.getState().token
    const headers: Record<string, string> = { 'Content-Type': 'application/json' }
    if (token) headers['X-API-Key'] = token

    const res = await fetch('/v1/chat/completions', {
        method: 'POST',
        headers,
        body: JSON.stringify(req),
        signal,
    })

    if (!res.ok) {
        const body = await res.json().catch(() => ({ error: res.statusText }))
        throw new Error(body.error || `HTTP ${res.status}`)
    }

    const reader = res.body?.getReader()
    if (!reader) throw new Error('ReadableStream not supported')

    const decoder = new TextDecoder()
    let accumulated = ''
    let buffer = ''

    while (true) {
        const { done, value } = await reader.read()
        if (done) break

        buffer += decoder.decode(value, { stream: true })
        const lines = buffer.split('\n')
        buffer = lines.pop() || ''

        for (const line of lines) {
            const trimmed = line.trim()
            if (!trimmed || !trimmed.startsWith('data: ')) continue
            const data = trimmed.slice(6)
            if (data === '[DONE]') break

            try {
                const parsed = JSON.parse(data)
                const content = parsed.choices?.[0]?.delta?.content
                if (content) {
                    accumulated += content
                    onChunk(content)
                }
            } catch {
                // skip malformed chunks
            }
        }
    }

    return accumulated
}

export async function runTextInference(req: TextInferenceRequest, signal?: AbortSignal): Promise<InferenceResponse> {
    return api.post<InferenceResponse>('/inference', req, signal)
}

export async function runClassifyInference(req: TextInferenceRequest, signal?: AbortSignal): Promise<InferenceResponse> {
    return api.post<InferenceResponse>('/inference/classify', req, signal)
}

export async function runVisionInference(
    model: string,
    image: File,
    prompt: string,
    params: InferenceParams = {},
    signal?: AbortSignal,
): Promise<InferenceResponse> {
    const formData = new FormData()
    formData.append('model', model)
    formData.append('image', image)
    formData.append('prompt', prompt || 'Describe this image in detail')
    if (params.temperature !== undefined) formData.append('temperature', String(params.temperature))
    if (params.top_p !== undefined) formData.append('top_p', String(params.top_p))
    if (params.max_tokens !== undefined) formData.append('max_tokens', String(params.max_tokens))

    return api.upload<InferenceResponse>('/inference/vision', formData, signal)
}

export async function runAudioInference(
    model: string,
    audio: File,
    params: InferenceParams = {},
    signal?: AbortSignal,
): Promise<InferenceResponse> {
    const formData = new FormData()
    formData.append('model', model)
    formData.append('audio', audio)
    if (params.temperature !== undefined) formData.append('temperature', String(params.temperature))

    return api.upload<InferenceResponse>('/inference/audio', formData, signal)
}
