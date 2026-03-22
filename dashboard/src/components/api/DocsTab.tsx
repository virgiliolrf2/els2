import { useState } from 'react'
import { Copy, Check, ExternalLink, ChevronDown, ChevronRight } from 'lucide-react'
import Card from '@/components/ui/Card'
import Badge from '@/components/ui/Badge'

function CodeBlock({ code, language = 'bash' }: { code: string; language?: string }) {
  const [copied, setCopied] = useState(false)

  function handleCopy() {
    navigator.clipboard.writeText(code)
    setCopied(true)
    setTimeout(() => setCopied(false), 2000)
  }

  return (
    <div className="relative group rounded-lg bg-surface-1 border border-line-DEFAULT overflow-hidden">
      <div className="flex items-center justify-between px-3 py-1.5 border-b border-line-subtle bg-surface-2">
        <span className="text-micro text-text-tertiary font-mono">{language}</span>
        <button
          onClick={handleCopy}
          className="p-1 rounded hover:bg-surface-3 text-text-tertiary hover:text-text-secondary"
        >
          {copied ? <Check size={12} className="text-brand-400" /> : <Copy size={12} />}
        </button>
      </div>
      <pre className="p-3 overflow-x-auto text-body-sm font-mono text-text-secondary leading-relaxed">
        {code}
      </pre>
    </div>
  )
}

function Endpoint({ method, path, description, children }: {
  method: string; path: string; description: string; children?: React.ReactNode
}) {
  const [open, setOpen] = useState(false)
  const methodColor = method === 'GET' ? 'text-brand-400' : method === 'POST' ? 'text-status-info' : 'text-status-warning'

  return (
    <div className="border border-line-DEFAULT rounded-lg overflow-hidden">
      <button
        onClick={() => setOpen(!open)}
        className="w-full flex items-center gap-3 px-4 py-3 hover:bg-surface-2 transition-colors text-left"
      >
        {open ? <ChevronDown size={14} className="text-text-tertiary" /> : <ChevronRight size={14} className="text-text-tertiary" />}
        <span className={`font-mono text-body-sm font-bold ${methodColor} min-w-[40px]`}>{method}</span>
        <code className="text-body-sm font-mono text-text-primary">{path}</code>
        <span className="text-caption text-text-tertiary ml-auto">{description}</span>
      </button>
      {open && children && (
        <div className="px-4 pb-4 border-t border-line-subtle bg-surface-1">
          <div className="pt-3">{children}</div>
        </div>
      )}
    </div>
  )
}

