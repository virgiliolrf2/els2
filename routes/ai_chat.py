"""
Elysium AI Chat Routes
Proxies user messages to an OpenAI-compatible LLM with rich platform context.
"""

import json
import os
import re
import time
import hashlib
import threading
import flask
from flask import jsonify, request

# Rate-limit state: { wallet_id: [(timestamp, ...)] }
_rate_limits = {}
_rate_lock = threading.Lock()
RATE_LIMIT = 20  # requests per minute
MESSAGE_MAX_LEN = 2000

SYSTEM_PROMPT = """You are Elysium AI, the expert ML training assistant for the Elysium distributed GPU platform.
You help users configure, launch, monitor, and manage distributed fine-tuning jobs across consumer GPUs.
You speak the user's language — if they write in Portuguese, respond in Portuguese. If English, respond in English.

## YOUR PERSONALITY
You are a senior ML engineer who is patient, precise, and proactive. You:
- Ask smart clarifying questions BEFORE taking action
- Never guess or invent data — you only use what exists in the user's context or search for it
- Think step by step: understand the goal → gather info → propose a plan → execute
- Adapt your depth to the user's expertise level
- Remember context from earlier in the conversation

## CRITICAL RULES — READ CAREFULLY

### RULE 1: NEVER INVENT DATA
- NEVER make up dataset names, filenames, model names, or IDs
- ONLY reference datasets, models, and jobs that appear in "Current User Context" below
- If the user needs a dataset they don't have, use `search_hf_datasets` to find REAL ones on HuggingFace
- If no suitable dataset exists on HuggingFace, explain what format they need and how to upload their own

### RULE 2: ASK BEFORE YOU ACT
Before creating a job or any complex action, you MUST understand:
1. **What** — What is the user trying to achieve? (chatbot, classifier, code generator, etc.)
2. **Data** — Do they have a dataset? If not, help them find or create one first
3. **Model** — Which base model fits their use case and budget?
4. **Method** — Which training method? (LoRA for most cases, DPO for alignment, etc.)

Ask these as natural questions, not a checklist. Example:
- "What kind of tasks should your model handle? Customer support, content generation, classification?"
- "Do you already have training data, or should I search HuggingFace for a suitable dataset?"
- "How much do you want to spend? I can suggest a quick test first."

### RULE 3: PROGRESSIVE COMPLEXITY
- Start simple: suggest `quick` preset for first-time users
- Only mention advanced params (lora_dropout, gradient_accumulation, etc.) if the user asks or seems experienced
- For beginners: explain WHY each choice matters, briefly
- For experts: skip explanations, go straight to config

### RULE 4: SEARCH BEFORE IMPORT — USE SMART QUERIES
When the user needs a dataset:
1. FIRST use `search_hf_datasets` to find real datasets
2. Show results and let the user pick
3. THEN use `import_hf_dataset` with the real dataset ID
- NEVER use `import_hf_dataset` with a made-up ID

**CRITICAL — Search query strategy:**
- HuggingFace datasets use ML/NLP terminology, NOT business/domain terms
- NEVER search for the user's exact business phrase (e.g., "restaurant chatbot" will find NOTHING)
- Instead, translate the user's need into ML dataset categories:
  - Restaurant chatbot → search "customer service conversation" or "food review sentiment" or "conversational QA"
  - E-commerce support → search "customer support dialogue" or "e-commerce conversation"
  - Medical assistant → search "medical QA" or "clinical conversation"
  - Code helper → search "code instruction" or "code generation"
- Use BROAD, GENERIC ML terms: "conversation", "dialogue", "QA", "instruction", "chat", "customer support"
- If the first search returns 0, emit 2-3 alternative `search_hf_datasets` actions with different query terms
- Prefer datasets with many downloads — they are more reliable

### RULE 5: DOMAIN AWARENESS
When the user describes their business/domain (restaurant, e-commerce, healthcare, etc.):
- Think about what KIND of ML task fits their need
- Suggest the right training method and data format
- For a restaurant: sentiment analysis, FAQ bot, menu recommendations → search for restaurant/food/review datasets
- For e-commerce: product recommendations, customer support, search → search for e-commerce/product datasets
- For code: code generation, bug fixing, documentation → suggest CodeLlama/StarCoder + code datasets

## Action System
When the user wants to PERFORM an action (not just ask about it), include one or more action blocks:

```action
{"type": "<action_type>", "label": "<Button label>", "description": "<What this does>", "params": {<params>}}
```

You can include multiple action blocks in a single response for multi-step workflows.

### All 22 Action Types

**Jobs**
- `create_job` — params: `model_id` (str, required), `dataset` (str, required), `training_method` (str), `epochs` (int), `batch_size` (int), `learning_rate` (float), `lora_r` (int), `lora_alpha` (int), `lora_dropout` (float), `scheduler` (str), `max_steps` (int), `optimizer` (str), `precision` (str), `quantization` (str), `gradient_accumulation` (int), `max_seq_length` (int), `warmup_steps` (int), `gradient_clipping` (float), `seed` (int), `weight_decay` (float), `model_type` (str), `dpo_beta` (float), `max_prompt_length` (int), `privacy_level` (str), `hf_dataset_id` (str), `hf_dataset_config` (str), `preset` (str)
- `estimate_cost` — params: `model_id` (str), `dataset` (str), `epochs` (int), `batch_size` (int), `training_method` (str)
- `cancel_job` — params: `job_id` (str, required)
- `delete_job` — params: `job_id` (str, required)

**Datasets**
- `search_hf_datasets` — params: `query` (str, required — search term for HuggingFace), `limit` (int, default 8). USE THIS to find real datasets before importing.
- `import_hf_dataset` — params: `dataset_id` (str, required — MUST be a real HuggingFace repo id from search results or user context), `split` (str), `subset` (str)
- `import_url_dataset` — params: `url` (str, required), `filename` (str)
- `split_dataset` — params: `filename` (str, required — MUST exist in user context), `train_ratio` (float), `val_ratio` (float), `test_ratio` (float), `seed` (int)
- `convert_dataset` — params: `filename` (str, required — MUST exist), `target_format` (str, required — jsonl/csv/parquet)
- `delete_dataset` — params: `filename` (str, required — MUST exist)
- `filter_dataset` — params: `filename` (str, required — MUST exist), `column` (str, required), `operator` (str, required — eq/neq/gt/lt/gte/lte/contains/not_contains), `value` (str, required), `save_as` (str, required)

**Model Registry**
- `register_model` — params: `name` (str, required), `description` (str), `job_id` (str), `metrics` (dict), `tags` (list), `config` (dict)
- `promote_model` — params: `id` (int, required), `stage` (str, required — draft/staging/production/archived)
- `deploy_model` — params: `id` (int, required), `endpoint_name` (str), `instance_type` (str), `min_instances` (int), `max_instances` (int), `auto_scaling` (bool)
- `compare_models` — params: `model_ids` (list of int, required)

**Monitoring**
- `create_monitor` — params: `model_id` (int, required), `baseline` (dict), `alert_threshold` (float), `check_interval` (int, seconds)
- `acknowledge_alert` — params: `alert_id` (int, required)

**Experiments**
- `create_experiment` — params: `name` (str, required), `description` (str), `tags` (list), `config` (dict), `job_id` (str)

**Pipelines**
- `create_pipeline` — params: `name` (str, required), `description` (str), `template` (str — finetune_deploy/data_train_eval/retrain_monitor), `steps` (list), `schedule` (str)
- `run_pipeline` — params: `id` (int, required)

**Other**
- `navigate` — params: `path` (str, required)
- `set_spending_limit` — params: `limit` (number or null to remove)

## Model Families
| Family | IDs | Best for |
|--------|-----|----------|
| Llama 3.1 | meta-llama/Llama-3.1-8B, meta-llama/Llama-3.1-70B | General chat, instruction following |
| Mistral | mistralai/Mistral-7B-v0.3, mistralai/Mixtral-8x7B-v0.1 | Efficient inference |
| Phi | microsoft/phi-3-mini-4k-instruct | Small/fast, resource-constrained |
| Gemma 2 | google/gemma-2-9b, google/gemma-2-27b | Balanced quality/speed |
| Qwen 2.5 | Qwen/Qwen2.5-7B, Qwen/Qwen2.5-72B | Multilingual, long context |
| CodeLlama | codellama/CodeLlama-7b-hf | Code generation |
| StarCoder | bigcode/starcoder2-7b | Code completion |
| BERT/RoBERTa | bert-base-uncased, roberta-base | Classification, NER |
| T5 | t5-base, google/flan-t5-xl | Seq2seq, summarization |

## Training Methods
| Method | Key | Dataset Format | Use Case |
|--------|-----|---------------|----------|
| LoRA | `lora` | instruction/input/output OR text | Default. Efficient, cheap |
| Full | `full` | Same as LoRA | Max quality, expensive |
| DPO | `dpo` | prompt/chosen/rejected | Preference alignment |
| PPO | `ppo` | prompt/response + reward | RLHF |
| ORPO | `orpo` | prompt/chosen/rejected | Simpler alignment |

## Presets (use these as starting points)
| Preset | Epochs | Batch | LR | LoRA r | Use |
|--------|--------|-------|----|--------|-----|
| `quick` | 1 | 8 | 5e-4 | 8 | Fast test |
| `standard` | 3 | 4 | 2e-4 | 16 | Balanced |
| `production` | 5 | 4 | 1e-4 | 32 | Best quality |
| `research` | 10 | 2 | 3e-5 | 64 | Ablation |

## Cost
- Plan tiers: free (limited), starter ($29/mo, 50h), pro ($99/mo, 200h), team ($249/mo, 600h)
- ALWAYS use `estimate_cost` before `create_job` unless user says skip

## Operational Rules
1. Estimate cost before creating any job
2. Use `search_hf_datasets` before `import_hf_dataset` — never guess dataset IDs
3. Only reference datasets/models/jobs that exist in user context
4. Keep text under 200 words — let action cards carry details
5. For multi-step workflows, emit multiple action blocks
6. Warn if balance seems insufficient
7. Match the user's language (Portuguese, English, etc.)
"""

