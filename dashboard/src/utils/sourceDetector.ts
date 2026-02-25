/**
 * Auto-detect source type from a URL or identifier string.
 * Used by both Dataset Import and Model Import modals.
 */

export interface DetectedSource {
  source:
    | 'huggingface'
    | 's3'
    | 'azure'
    | 'gcs'
    | 'github'
    | 'kaggle'
    | 'url'
    | 'hf-id'
    | 'local'
    | 'invalid'
  label: string
  icon: string
  color: string
  extractedId?: string
  error?: string
}

const HF_DATASET_URL_RE = /^https?:\/\/huggingface\.co\/datasets\/([^/]+\/[^/]+)/
const HF_MODEL_URL_RE = /^https?:\/\/huggingface\.co\/([^/]+\/[^/]+)/
const S3_PROTO_RE = /^s3:\/\/([^/]+)\/(.*)/
const S3_HTTPS_RE = /^https?:\/\/([^.]+)\.s3[.-][\w-]*\.amazonaws\.com\/(.*)/
const AZURE_HTTPS_RE = /^https?:\/\/([^.]+)\.blob\.core\.windows\.net\/(.*)/
const AZURE_PROTO_RE = /^wasbs?:\/\/(.*)/
const GCS_PROTO_RE = /^gs:\/\/([^/]+)\/(.*)/
const GCS_HTTPS_RE = /^https?:\/\/storage\.googleapis\.com\/([^/]+)\/(.*)/
const GITHUB_RE = /^https?:\/\/github\.com\/([^/]+\/[^/]+)\/(blob|raw)\/(.+)/
const KAGGLE_RE = /^https?:\/\/(?:www\.)?kaggle\.com\/datasets\/([^/]+\/[^/]+)/
const HF_ID_RE = /^[a-zA-Z0-9_-]+\/[a-zA-Z0-9._-]+$/
const DATA_EXT_RE = /\.(csv|json|jsonl|parquet|tsv|txt|zip|tar\.gz|gz)(\?.*)?$/i
const MODEL_EXT_RE = /\.(safetensors|bin|gguf|onnx|pt|pth)(\?.*)?$/i
const LOCAL_PATH_RE = /^([A-Z]:\\|\/|~\/|\.\/|\.\.\/)/

