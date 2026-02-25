import { api } from './client'

export interface InferenceParams {
    temperature?: number
    top_p?: number
    max_tokens?: number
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

export async function runTextInference(req: TextInferenceRequest): Promise<InferenceResponse> {
    return api.post<InferenceResponse>('/inference', req)
}

export async function runClassifyInference(req: TextInferenceRequest): Promise<InferenceResponse> {
    return api.post<InferenceResponse>('/inference/classify', req)
}

export async function runVisionInference(
    model: string,
    image: File,
    prompt: string,
    params: InferenceParams = {},
): Promise<InferenceResponse> {
    const formData = new FormData()
    formData.append('model', model)
    formData.append('image', image)
    formData.append('prompt', prompt || 'Describe this image in detail')
    if (params.temperature !== undefined) formData.append('temperature', String(params.temperature))
    if (params.top_p !== undefined) formData.append('top_p', String(params.top_p))
    if (params.max_tokens !== undefined) formData.append('max_tokens', String(params.max_tokens))

    return api.upload<InferenceResponse>('/inference/vision', formData)
}

export async function runAudioInference(
    model: string,
    audio: File,
    params: InferenceParams = {},
): Promise<InferenceResponse> {
    const formData = new FormData()
    formData.append('model', model)
    formData.append('audio', audio)
    if (params.temperature !== undefined) formData.append('temperature', String(params.temperature))

    return api.upload<InferenceResponse>('/inference/audio', formData)
}