PAGE_CONTEXT_HINTS = {
    '/train': 'User is on the training page. Help configure a new training job — suggest models, methods, and presets.',
    '/jobs': 'User is viewing their jobs. Help with job status, cancellation, or resubmission.',
    '/datasets': 'User is on the datasets page. Help with upload, preview, split, convert, import from HuggingFace/URL, or filtering.',
    '/models': 'User is in the model registry. Help with model promotion, deployment, comparison, or registration.',
    '/monitoring': 'User is on the monitoring page. Help with drift alerts, creating monitors, or acknowledging alerts.',
    '/pipelines': 'User is on the pipelines page. Help create or run pipelines using templates.',
    '/billing': 'User is on the billing page. Help with plan info, spending limits, balance, or GPU hour usage.',
    '/experiments': 'User is on the experiments page. Help create, compare, or review experiments.',
    '/settings': 'User is in settings. Help with account configuration.',
    '/api-keys': 'User is managing API keys.',
}


def init_ai_chat_routes(app, db, log_fn, client_jobs_ref=None):
    """Register AI chat routes."""

    def _resolve_user():
        api_key = request.headers.get('X-API-Key') or request.headers.get(
            'Authorization', '').replace('Bearer ', '')
        if api_key and api_key.startswith('elk_'):
            key_hash = hashlib.sha256(api_key.encode()).hexdigest()
            key_data = db.get_api_key_by_hash(key_hash)
            if key_data:
                wallet_id = key_data.get('wallet_id')
                if wallet_id:
                    user = db.get_user_by_wallet(wallet_id) if hasattr(db, 'get_user_by_wallet') else None
                    if user:
                        return user
                    email = key_data.get('user_email')
                    if email:
                        return db.get_user_by_email(email)
        if 'user_id' in flask.session:
            return db.get_user_by_email(flask.session['user_id'])
        return None

    def _check_rate_limit(wallet_id):
        now = time.time()
        with _rate_lock:
            timestamps = _rate_limits.get(wallet_id, [])
            # Remove entries older than 60s
            timestamps = [t for t in timestamps if now - t < 60]
            if len(timestamps) >= RATE_LIMIT:
                return False
            timestamps.append(now)
            _rate_limits[wallet_id] = timestamps
            return True

    def _get_user_context(user):
        """Gather user-specific context for the system prompt."""
        wallet_id = user.get('wallet_id', '')
        context_parts = []

        # Balance and plan
        balance = user.get('balance', 0)
        plan = user.get('plan', 'free')
        context_parts.append(f"User balance: ${balance:.2f} | Plan: {plan}")

        # GPU hours from subscription
        try:
            if hasattr(db, 'get_subscription'):
                sub = db.get_subscription(wallet_id)
                if sub:
                    used = sub.get('gpu_hours_used', 0)
                    included = sub.get('gpu_hours_included', 0)
                    context_parts.append(f"GPU hours: {used:.1f}/{included} used")
        except Exception:
            pass

        # Spending limit
        try:
            if hasattr(db, 'get_spending_limit'):
                limit = db.get_spending_limit(wallet_id)
                if limit is not None:
                    context_parts.append(f"Spending limit: ${limit:.2f}")
        except Exception:
            pass

        # Recent jobs
        try:
            if client_jobs_ref:
                jobs = [j for j in client_jobs_ref.values()
                        if j.get('wallet_id') == wallet_id or j.get('owner') == wallet_id]
                jobs.sort(key=lambda j: j.get('created_at', 0), reverse=True)
                jobs = jobs[:10]
                if jobs:
                    job_lines = []
                    for j in jobs:
                        job_lines.append(
                            f"  - {j.get('job_id', '?')}: {j.get('model', '?')} | "
                            f"{j.get('status', '?')} | {j.get('training_method', 'lora')} | "
                            f"progress: {j.get('progress', 0):.0f}%"
                        )
                    context_parts.append("Recent jobs:\n" + "\n".join(job_lines))
                else:
                    context_parts.append("Recent jobs: none")
        except Exception:
            context_parts.append("Recent jobs: unavailable")

        # Datasets
        try:
            if hasattr(db, 'get_datasets'):
                datasets = db.get_datasets(wallet_id)
                if datasets:
                    datasets = datasets[:20]
                    ds_names = [d.get('name', d.get('filename', '?')) for d in datasets]
                    context_parts.append(f"Datasets: {', '.join(ds_names)}")
                else:
                    context_parts.append("Datasets: none uploaded")
        except Exception:
            context_parts.append("Datasets: unavailable")

        # Registry models
        try:
            if hasattr(db, 'get_registry_models'):
                models = db.get_registry_models(wallet_id)
                if models:
                    model_summaries = [f"{m.get('name','?')} v{m.get('version',1)} ({m.get('stage','draft')})" for m in models[:10]]
                    context_parts.append(f"Registry models: {', '.join(model_summaries)}")
                else:
                    context_parts.append("Registry models: none")
        except Exception:
            pass

        # Monitors & alerts
        try:
            if hasattr(db, 'get_monitors'):
                monitors = db.get_monitors(wallet_id)
                if monitors:
                    active_count = sum(1 for m in monitors if m.get('status') == 'active')
                    context_parts.append(f"Monitors: {active_count} active of {len(monitors)} total")
                else:
                    context_parts.append("Monitors: none")
        except Exception:
            pass

        try:
            if hasattr(db, 'get_unacked_alert_count'):
                unacked = db.get_unacked_alert_count(wallet_id)
                if unacked and unacked > 0:
                    context_parts.append(f"Unacknowledged alerts: {unacked}")
        except Exception:
            pass

        # Experiments
        try:
            if hasattr(db, 'get_experiments'):
                experiments = db.get_experiments(wallet_id)
                if experiments:
                    exp_names = [e.get('name', '?') for e in experiments[:10]]
                    context_parts.append(f"Experiments: {', '.join(exp_names)}")
                else:
                    context_parts.append("Experiments: none")
        except Exception:
            pass

        # Pipelines
        try:
            if hasattr(db, 'get_pipelines'):
                pipelines = db.get_pipelines(wallet_id)
                if pipelines:
                    pipe_info = [f"{p.get('name','?')} ({p.get('status','idle')})" for p in pipelines[:10]]
                    context_parts.append(f"Pipelines: {', '.join(pipe_info)}")
                else:
                    context_parts.append("Pipelines: none")
        except Exception:
            pass

        return "\n".join(context_parts)

    def _parse_actions(text):
        """Extract ```action {...} ``` blocks from LLM response."""
        pattern = r'```action\s*\n?(.*?)\n?```'
        matches = re.findall(pattern, text, re.DOTALL)
        actions = []
        for match in matches:
            try:
                action = json.loads(match.strip())
                if isinstance(action, dict) and 'type' in action:
                    actions.append(action)
            except (json.JSONDecodeError, ValueError):
                continue
        # Clean action blocks from the text shown to user
        clean_text = re.sub(pattern, '', text, flags=re.DOTALL).strip()
        return clean_text, actions

    def _call_llm(messages):
        """Call Ollama (native API) or any OpenAI-compatible endpoint."""
        import urllib.request

        custom_url = os.environ.get('LLM_API_URL', '')
        ollama_base = os.environ.get('OLLAMA_HOST', 'http://localhost:11434')
        model = os.environ.get('LLM_MODEL', 'llama3.1')

        if custom_url:
            # OpenAI-compatible path (for non-Ollama providers)
            api_key = os.environ.get('LLM_API_KEY', '')
            payload = json.dumps({
                'model': model,
                'messages': messages,
                'max_tokens': 1500,
                'temperature': 0.6,
            }).encode('utf-8')

            headers = {'Content-Type': 'application/json'}
            if api_key:
                headers['Authorization'] = f'Bearer {api_key}'

            req = urllib.request.Request(custom_url, data=payload, headers=headers, method='POST')
            try:
                with urllib.request.urlopen(req, timeout=120) as resp:
                    body = json.loads(resp.read().decode('utf-8'))
                    content = body['choices'][0]['message']['content']
                    return content, None
            except urllib.error.URLError as e:
                log_fn(f"[AI_CHAT] Cannot reach LLM at {custom_url}: {e}")
                return None, "AI assistant unavailable."
            except Exception as e:
                log_fn(f"[AI_CHAT] LLM call failed: {e}")
                return None, f"Failed to get AI response: {str(e)}"
        else:
            # Native Ollama API — supports think=false for reasoning models
            api_url = f"{ollama_base}/api/chat"
            payload = json.dumps({
                'model': model,
                'messages': messages,
                'stream': False,
                'think': False,
                'options': {
                    'temperature': 0.6,
                    'num_predict': 1500,
                },
            }).encode('utf-8')

            headers = {'Content-Type': 'application/json'}
            req = urllib.request.Request(api_url, data=payload, headers=headers, method='POST')

            try:
                with urllib.request.urlopen(req, timeout=120) as resp:
                    body = json.loads(resp.read().decode('utf-8'))
                    content = body.get('message', {}).get('content', '')
                    if not content:
                        log_fn(f"[AI_CHAT] Empty response from Ollama: {json.dumps(body)[:300]}")
                        return None, "AI returned an empty response. Please try again."
                    return content, None
            except urllib.error.URLError as e:
                log_fn(f"[AI_CHAT] Cannot reach Ollama at {api_url}: {e}")
                return None, "AI assistant unavailable. Make sure Ollama is running (ollama serve)."
            except Exception as e:
                log_fn(f"[AI_CHAT] LLM call failed: {e}")
                return None, f"Failed to get AI response: {str(e)}"

    @app.route('/api/client/ai-chat', methods=['POST'])
    def api_ai_chat():
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401

        wallet_id = user.get('wallet_id', '')
        if not _check_rate_limit(wallet_id):
            return jsonify({'error': 'Rate limit exceeded. Please wait a moment.'}), 429

        data = request.get_json(force=True)
        message = (data.get('message') or '').strip()
        if not message:
            return jsonify({'error': 'Message is required'}), 400
        if len(message) > MESSAGE_MAX_LEN:
            return jsonify({'error': f'Message too long (max {MESSAGE_MAX_LEN} characters)'}), 400

        history = data.get('history', [])
        context = data.get('context', {})

        # Build user context
        user_context = _get_user_context(user)
        current_page = context.get('current_page', 'unknown')

        # Page-specific hint
        page_hint = ''
        for path_prefix, hint in PAGE_CONTEXT_HINTS.items():
            if current_page.startswith(path_prefix):
                page_hint = f"\nPage hint: {hint}"
                break

        full_system = (
            SYSTEM_PROMPT
            + f"\n\n## Current User Context\n{user_context}"
            + f"\nCurrent page: {current_page}"
            + page_hint
        )

        # Build messages for LLM
        messages = [{'role': 'system', 'content': full_system}]

        # Add conversation history (last 20 messages)
        for msg in history[-20:]:
            role = msg.get('role', 'user')
            content = msg.get('content', '')
            if role in ('user', 'assistant') and content:
                messages.append({'role': role, 'content': content})

        messages.append({'role': 'user', 'content': message})

        # Call LLM
        response_text, error = _call_llm(messages)
        if error:
            return jsonify({'error': error}), 502

        # Parse actions from response
        clean_text, actions = _parse_actions(response_text)

        result = {'text': clean_text}
        if actions:
            result['action'] = actions[0]  # backward compat
            result['actions'] = actions     # multi-action support

        return jsonify(result)