export function detectSource(
  input: string,
  mode: 'dataset' | 'model' = 'dataset',
): DetectedSource {
  const trimmed = input.trim()
  if (!trimmed) {
    return { source: 'invalid', label: 'Empty', icon: '', color: '', error: 'Enter a URL or identifier' }
  }

  // HuggingFace dataset URL
  const hfDatasetMatch = trimmed.match(HF_DATASET_URL_RE)
  if (hfDatasetMatch) {
    return {
      source: 'huggingface',
      label: 'HuggingFace Dataset',
      icon: '🤗',
      color: 'amber',
      extractedId: hfDatasetMatch[1],
    }
  }

  // HuggingFace model URL
  const hfModelMatch = trimmed.match(HF_MODEL_URL_RE)
  if (hfModelMatch && !trimmed.includes('/datasets/')) {
    return {
      source: 'huggingface',
      label: 'HuggingFace Model',
      icon: '🤗',
      color: 'amber',
      extractedId: hfModelMatch[1],
    }
  }

  // S3 protocol
  const s3Proto = trimmed.match(S3_PROTO_RE)
  if (s3Proto) {
    return { source: 's3', label: 'Amazon S3', icon: '☁️', color: 'orange', extractedId: `${s3Proto[1]}/${s3Proto[2]}` }
  }

  // S3 HTTPS
  const s3Https = trimmed.match(S3_HTTPS_RE)
  if (s3Https) {
    return { source: 's3', label: 'Amazon S3', icon: '☁️', color: 'orange', extractedId: `${s3Https[1]}/${s3Https[2]}` }
  }

  // Azure Blob
  const azureHttps = trimmed.match(AZURE_HTTPS_RE)
  if (azureHttps) {
    return { source: 'azure', label: 'Azure Blob', icon: '☁️', color: 'blue', extractedId: `${azureHttps[1]}/${azureHttps[2]}` }
  }
  if (AZURE_PROTO_RE.test(trimmed)) {
    return { source: 'azure', label: 'Azure Blob', icon: '☁️', color: 'blue' }
  }

  // GCS protocol
  const gcsPro = trimmed.match(GCS_PROTO_RE)
  if (gcsPro) {
    return { source: 'gcs', label: 'Google Cloud Storage', icon: '☁️', color: 'green', extractedId: `${gcsPro[1]}/${gcsPro[2]}` }
  }

  // GCS HTTPS
  const gcsHttps = trimmed.match(GCS_HTTPS_RE)
  if (gcsHttps) {
    return { source: 'gcs', label: 'Google Cloud Storage', icon: '☁️', color: 'green', extractedId: `${gcsHttps[1]}/${gcsHttps[2]}` }
  }

  // GitHub
  const ghMatch = trimmed.match(GITHUB_RE)
  if (ghMatch) {
    return { source: 'github', label: 'GitHub', icon: '🐙', color: 'gray' }
  }

  // Kaggle
  const kaggleMatch = trimmed.match(KAGGLE_RE)
  if (kaggleMatch) {
    return { source: 'kaggle', label: 'Kaggle', icon: '📊', color: 'purple', extractedId: kaggleMatch[1] }
  }

  // Direct URL with recognizable file extension
  if (/^https?:\/\//i.test(trimmed)) {
    const extRe = mode === 'model' ? MODEL_EXT_RE : DATA_EXT_RE
    if (extRe.test(trimmed)) {
      return { source: 'url', label: 'Direct URL', icon: '🔗', color: 'sky' }
    }
    // Still a valid URL, just no recognized extension
    return { source: 'url', label: 'URL', icon: '🔗', color: 'sky' }
  }

  // Local path
  if (LOCAL_PATH_RE.test(trimmed)) {
    return { source: 'local', label: 'Local Path', icon: '📂', color: 'gray' }
  }

  // HuggingFace identifier pattern (org/name)
  if (HF_ID_RE.test(trimmed)) {
    return {
      source: 'hf-id',
      label: mode === 'model' ? 'HuggingFace Model' : 'HuggingFace Dataset',
      icon: '🤗',
      color: 'amber',
      extractedId: trimmed,
    }
  }

  return { source: 'invalid', label: 'Unknown', icon: '', color: '', error: 'Could not detect source. Paste a URL or HuggingFace identifier (org/name).' }
}

// Model families supported by the els training library
export const SUPPORTED_MODEL_FAMILIES = [
  'llama', 'mistral', 'mixtral', 'phi', 'qwen', 'qwen2', 'gemma', 'gemma2',
  'falcon', 'yi', 'deepseek', 'deepseek-v2', 'mpt', 'bloom', 'opt',
  'codellama', 'starcoder', 'starcoder2', 'wizardlm', 'vicuna', 'zephyr',
  'solar', 'orca', 'neural-chat', 'openchat', 'tinyllama', 'stablelm',
  'pythia', 'cerebras', 'redpajama', 'internlm', 'baichuan', 'chatglm',
  'command-r', 'dbrx', 'olmo', 'arctic',
] as const

export type ModelFamily = (typeof SUPPORTED_MODEL_FAMILIES)[number]

export function detectModelFamily(modelId: string): ModelFamily | null {
  const lower = modelId.toLowerCase().replace(/[_\s]/g, '-')
  for (const family of SUPPORTED_MODEL_FAMILIES) {
    if (lower.includes(family)) return family
  }
  return null
}

/** Color class for the source badge background */
export function sourceBadgeBg(color: string): string {
  const map: Record<string, string> = {
    amber: 'bg-amber-100 text-amber-800 border-amber-200',
    orange: 'bg-orange-100 text-orange-800 border-orange-200',
    blue: 'bg-blue-100 text-blue-800 border-blue-200',
    green: 'bg-emerald-100 text-emerald-800 border-emerald-200',
    gray: 'bg-gray-100 text-gray-800 border-gray-200',
    purple: 'bg-purple-100 text-purple-800 border-purple-200',
    sky: 'bg-sky-100 text-sky-800 border-sky-200',
  }
  return map[color] ?? 'bg-gray-100 text-gray-700 border-gray-200'
}
