# Elysium — Arquitetura e Funcionalidades Completas

> Documento gerado em 2026-03-12 com análise completa do codebase.

---

## Índice

1. [Visão Geral](#1-visão-geral)
2. [Arquitetura do Sistema](#2-arquitetura-do-sistema)
3. [Master Server (elysium_master.py)](#3-master-server)
4. [Worker Node (elysium_node.py)](#4-worker-node)
5. [Training Runner (elysium_runner.py)](#5-training-runner)
6. [Sandbox de Segurança (elysium_sandbox.py)](#6-sandbox-de-segurança)
7. [Biblioteca ML — els/](#7-biblioteca-ml--els)
8. [SDK Python (elysium_sdk.py)](#8-sdk-python)
9. [Banco de Dados (elysium_db.py)](#9-banco-de-dados)
10. [Motor de Inferência (elysium_inference.py)](#10-motor-de-inferência)
11. [Dashboard React (dashboard/)](#11-dashboard-react)
12. [Aplicativo Desktop (elysium_app.py)](#12-aplicativo-desktop)
13. [Rotas — routes/](#13-rotas--routes)
14. [Serviços — services/](#14-serviços--services)
15. [Inference Mesh](#15-inference-mesh)
16. [Sistema de Billing e Pagamentos](#16-sistema-de-billing-e-pagamentos)
17. [Segurança e Privacidade](#17-segurança-e-privacidade)
18. [Treinamento Distribuído](#18-treinamento-distribuído)
19. [CI/CD e Infraestrutura](#19-cicd-e-infraestrutura)
20. [Stack Tecnológico](#20-stack-tecnológico)

---

## 1. Visão Geral

**Elysium** é uma plataforma descentralizada de treinamento de IA que distribui workloads de machine learning por GPUs de consumo (RTX 3090/4090/5090) em uma rede swarm. A plataforma cobre o ciclo completo de ML: upload de dados, fine-tuning distribuído, avaliação, registro de modelos, deploy de inferência e billing por uso.

### Componentes Principais

| Componente | Arquivo | Linhas | Função |
|---|---|---|---|
| Master Server | `elysium_master.py` | ~9.630 | Orquestração central, API Flask, billing |
| Worker Node | `elysium_node.py` | ~1.182 | Execução de tarefas GPU, heartbeat |
| Training Runner | `elysium_runner.py` | ~3.313 | Loop de treinamento, checkpoint, gradientes |
| Sandbox | `elysium_sandbox.py` | ~751 | Isolamento de processos (Job Objects/cgroups) |
| Biblioteca ML | `els/` | ~14 módulos | LLM, RL, Vision, Audio, Classification |
| SDK Python | `elysium_sdk.py` | ~1.815 | Cliente programático para submissão de jobs |
| Banco de Dados | `elysium_db.py` | ~2.444 | Postgres + SQLite fallback |
| Inferência | `elysium_inference.py` | ~674 | Motor de inferência local (streaming) |
| Dashboard | `dashboard/` | ~100+ arquivos TS | Frontend React 18 |
| Desktop App | `elysium_app.py` | ~3.000 | GUI PyQt5 para Windows/Linux |
| Rotas | `routes/` | 23 blueprints | Endpoints Flask modulares |
| Serviços | `services/` | 35 módulos | Lógica de negócio |

---

## 2. Arquitetura do Sistema

```
┌─────────────────────────────────────────────────────────────────────┐
│                         USUÁRIOS                                     │
│  SDK Python  │  Dashboard React  │  Desktop App  │  CLI (els)        │
└──────┬───────┴────────┬──────────┴───────┬───────┴───────┬──────────┘
       │                │                  │               │
       ▼                ▼                  ▼               ▼
┌─────────────────────────────────────────────────────────────────────┐
│                    MASTER SERVER (:5000)                              │
│                                                                      │
│  ┌──────────┐  ┌──────────┐  ┌──────────┐  ┌──────────────────┐    │
│  │ Flask API │  │ Scheduler│  │ Billing  │  │ Inference Mesh   │    │
│  │ 80+ rotas│  │ Orquestr.│  │ Stripe   │  │ OpenAI-compat.   │    │
│  └──────────┘  └──────────┘  └──────────┘  └──────────────────┘    │
│                                                                      │
│  ┌──────────┐  ┌──────────┐  ┌──────────┐  ┌──────────────────┐    │
│  │ mTLS/JWT │  │ TaskQueue│  │ DiLoCo   │  │ SemanticCache    │    │
│  │ Auth     │  │ Work-Steal│ │ Sync     │  │ CascadeRouter    │    │
│  └──────────┘  └──────────┘  └──────────┘  └──────────────────┘    │
│                                                                      │
│  DB: PostgreSQL/SQLite  │  Cache: Redis (opcional)  │  Prometheus    │
└──────────────────────────┬──────────────────────────────────────────┘
                           │
              ┌────────────┼────────────┐
              ▼            ▼            ▼
┌──────────────┐  ┌──────────────┐  ┌──────────────┐
│  Worker Node │  │  Worker Node │  │  Worker Node │
│  RTX 4090    │  │  RTX 3090    │  │  A100        │
│              │  │              │  │              │
│ ┌──────────┐ │  │ ┌──────────┐ │  │ ┌──────────┐ │
│ │ Runner   │ │  │ │ Runner   │ │  │ │ Runner   │ │
│ │ Sandbox  │ │  │ │ Sandbox  │ │  │ │ Sandbox  │ │
│ │ els lib  │ │  │ │ els lib  │ │  │ │ els lib  │ │
│ └──────────┘ │  │ └──────────┘ │  │ └──────────┘ │
│ ┌──────────┐ │  │ ┌──────────┐ │  │ ┌──────────┐ │
│ │ Inference│ │  │ │ Inference│ │  │ │ Inference│ │
│ │ els serve│ │  │ │ els serve│ │  │ │ els serve│ │
│ └──────────┘ │  │ └──────────┘ │  │ └──────────┘ │
└──────────────┘  └──────────────┘  └──────────────┘
```

### Fluxo de Dados Principal

```
1. Usuário submete job (SDK/Dashboard/CLI)
2. Master valida, estima custo, deduz créditos
3. Scheduler distribui tarefas na TaskQueue
4. Workers fazem poll, recebem config do job
5. Runner carrega modelo (els/llm), treina em sandbox
6. Gradientes/checkpoints enviados ao master
7. Master agrega (trimmed mean), distribui merge
8. Job completa → billing reconcilia → modelo disponível
9. Opcionalmente: deploy no Inference Mesh
```

---

## 3. Master Server

**Arquivo:** `elysium_master.py` (~9.630 linhas)

### 3.1 Classes Principais

#### TaskQueue (linhas 534-784)
Gerencia distribuição de tarefas com work-stealing:
- Fila em Redis (fallback: memória)
- Lease tracking com auto-reaper (60s timeout)
- Transferência de tarefas entre workers
- Stats: total, completed, remaining, progress

#### CheckpointManager (linhas 787-863)
Sincronização de checkpoints e agregação de gradientes:
- Armazena checkpoints por worker {weights_b64, step, timestamp}
- Auto-merge quando ≥2 checkpoints disponíveis
- Agregação de gradientes com tolerância Bizantina (trimmed mean)
- Suporte a criptografia E2E por job

#### Orchestrator (linhas 866-1093)
Scheduler principal com suporte multi-job:
- topology_map: worker → job assignment
- active_queues: TaskQueue por job
- Prioridades por plano: enterprise(100) > pro(50) > starter(25) > free(10)
- Modos: work-stealing, pipeline-parallel (SWARM), DiLoCo

### 3.2 Endpoints da API (80+)

#### Worker Registration & Comunicação
| Método | Endpoint | Função |
|--------|----------|--------|
| POST | `/api/node/register/challenge` | mTLS challenge step 1 |
| POST | `/api/node/register/certificate` | mTLS certificate step 2 |
| POST | `/api/job/heartbeat` | Worker heartbeat (30/min limit) |
| GET | `/api/job/config/<worker_id>` | Config do job para worker |
| GET | `/api/config/version` | Versão do master |

#### Distribuição de Tarefas (Work-Stealing)
| Método | Endpoint | Função |
|--------|----------|--------|
| GET | `/api/job/get_task/<worker_id>` | Próxima tarefa da fila |
| GET | `/api/job/steal_work/<worker_id>` | Verificar se pode roubar tarefa |
| POST | `/api/job/accept_steal` | Confirmar transferência |

#### Checkpoints & Gradientes
| Método | Endpoint | Função |
|--------|----------|--------|
| POST | `/api/job/checkpoint` | Upload de checkpoint |
| GET | `/api/job/checkpoint/latest` | Checkpoint merged mais recente |
| POST | `/api/job/gradient` | Enviar gradiente para agregação |
| POST | `/api/job/gradient/hierarchical` | Agregação hierárquica regional |
| POST | `/api/job/key_exchange` | Troca de chaves E2E (X25519) |

#### Client Jobs
| Método | Endpoint | Função |
|--------|----------|--------|
| POST | `/api/client/jobs` | Criar job de treinamento |
| GET | `/api/client/jobs` | Listar jobs do usuário |
| POST | `/api/jobs/estimate` | Estimar custo |
| GET | `/api/jobs/<id>` | Detalhes do job |
| GET | `/api/jobs/<id>/logs` | Logs do job |
| POST | `/api/jobs/<id>/cancel` | Cancelar + reembolso |
| GET | `/api/jobs/<id>/download` | Download do modelo |
| POST | `/api/jobs/deploy` | Deploy para inferência |

#### Autenticação
| Método | Endpoint | Função |
|--------|----------|--------|
| POST | `/api/auth/auto_register` | Signup one-click |
| POST | `/api/auth/signup` | Registro completo |
| POST | `/api/auth/login` | Login (email/senha) |
| POST | `/api/auth/verify_code` | Verificar código 6 dígitos |
| GET | `/api/auth/verify/<token>` | Verificar email via link |

#### Billing & Pagamentos
| Método | Endpoint | Função |
|--------|----------|--------|
| POST | `/api/billing/create-checkout-session` | Stripe checkout |
| POST | `/api/billing/webhook` | Stripe webhook handler |
| POST | `/api/billing/credits` | Adicionar créditos |
| POST | `/api/billing/subscribe` | Assinar plano |
| GET | `/api/billing` | Dashboard financeiro |
| POST | `/api/wallet/withdraw` | Sacar earnings |

#### DiLoCo (Distributed Local Clustering)
| Método | Endpoint | Função |
|--------|----------|--------|
| POST | `/api/diloco/sync` | Worker sincroniza outer step |
| GET | `/api/diloco/sync_status` | Status da agregação |
| GET | `/api/diloco/params/<job_id>` | Parâmetros sincronizados |
| GET | `/api/diloco/stats/<job_id>` | Estatísticas de agregação |

#### SDK/V1 API
| Método | Endpoint | Função |
|--------|----------|--------|
| POST | `/api/v1/auth/apikey` | Criar API key |
| GET | `/api/v1/account` | Info da conta |
| GET | `/api/v1/datasets` | Listar datasets |
| POST | `/api/v1/datasets/upload` | Upload de dataset |
| POST | `/api/v1/jobs` | Criar job (SDK) |
| GET | `/api/v1/jobs/<id>` | Detalhes do job (SDK) |

#### Inference Mesh (OpenAI-compatible)
| Método | Endpoint | Função |
|--------|----------|--------|
| POST | `/v1/chat/completions` | Chat completions (stream + non-stream) |
| GET | `/v1/models` | Listar modelos disponíveis |

### 3.3 Background Threads

| Thread | Intervalo | Função |
|--------|-----------|--------|
| `background_scheduler_loop` | 5s | Dequeue jobs QUEUED → ACTIVE |
| `background_weekly_payout_loop` | Semanal (seg 6h UTC) | Payout automático para workers |
| `background_metrics_updater` | 30s | Atualizar métricas Prometheus |
| Inference health check | Contínuo | Monitorar workers de inferência |

### 3.4 Estruturas de Dados In-Memory

```python
CLIENT_JOBS = {job_id: {status, model, dataset, progress, cost, workers, ...}}
ACTIVE_MISSIONS = {job_id: {spec, config, logs, worker_id, started_at}}
CURRENT_MISSION = {job_id, status, spec, config, logs, initial_peers}
TRAINING_METRICS = {job_id: [{step, loss, lr, throughput, ts}, ...]}
DILOCO_GRADIENTS = {job_id: aggregated_gradients}
PROOF_CHAINS = {job_id: proof_chain_dict}
WORKER_TOKENS = {worker_id: token}
```

---

## 4. Worker Node

**Arquivo:** `elysium_node.py` (~1.182 linhas)

### 4.1 Fluxo de Registro

1. **Identidade:** Gera keypair Ed25519, calcula worker_id (SHA256[:12])
2. **Token Auth:** `generate_worker_token(wid)` → headers `X-Worker-ID` + `X-Worker-Token`
3. **mTLS:** Challenge-response com master → certificado assinado
4. **Headers combinados:** Worker-ID + Worker-Token + mTLS headers

### 4.2 Detecção de Hardware

Hierarquia de detecção GPU:
1. **pynvml** (NVIDIA Management Library — preferido)
2. **nvidia-smi** fallback (parse de output)
3. **CPU-only** (PyTorch sem CUDA)

Tabela de compute score (40+ GPUs):
```
H200: 400  |  H100: 300  |  A100-80: 150  |  A100-40: 120
RTX 5090: 120  |  RTX 4090: 60  |  RTX 3090: 30  |  RTX 3080: 25
V100: 50  |  T4: 20  |  Apple M3 Ultra: 15
```

### 4.3 Loop Principal (Poll)

```
A cada 2 segundos:
1. Enviar heartbeat (hardware, wallet, mode, inference info)
2. Checar job ativo: GET /api/job/current
3. Se novo job: fetch config, baixar payload
4. Executar em sandbox (SandboxedProcess)
5. Monitorar processo (stdout, exit code)
6. Health check do inference server (a cada 5 polls)
```

### 4.4 RuntimeManager

Gerencia ambiente Python embarcado (Windows):
- Download Python 3.10 embed
- Instalação automática de pip, PyTorch (detecta CUDA version)
- Auto-detect de dependências do job (requirements.txt ou heurística)
- Isolamento por job directory

### 4.5 Modos de Operação

```bash
python elysium_node.py --mode training    # Apenas treinamento
python elysium_node.py --mode inference   # Apenas inferência (els serve)
python elysium_node.py --mode both        # Treinamento + inferência
```

---

## 5. Training Runner

**Arquivo:** `elysium_runner.py` (~3.313 linhas)

### 5.1 Pipeline de Treinamento

```
1. Carregar configuração do job (JSON ou pickle)
2. Key exchange E2E com master (se privacy_level > standard)
3. Carregar modelo via els/llm.py (LoRA, 4-bit, etc.)
4. Carregar dataset (HuggingFace, local, streaming)
5. Configurar trainer (SFTTrainer, DPOTrainer, etc.)
6. Loop de work-stealing:
   a. Fetch task (GET /api/job/get_task/{worker_id})
   b. Treinar N steps
   c. Reportar conclusão (POST /api/job/task_complete)
   d. Upload checkpoint LoRA (POST /api/job/checkpoint)
   e. Enviar gradientes comprimidos (POST /api/job/gradient)
   f. Prefetch próxima tarefa (parallel)
7. Reportar conclusão final (POST /api/job/complete)
```

### 5.2 Métodos de Treinamento Suportados

| Método | Biblioteca | Uso |
|--------|-----------|-----|
| LoRA/QLoRA | PEFT | Fine-tuning eficiente |
| Full Fine-tuning | Transformers | Treinamento completo |
| DPO | TRL | Preferência direta |
| PPO | TRL | Reinforcement learning |
| ORPO | TRL | Odds ratio preference |
| KTO | TRL | Kahneman-Tversky |
| Pre-training | Transformers | Continual pre-training |

### 5.3 Compressão de Gradientes

- Top-K sparsification (k=1% default)
- Codificação delta entre steps
- Compressão zlib antes do envio
- HMAC para integridade

### 5.4 Recuperação de Falhas

- Auto-load do último checkpoint versionado
- Retry com backoff exponencial (3 tentativas, 0.5s/1s/2s)
- Graceful shutdown via SIGINT/SIGTERM
- Max 10 retries em tarefas vazias

---

## 6. Sandbox de Segurança

**Arquivo:** `elysium_sandbox.py` (~751 linhas)

### 6.1 Isolamento por OS

**Windows — Job Objects:**
- `JOB_OBJECT_LIMIT_PROCESS_MEMORY`: Cap de memória por processo
- `JOB_OBJECT_LIMIT_ACTIVE_PROCESS`: Max 32 processos filhos
- `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`: Kill tudo ao fechar
- Processo criado como SUSPENDED → atribuído ao Job Object → resumido

**Linux — cgroups v2:**
- `memory.max`: Limite de memória (bytes)
- `pids.max`: Limite de processos
- `cpu.max`: Quota de CPU (microsegundos por 100ms)
- Seccomp: Bloqueia syscalls perigosas (ptrace, mount, reboot, etc.)

### 6.2 Filtro de Ambiente

**Whitelist:**
- `ELYSIUM_*`, `SHARD_*`, `CUDA_*`, `NVIDIA_*`, `NCCL_*`
- `PYTHONPATH`, `PYTHONUNBUFFERED`, `HF_TOKEN`
- Windows: SystemDrive, SystemRoot, TEMP, TMP

**PATH Mínimo:**
- Windows: `System32;SystemRoot`
- Linux: `/usr/local/bin:/usr/bin:/bin`

### 6.3 Secure Cleanup (3-pass wipe)

1. Zeros: `\x00 * size`
2. Ones: `\xFF * size`
3. Random: `os.urandom(size)`
4. Delete

Extensões sensíveis: `.key`, `.pem`, `.json`, `.pkl`, `.pt`, `.bin`, `.safetensors`, `.ckpt`

---

## 7. Biblioteca ML — els/

**Diretório:** `els/` (14 módulos, versão 1.1.0)

### 7.1 els/llm.py — Fine-tuning de LLMs

```python
from els import llm

model, tokenizer = llm.load_model(
    "meta-llama/Llama-2-7b-hf",
    max_seq_length=2048,
    load_in_4bit=True,      # QLoRA
    device_map="auto"
)

model = llm.add_lora_adapters(model,
    r=16, alpha=32, dropout=0.0,
    target_modules=["q_proj", "k_proj", "v_proj", "o_proj",
                     "gate_proj", "up_proj", "down_proj"]
)

trainer = llm.setup_sft_trainer(model, tokenizer, dataset,
    learning_rate=2e-4,
    batch_size=4,
    max_steps=1000
)
```

**Modelos suportados:** Llama, Mistral, Qwen, Gemma, Phi, GPT, BERT, RoBERTa, T5

**Otimizações:**
- Unsloth (LoRA otimizado, quando disponível)
- bitsandbytes 4-bit/8-bit quantization
- BitNet 1.58-bit (CPU training viável)
- SmartLMCollator (alerta de >50% padding)

### 7.2 els/rl.py — Reinforcement Learning

```python
from els import rl

config = rl.RLConfig(algorithm="dpo", beta=0.1, learning_rate=5e-7)
dataset = rl.prepare_preference_dataset("prefs.jsonl")
trainer = rl.setup_dpo_trainer(model, ref_model, tokenizer, dataset, config)
```

**Algoritmos:** DPO, PPO, ORPO, KTO

### 7.3 els/vision.py — Vision-Language Models

```python
from els import vision

model, processor = vision.load_model("llava-hf/llava-v1.6-mistral-7b-hf")
model = vision.add_lora_adapters(model, target_modules=[
    "q_proj", "k_proj", "v_proj", "o_proj",
    "multi_modal_projector.linear_1", "multi_modal_projector.linear_2"
])
```

### 7.4 els/audio.py — Modelos de Áudio

```python
from els import audio

config = audio.AudioConfig(model_type="whisper", language="pt", task="transcribe")
model, processor, extractor = audio.load_whisper("openai/whisper-small", "pt")
```

**Tipos:** Whisper (STT), TTS, Wav2Vec2 (classificação de áudio)

### 7.5 els/classification.py — Classificação de Texto

```python
from els import classification

config = classification.ClassificationConfig(num_labels=3, task="text_classification")
model, tokenizer = classification.load_classifier("bert-base-uncased", num_labels=3)
```

**Tarefas:** text_classification, token_classification, NER

### 7.6 els/data.py — Carregamento Multi-Source

| Fonte | Prefixo/Pattern | Exemplo |
|-------|-----------------|---------|
| HuggingFace | `user/dataset` | `tatsu-lab/alpaca` |
| Local | `.json`, `.jsonl`, `.csv`, `.parquet` | `./data.jsonl` |
| S3 | `s3://` | `s3://bucket/data.json` |
| GCS | `gs://` | `gs://bucket/data.json` |
| Azure | `az://`, `https://*.blob.core` | `az://container/blob` |
| PostgreSQL | `postgresql://` | URI completa |
| MongoDB | `mongodb://` | URI completa |
| SFTP | `sftp://` | `sftp://host/path` |
| Delta Lake | `.delta` | Diretório Delta |
| HTTP(S) | `http://`, `https://` | URL direta |

### 7.7 els/bitnet.py — Quantização 1.58-bit

```python
# Ternário: pesos ∈ {-1, 0, +1}
# 10x redução de VRAM
# Treinamento em CPU viável com 8+ cores
w_ternary, scale = weight_quant_ternary(weights, num_groups=1)
```

### 7.8 els/cli.py — Interface de Linha de Comando

```bash
els train llm --model mistral-7b --dataset ./data.json
els train audio --model whisper-small --language pt
els train rl --model llama-7b --algorithm dpo --dataset prefs.jsonl
els serve --model ./my_model --port 8000
els evaluate --model ./model --benchmark mmlu
els export --model ./model --format gguf
els list-models
```

---

## 8. SDK Python

**Arquivo:** `elysium_sdk.py` (~1.815 linhas)

### 8.1 Uso Básico

```python
from elysium_sdk import Client, LoRAConfig, DatasetConfig

client = Client(api_key="elk_...", base_url="http://127.0.0.1:5000")

# Treinamento com configs tipadas
job = client.train(
    model_id="meta-llama/Llama-2-7b-hf",
    dataset=DatasetConfig(path="tatsu-lab/alpaca", split="train"),
    lora=LoRAConfig(r=16, alpha=32),
    epochs=3
)

# Monitorar progresso (SSE streaming)
for event in job.stream():
    print(f"Step {event.step}: loss={event.loss:.4f}")

# Download do modelo treinado
job.wait()
job.download("./output/")
```

### 8.2 Métodos do Client

| Método | Função |
|--------|--------|
| `train()` | Treinamento com dataclasses tipadas |
| `launch()` | Criação low-level de job |
| `get_job(id)` | Status/métricas do job |
| `list_jobs()` | Enumerar jobs |
| `cancel_job(id)` | Cancelar job |
| `download_job_output(id, dir)` | Download do modelo |
| `upload_dataset(path)` | Upload de dados |
| `estimate_cost(model, epochs)` | Predição de custo |
| `stream_progress(id)` | Generator de progresso |
| `stream_progress_sse(id)` | SSE streaming real-time |
| `get_account_balance()` | Saldo da carteira |

### 8.3 Configs Tipadas

| Config | Campos Principais |
|--------|-------------------|
| `LoRAConfig` | r, alpha, dropout, use_rslora, use_dora |
| `DatasetConfig` | path, split, column_mapping, streaming |
| `PreTrainingConfig` | sequence_packing, deduplication, eval_dataset |
| `SchedulerConfig` | type (cosine/linear/polynomial), warmup |
| `ExportConfig` | format (SafeTensors/GGUF), push_to_hub |
| `PipelineConfig` | activation_compression, redundancy |

---

## 9. Banco de Dados

**Arquivo:** `elysium_db.py` (~2.444 linhas)

### 9.1 Arquitetura

- **Primário:** PostgreSQL com `ThreadedConnectionPool`
- **Fallback:** SQLite com `threading.RLock`
- **Auto-detecção:** Tenta Postgres; se `DATABASE_URL` ausente ou falha → SQLite
- **Adaptação de queries:** `_fix_query()` traduz `%s` → `?`, `SERIAL` → `AUTOINCREMENT`

### 9.2 Schema (28+ tabelas)

**Gestão de Usuários:**
- `users` — email, password_hash, wallet_id, balance, verification
- `node_users` — Tabela separada para worker nodes
- `user_subscriptions` — Stripe (customer_id, subscription_id, gpu_hours_used)

**Workers:**
- `workers` — worker_id, last_seen, balance, total_steps, hardware, region, public_key

**Jobs:**
- `client_jobs` — job_id, wallet_id, model, dataset, status, progress, loss, gpu_hours
- `job_logs` — Log persistente (job_id, timestamp, message)

**Financeiro:**
- `transactions` — wallet_id, amount, timestamp, description
- `withdrawals` — wallet_id, address, amount, status, tx_hash
- `billing_plans` — Definições de planos

**Features Avançadas:**
- `experiments` — Tracking de experimentos
- `tuning_jobs` / `tuning_trials` — Busca de hiperparâmetros
- `model_registry` — Modelos treinados (versões, metadata)
- `model_monitors` — Monitoramento em produção
- `api_keys` — Chaves de API (hash, user, expiry)
- `webhooks` — Event hooks do usuário
- `notifications` — Notificações do sistema
- `cloud_accounts` — Credenciais cloud (criptografadas ChaCha20)

---

## 10. Motor de Inferência

**Arquivo:** `elysium_inference.py` (~674 linhas)

### 10.1 Funcionalidades

- **OpenAI-compatible:** `/api/v1/chat/completions`, `/api/v1/models`
- **Streaming:** Token-by-token via `TextIteratorStreamer` em thread background
- **Rate limiting:** Por wallet, por plano (free: 10/min, pro: 100/min, enterprise: 1000/min)
- **Auto-detect device:** CUDA (fp16) / CPU (fp32)

### 10.2 Classes

| Classe | Função |
|--------|--------|
| `ModelRegistry` | Registro thread-safe de modelos deployed |
| `InferenceEngine` | Load/generate/stream/unload de modelos |
| `_RateLimiter` | Sliding window por wallet |

### 10.3 Billing por Token

- Input: $5 / 1M tokens
- Output: $8 / 1M tokens
- Worker share: 70%

---

## 11. Dashboard React

**Diretório:** `dashboard/` (100+ arquivos TypeScript)

### 11.1 Tech Stack Frontend

| Tecnologia | Versão | Uso |
|------------|--------|-----|
| React | 18.3.1 | UI framework |
| TypeScript | 5.6 | Type safety |
| Vite | 6.0.3 | Build tool |
| Tailwind CSS | 3.4.16 | Styling |
| Zustand | 5.0.2 | State management |
| React Query | 5.62.0 | Server state |
| React Router | 6.28.0 | Routing |
| Framer Motion | 11.15.0 | Animações |
| Recharts | 2.15.0 | Gráficos |
| Lucide React | 0.468 | Ícones |
| Stripe React | 5.6.0 | Pagamentos |

### 11.2 Páginas (18)

| Rota | Página | Funcionalidade |
|------|--------|----------------|
| `/` | Dashboard | Jobs ativos, créditos, nodes online, ações rápidas |
| `/train` | Train | Wizard 3 steps: modelo → dataset → review & treinar |
| `/jobs` | Jobs | Lista com filtros (All/Active/Completed/Failed), busca |
| `/jobs/:id` | JobDetail | Métricas real-time (SSE), logs, workers, custos |
| `/models` | Models | Registry Kanban (draft/trained/deployed) |
| `/models/:id` | ModelDetail | Métricas, versões, config, card |
| `/models/playground` | Playground | Teste interativo de inferência (texto, visão, áudio) |
| `/datasets` | Datasets | Upload, import (HF, cloud), preview, conversão |
| `/experiments` | Experiments | Tracking e comparação de experimentos |
| `/tuning` | Tuning | Interface de otimização de hiperparâmetros |
| `/monitoring` | Monitoring | Drift detection, alertas, gauges |
| `/pipelines` | Pipelines | Builder visual de pipelines ML (DAG) |
| `/ab-testing` | ABTesting | Configuração e resultados de A/B tests |
| `/fairness` | Fairness | Métricas de fairness e bias |
| `/billing` | Billing | Planos, créditos, invoices, spending limits |
| `/login` | Login | Autenticação (email/senha) |

### 11.3 State Management (Zustand)

| Store | Chave localStorage | Dados |
|-------|---------------------|-------|
| `auth` | `elysium-auth` | token, user (email, wallet, balance, plan) |
| `ui` | `sidebar-collapsed:{wallet}` | sidebar, settingsOpen, tabs |
| `chat` | `elysium-chat:{wallet}` | messages[], isOpen, isLoading |
| `settings` | `elysium-settings:{wallet}` | theme, language, notifications |

### 11.4 API Client

**Base:** `/api` (proxied para `http://127.0.0.1:5000` em dev)

**Auth:** Header `X-API-Key: {token}` em toda request

**20 módulos de API:** jobs, inference, datasets, models, registry, billing, account, notifications, keys, settings, cloud-accounts, experiments, tuning, pipelines, monitoring, fairness, ab_testing, energy, knowledge, swarm

### 11.5 Design System

- **Tema:** Dark mode padrão, toggle light/dark/auto
- **Paleta:** Gradiente brand green→cyan (#10b981 → #06b6d4)
- **Superfícies:** Layers escuros (#0a0b10 → #2a2c38)
- **Tipografia:** Inter (sans), Space Grotesk (display), JetBrains Mono (mono)
- **Sombras:** Glow effects com brand colors
- **Animações:** Framer Motion (page transitions, microinteractions)

### 11.6 i18n

- Idiomas: Português (pt) + English (en)
- Hook: `useTranslation()` → lê `settings.language`
- 21KB de traduções organizadas por feature

---

## 12. Aplicativo Desktop

**Arquivo:** `elysium_app.py` (~3.000 linhas)

### 12.1 Tabs do Aplicativo

| Tab | Funcionalidade |
|-----|----------------|
| Login | Autenticação (email/senha) |
| Dashboard | Earnings chart, worker status, quick actions |
| Hardware | GPU/CPU monitoring (temp, VRAM, utilização) |
| Wallet | Saldo, transações, formulário de saque |
| Terminal | Logs do node subprocess em tempo real |
| Settings | GPU limits, auto-restart, rede preferida |

### 12.2 Background Threads

| Thread | Função |
|--------|--------|
| `AuthWorker` | HTTP assíncrono (login, register) |
| `NodeThread` | Spawna `elysium_node.py`, monitora logs |
| `PollThread` | Fetch periódico de status do worker |
| `HardwareThread` | Monitora GPU/CPU/RAM via psutil + nvidia-smi |
| `ConnectionChecker` | Testa conectividade com master |
| `DownloadWorker` | Downloads com barra de progresso |

### 12.3 Widgets Customizados

- `ModernCard` — Frame arredondado com sombra
- `EarningsChart` — Gráfico de earnings (matplotlib-style)
- `MiniSparkline` — Time-series compacto
- `AuthInput`/`AuthButton` — Form controls estilizados
- `SidebarButton` — Botões de navegação

---

## 13. Rotas — routes/

**Diretório:** `routes/` (23 Flask blueprints)

### 13.1 Categorias

#### Autenticação (3 arquivos)
- **auth.py** — Registro, verificação email, login, logout, referral
- **node_auth.py** — Auth separada para GPU providers (desktop app)
- **dashboard_api.py** — Login do dashboard, gestão de conta

#### Dados (2 arquivos)
- **datasets.py** — Upload, preview, conversão (CSV/JSON/JSONL/Parquet), import HF/cloud, filtering, splitting
- **cloud_accounts.py** — OAuth (HuggingFace, Google Cloud), credenciais criptografadas (ChaCha20-Poly1305)

#### Treinamento & Modelos (4 arquivos)
- **registry.py** — Versionamento, promoção (draft→staging→production), deploy, comparação
- **tuning.py** — Otimização de hiperparâmetros (Bayesian, random, grid)
- **fairness.py** — Detecção de bias, métricas de fairness
- **checkpoints.py** — Armazenamento e recuperação de checkpoints

#### Monitoramento (3 arquivos)
- **monitoring.py** — Data drift detection, alertas, baseline capture
- **ab_testing.py** — A/B testing, traffic splitting, métricas por variante
- **experiments.py** — Tracking de experimentos com histórico de métricas

#### Features Avançadas (5 arquivos)
- **ai_chat.py** — Assistente AI com 22 tipos de ação (create_job, estimate_cost, etc.)
- **inference_mesh.py** — Gateway OpenAI-compatible para inferência distribuída
- **knowledge.py** — Busca vetorial de skills & marketplace
- **energy.py** — Custos energéticos, ranking de workers verdes
- **swarm.py** — Sistema multi-expert AGI

#### Worker & Admin (3 arquivos)
- **worker.py** — APIs de worker (heartbeat, tasks, gradientes), circuit breaker
- **admin.py** — Dashboard admin (workers, ban, jobs, system info)
- **billing.py** — Stripe Elements, payment methods, catálogo de planos

#### API Pública (2 arquivos)
- **api_v1.py** — API pública (SDK), webhooks, notificações SSE
- **features.py** — SSE real-time events, validação de datasets

#### Pipelines (1 arquivo)
- **pipelines.py** — DAG visual (Dataset → Train → Evaluate → Deploy)

---

## 14. Serviços — services/

**Diretório:** `services/` (35 módulos)

### 14.1 Infraestrutura Core

| Serviço | Função |
|---------|--------|
| `state.py` | Estado global mutable (CURRENT_MISSION, CLIENT_JOBS, TRAINING_METRICS) |
| `scheduler.py` | TaskQueue com Redis fallback, lease tracking, auto-reaper |
| `auth_helpers.py` | `resolve_user(db)` — X-API-Key → session fallback |
| `circuit_breaker.py` | Isolamento de falhas: CLOSED → OPEN → HALF_OPEN |

### 14.2 Inference & Otimização

| Serviço | Função |
|---------|--------|
| `inference_mesh.py` | Mesh distribuída: registro de workers, seleção least-connections, proxy de requests |
| `semantic_cache.py` | Cache two-tier: hash exato + similaridade coseno (all-MiniLM-L6-v2) |
| `cascade_router.py` | Roteamento por complexidade: simple→small model, complex→large model |
| `speculative_decode.py` | Draft-verify: modelo draft (1-3B) gera k tokens, target verifica (2-3x speedup) |

### 14.3 Treinamento & ML

| Serviço | Função |
|---------|--------|
| `tuning_engine.py` | Optuna-based Bayesian optimization |
| `fairness_engine.py` | Demographic parity, equalized odds, disparate impact |
| `ab_router.py` | Traffic splitting A/B, métricas por variante |
| `pipeline_engine.py` | Executor de DAG ML (templates: fine-tune-deploy, train-evaluate) |
| `experiment_tracker.py` | Comparação de experimentos, histórico de métricas |

### 14.4 Sistemas Agentes

| Serviço | Função |
|---------|--------|
| `swarm_agi.py` | Orquestrador multi-expert AGI (lifecycle: INIT→TRAINING→READY→STALE→RETIRED) |
| `expert_router.py` | Roteamento para melhor expert (keyword/domain matching, feedback learning) |
| `knowledge_bank.py` | Marketplace de skills vetoriais (modelos reutilizáveis) |
| `continuous_learning.py` | Adaptação contínua 24/7 (LoRA incremental) |

### 14.5 Infraestrutura & Observabilidade

| Serviço | Função |
|---------|--------|
| `health.py` | Health checker (heartbeat timeout) |
| `audit.py` | Audit logging (compliance) |
| `monitor_worker.py` | Data drift detection (KS test, Jensen-Shannon) |
| `webhook_dispatcher.py` | Entrega assíncrona de webhooks (HMAC-SHA256) |
| `tracing.py` | Distributed tracing (OpenTelemetry-compatible) |
| `payments.py` | Stripe + web3 (Polygon/Solana) |
| `energy_scheduler.py` | Scheduling green energy, carbon-aware ranking |
| `dht.py` | DHT para peer discovery (Chord/Kademlia-style) |
| `ha.py` | High-availability (Raft consensus) |
| `multi_gpu.py` | DeepSpeed config generation |
| `privacy.py` | Differential privacy, secure aggregation |

---

## 15. Inference Mesh

### 15.1 Arquitetura

```
Client Request
    ↓
POST /v1/chat/completions
    ↓
┌─────────────────┐
│ SemanticCache    │ → Hit? Retorna cache (hash + embedding similarity 0.92)
└────────┬────────┘
         ↓ Miss
┌─────────────────┐
│ CascadeRouter   │ → Classifica complexidade → seleciona tier de modelo
└────────┬────────┘
         ↓
┌─────────────────┐
│ InferenceMesh   │ → Least-connections round-robin → seleciona worker
└────────┬────────┘
         ↓
┌─────────────────┐
│ Worker (els serve)│ → Speculative decoding (draft 1-3B + verify 7B+)
└────────┬────────┘
         ↓
Response (stream SSE ou JSON)
    +
Billing: $5/1M input, $8/1M output (70% worker, 30% plataforma)
```

### 15.2 Workers de Inferência

- Node `--mode inference` ou `--mode both`
- Subprocess `els serve --model <path> --port <port>`
- Heartbeat carrega: `worker_mode`, `inference_port`, `inference_models`
- Health check a cada 5 polls

---

## 16. Sistema de Billing e Pagamentos

### 16.1 Modelo de Créditos

- Usuários compram créditos (Stripe) ou ganham no plano
- Jobs deduzidos upfront baseado em estimativa
- Workers pagos por step durante treinamento
- Reconciliação no final: refund se estimativa > real
- Inference: billing por token (deduct + credit worker)

### 16.2 Pricing

| Plano | $/GPU-hora | Max Modelo | GPU Horas/mês |
|-------|-----------|------------|---------------|
| Free | $0.60 | 1B params | Limitado |
| Starter | $0.45 | 7B params | Incluído no plano |
| Pro | $0.35 | 70B params | Incluído no plano |
| Enterprise | $0.25 | Ilimitado | Negociável |

### 16.3 Pagamentos a Workers

- `WORKER_POOL_FRACTION = 0.70` (70% para workers)
- `PLATFORM_MARGIN = 0.30` (30% plataforma)
- Payout semanal automático (segunda 6h UTC)
- Min payout: $1.00
- Redes: Polygon (USDT) ou Solana

### 16.4 Stripe Integration

- Checkout session para compra de créditos
- Webhook handler para confirmação de pagamento
- Stripe Elements para card-on-file (sem redirect)
- SetupIntent para payment methods

---

## 17. Segurança e Privacidade

### 17.1 Autenticação Multi-Camada

| Método | Uso | Detalhes |
|--------|-----|----------|
| mTLS | Worker ↔ Master | Ed25519 keypair, challenge-response, certificados |
| HMAC Token | Worker requests | 32-byte hex, header X-Worker-Token |
| JWT | Sessões web | ELYSIUM_SECRET_KEY |
| API Key | SDK/Dashboard | Prefixo `elk_`, hash SHA256 no DB |
| Session | Flask | Cookie-based, flask.session |
| Argon2id | Senhas | Password hashing resistente a GPU |

### 17.2 Níveis de Privacidade

| Nível | Proteções |
|-------|-----------|
| Standard | Sem proteções extras |
| High | E2E encryption (X25519/ChaCha20) + DP (ε=8) |
| Maximum | E2E + DP + secure aggregation + tokenização no master |

### 17.3 Criptografia

- **E2E Key Exchange:** X25519 Diffie-Hellman
- **Dados em trânsito:** ChaCha20-Poly1305 AEAD
- **Gradientes:** HMAC-SHA256 para integridade
- **Credenciais cloud:** ChaCha20-Poly1305 com wallet_id como contexto AEAD
- **OAuth state:** Tokens criptografados com TTL de 10 min

### 17.4 Tolerância Bizantina

- Agregação de gradientes: trimmed mean (remove outliers por norma L2)
- Detecção de outliers no pipeline de agregação
- Circuit breaker para workers com falhas repetidas (5 falhas em 300s → ban)

---

## 18. Treinamento Distribuído

### 18.1 Modos de Treinamento

#### Work-Stealing (Padrão)
- Tarefas em fila central (TaskQueue)
- Workers rápidos roubam tarefas de workers lentos
- Balanceamento automático de carga
- Endpoints: `/get_task/`, `/steal_work/`, `/accept_steal`

#### DiLoCo (Distributed Local Clustering)
- SGD local + loop externo de otimização
- GaLore rank reduction para comunicação eficiente
- Parâmetros: `inner_steps`, `outer_lr`, `outer_momentum`, `galore_rank`
- Sync: `/api/diloco/sync`, `/api/diloco/params/`

#### SWARM Pipeline-Parallel
- Distribui camadas do modelo entre workers (partição vertical)
- Reduz requisito de memória por worker
- `SwarmTopologyManager` constrói assignment por latência/bandwidth
- Config por worker: `job_config_{worker_id}.json`

#### Hierarchical Aggregation
- Coordenadores regionais agregam gradientes antes de enviar ao master
- Reduz bottleneck do master
- Auto-eleição de coordenador por região

### 18.2 Checkpoint Management

- Checkpoints versionados por step
- Auto-merge quando ≥2 workers reportam
- Recuperação automática de falhas (load último checkpoint)
- Compressão zlib + opcional criptografia E2E

---

## 19. CI/CD e Infraestrutura

### 19.1 GitHub Actions Pipeline

```yaml
Triggers: push (main/develop), PR (main)

Jobs:
1. Lint (flake8 + bandit) → parallel →
2. Tests (Python 3.10/3.11/3.12, coverage ≥60%)
3. Security (safety + bandit scan)
4. Build Verification (imports + structure)
5. PyPI Publish (on version tags v*)
```

### 19.2 Build Pipeline (Windows)

```
Stage 1: Geração de ícones (Pillow → .ico)
Stage 2: PyInstaller → ElysiumNode.exe
Stage 3: Inno Setup → ElysiumSetup.exe (installer)
```

### 19.3 Execução Local

```bash
# Master (Windows)
ELYSIUM_TEST=1 PYTHONIOENCODING=utf-8 PYTHONUNBUFFERED=1 python elysium_master.py

# Node
PYTHONIOENCODING=utf-8 PYTHONUNBUFFERED=1 python elysium_node.py --master_url http://127.0.0.1:5000

# Dashboard (dev)
cd dashboard && npm run dev  # porta 3000, proxy para :5000

# Dashboard (build)
cd dashboard && npm run build  # output: ../static/dashboard/
```

---

## 20. Stack Tecnológico

### Backend
| Tecnologia | Uso |
|------------|-----|
| Python 3.10+ | Linguagem principal |
| Flask | Web server / API |
| PostgreSQL | Banco de dados (produção) |
| SQLite | Banco de dados (desenvolvimento) |
| Redis | Cache, task queue (opcional) |
| PyTorch | Framework ML |
| Transformers | Modelos pré-treinados |
| PEFT | LoRA/QLoRA adapters |
| TRL | RL training (DPO, PPO) |
| bitsandbytes | Quantização 4-bit/8-bit |

### Frontend
| Tecnologia | Uso |
|------------|-----|
| React 18 | UI framework |
| TypeScript | Type safety |
| Vite 6 | Build tool |
| Tailwind CSS 3.4 | Styling |
| Zustand 5 | State management |
| React Query 5 | Server state |
| Framer Motion | Animações |
| Recharts | Gráficos |
| Stripe.js | Pagamentos |

### Desktop
| Tecnologia | Uso |
|------------|-----|
| PyQt5 | GUI framework |
| psutil | System monitoring |
| PyInstaller | Bundling |
| Inno Setup | Windows installer |

### Segurança
| Tecnologia | Uso |
|------------|-----|
| Ed25519/X25519 | Keypairs / key exchange |
| ChaCha20-Poly1305 | Criptografia simétrica |
| HMAC-SHA256 | Integridade de dados |
| JWT | Tokens de sessão |
| Argon2id | Password hashing |
| Stripe | Pagamentos seguros |

### Infraestrutura
| Tecnologia | Uso |
|------------|-----|
| GitHub Actions | CI/CD |
| Prometheus | Métricas |
| SSE | Real-time events |
| Stripe Webhooks | Payment events |
| Windows Job Objects | Sandbox (Windows) |
| cgroups v2 / seccomp | Sandbox (Linux) |

---

## Estatísticas do Codebase

| Componente | Arquivos | Linhas Estimadas |
|------------|----------|------------------|
| Master Server | 1 | ~9.630 |
| Worker + Runner + Sandbox | 3 | ~5.246 |
| Database Layer | 1 | ~2.444 |
| Inference Engine | 1 | ~674 |
| SDK | 1 | ~1.815 |
| Desktop App | 1 | ~3.000 |
| ML Library (els/) | 14 | ~5.000 |
| Routes | 23 | ~12.000 |
| Services | 35 | ~15.000 |
| Dashboard (TS/TSX) | 100+ | ~20.000 |
| Tests | 18 | ~5.000 |
| Website | 10+ | ~3.000 |
| **Total Estimado** | **200+** | **~83.000** |