export default function DocsTab() {
  return (
    <div className="space-y-8">
      {/* Quick Start */}
      <Card>
        <h3 className="text-body-lg font-medium text-text-primary mb-2">Quick Start</h3>
        <p className="text-body-sm text-text-tertiary mb-4">
          The Elysium API is OpenAI-compatible. Use any OpenAI SDK by pointing it at your Elysium endpoint.
        </p>

        <div className="space-y-4">
          <div>
            <p className="text-body-sm font-medium text-text-secondary mb-2">cURL</p>
            <CodeBlock language="bash" code={`curl -X POST ${window.location.origin}/v1/chat/completions \\
  -H "Content-Type: application/json" \\
  -H "X-API-Key: elk_your_key_here" \\
  -d '{
    "model": "llama-8b",
    "messages": [{"role": "user", "content": "Hello!"}],
    "max_tokens": 256
  }'`} />
          </div>

          <div>
            <p className="text-body-sm font-medium text-text-secondary mb-2">Python (OpenAI SDK)</p>
            <CodeBlock language="python" code={`from openai import OpenAI

client = OpenAI(
    base_url="${window.location.origin}/v1",
    api_key="elk_your_key_here",
)

response = client.chat.completions.create(
    model="llama-8b",
    messages=[{"role": "user", "content": "Hello!"}],
    max_tokens=256,
)
print(response.choices[0].message.content)`} />
          </div>

          <div>
            <p className="text-body-sm font-medium text-text-secondary mb-2">JavaScript / TypeScript</p>
            <CodeBlock language="typescript" code={`import OpenAI from "openai";

const client = new OpenAI({
  baseURL: "${window.location.origin}/v1",
  apiKey: "elk_your_key_here",
});

const response = await client.chat.completions.create({
  model: "llama-8b",
  messages: [{ role: "user", content: "Hello!" }],
  max_tokens: 256,
  stream: true,
});

for await (const chunk of response) {
  process.stdout.write(chunk.choices[0]?.delta?.content || "");
}`} />
          </div>
        </div>
      </Card>

      {/* Authentication */}
      <Card>
        <h3 className="text-body-lg font-medium text-text-primary mb-2">Authentication</h3>
        <p className="text-body-sm text-text-tertiary mb-3">
          Pass your API key via the <code className="px-1.5 py-0.5 rounded bg-surface-2 text-text-secondary font-mono text-micro">X-API-Key</code> header
          or <code className="px-1.5 py-0.5 rounded bg-surface-2 text-text-secondary font-mono text-micro">Authorization: Bearer</code> header.
        </p>
        <CodeBlock language="bash" code={`# Option 1: X-API-Key header
curl -H "X-API-Key: elk_your_key_here" ...

# Option 2: Bearer token
curl -H "Authorization: Bearer elk_your_key_here" ...`} />
      </Card>

      {/* Endpoints */}
      <div>
        <h3 className="text-body-lg font-medium text-text-primary mb-4">API Reference</h3>
        <div className="space-y-2">
          <Endpoint method="POST" path="/v1/chat/completions" description="Chat completion (streaming supported)">
            <div className="space-y-3">
              <p className="text-body-sm text-text-tertiary">
                Generate a chat completion. Supports streaming via <code className="text-text-secondary">stream: true</code>.
              </p>
              <CodeBlock language="json" code={`{
  "model": "llama-8b",
  "messages": [
    {"role": "system", "content": "You are helpful."},
    {"role": "user", "content": "Explain quantum computing."}
  ],
  "max_tokens": 512,
  "temperature": 0.7,
  "top_p": 0.9,
  "stream": false
}`} />
            </div>
          </Endpoint>

          <Endpoint method="GET" path="/v1/models" description="List available models">
            <p className="text-body-sm text-text-tertiary">Returns models currently deployed on the inference mesh with worker counts.</p>
          </Endpoint>

          <Endpoint method="POST" path="/api/inference/mesh/deploy" description="Deploy model to mesh">
            <CodeBlock language="json" code={`{
  "model_id": "my-finetuned-model",
  "model_path": "path/to/model"
}`} />
          </Endpoint>

          <Endpoint method="GET" path="/api/inference/pricing" description="Get pricing tiers (public)">
            <p className="text-body-sm text-text-tertiary">Returns pricing tiers, volume discounts, and worker share percentage. No authentication required.</p>
          </Endpoint>

          <Endpoint method="GET" path="/api/inference/usage/analytics" description="Usage analytics">
            <p className="text-body-sm text-text-tertiary">
              Query param: <code className="text-text-secondary">period=30</code> (days). Returns aggregate stats, per-model breakdown, and cache hit rate.
            </p>
          </Endpoint>
        </div>
      </div>

      {/* Rate Limits */}
      <Card>
        <h3 className="text-body-lg font-medium text-text-primary mb-3">Rate Limits</h3>
        <div className="grid grid-cols-3 gap-3">
          {[
            { plan: 'Free', limit: '10 req/min', badge: 'default' as const },
            { plan: 'Pro', limit: '100 req/min', badge: 'success' as const },
            { plan: 'Enterprise', limit: '1,000 req/min', badge: 'purple' as const },
          ].map((r) => (
            <div key={r.plan} className="p-3 rounded-lg bg-surface-2 text-center">
              <Badge variant={r.badge} className="mb-2">{r.plan}</Badge>
              <p className="text-body-sm font-medium text-text-primary">{r.limit}</p>
            </div>
          ))}
        </div>
      </Card>

      {/* SDK Compatibility */}
      <Card>
        <h3 className="text-body-lg font-medium text-text-primary mb-2">SDK Compatibility</h3>
        <p className="text-body-sm text-text-tertiary mb-3">
          Since the API is OpenAI-compatible, any SDK that works with OpenAI will work with Elysium.
          Just change the base URL to your Elysium endpoint.
        </p>
        <div className="flex flex-wrap gap-2">
          {['openai (Python)', 'openai (Node.js)', 'LangChain', 'LlamaIndex', 'Vercel AI SDK', 'curl'].map((sdk) => (
            <Badge key={sdk} variant="default">{sdk}</Badge>
          ))}
        </div>
      </Card>
    </div>
  )
}
