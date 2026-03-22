# ELYSIUM — PLANO DE IMPLEMENTAÇÃO: 6 INOVAÇÕES

> Blueprint técnico completo. Cada item mapeia para arquivos, classes e funções específicas.
> Estimativa total: ~12 semanas (3 meses) com 1 dev full-time.

---

## VISÃO GERAL DAS FASES

```
FASE 1 (Semanas 1-3):  FUNDAÇÃO — BitNet 1.58-bit + CPU Training
FASE 2 (Semanas 3-5):  ALGORITMOS — Evolutionary Strategies + Forward-Forward
FASE 3 (Semanas 5-7):  KNOWLEDGE BANK — Skill Vectors + Model Merging
FASE 4 (Semanas 7-9):  INFRAESTRUTURA — Energy Arbitrage + Speculative SGD
FASE 5 (Semanas 9-11): SWARM AGI — Multi-Expert Router + Continuous Learning
FASE 6 (Semanas 11-12): INTEGRAÇÃO — Dashboard, SDK, Contributor App
```

```
Dependências entre fases:

  FASE 1 ──→ FASE 2 ──→ FASE 5
    │           │           ↑
    │           ▼           │
    └──→ FASE 3 ──→ FASE 6 │
    │                       │
    └──→ FASE 4 ────────────┘
```

---

## FASE 1: BITNET 1.58-BIT TRAINING + CPU SUPPORT (Semanas 1-3)

### Objetivo
Treinar modelos com pesos ternários {-1, 0, +1}, reduzindo VRAM em ~10x e
habilitando treinamento em CPUs e hardware sem tensor cores.

### 1.1 — BitLinear Layer (NOVO)

**Arquivo:** `els/bitnet.py` (novo, ~400 linhas)

```python
# Componentes a implementar:

class BitLinear(nn.Module):
    """
    Substituto drop-in para nn.Linear.
    Pesos armazenados em float durante treino, quantizados para {-1,0,+1} no forward.

    Ref: "The Era of 1-bit LLMs" (Microsoft Research, 2024)
         "BitNet b1.58" — Ma et al.
    """
    def __init__(self, in_features, out_features, bias=False, num_groups=1):
        # Pesos master em float32 (para gradient updates)
        # Escala por grupo (num_groups para per-channel quantization)

    def weight_quant(self, w):
        """
        Absmean quantization:
          1. scale = mean(|w|)
          2. w_scaled = w / scale
          3. w_ternary = round(clip(w_scaled, -1, 1))  → {-1, 0, +1}
          4. Retorna (w_ternary, scale) para dequant no backward via STE
        """

    def activation_quant(self, x):
        """
        Absmax quantization para ativações (int8):
          1. scale = max(|x|) / 127
          2. x_quant = round(clip(x / scale, -128, 127))
          3. Retorna (x_quant, scale)
        """

    def forward(self, x):
        """
        1. Quantize weights → ternary
        2. Quantize activations → int8
        3. Matmul com inteiros (torch.matmul ou custom kernel)
        4. Rescale output: y = (x_quant @ w_ternary) * scale_x * scale_w
        5. RMSNorm pré-camada (SubLN architecture do BitNet)
        """

class BitRMSNorm(nn.Module):
    """RMS Normalization antes de cada BitLinear (SubLN pattern)."""

class BitNetConfig:
    """
    Configuração para BitNet training:
    - num_groups: grupos para per-channel quantization (default: 1)
    - activation_bits: 8 (int8) ou 4 (experimental)
    - use_ste: Straight-Through Estimator para backprop (default: True)
    - warmup_steps: steps em full precision antes de ativar quantization
    """
```

**Testes:** `tests/test_bitnet.py`
- Test forward/backward shape consistency
- Test quantization round-trip error
- Test gradient flow (STE não bloqueia gradients)
- Benchmark: BitLinear vs nn.Linear speed em CPU e GPU

### 1.2 — Integração BitNet no Pipeline de Treino

**Arquivo:** `els/llm.py` (modificar)

```python
# Adicionar em load_model():
def load_model(model_name, ..., quantization='auto', bitnet=False, bitnet_config=None):
    """
    Novo parâmetro: bitnet=True
    Quando ativo:
      1. Carrega modelo normalmente
      2. Chama convert_to_bitnet(model, config) que substitui todos nn.Linear por BitLinear
      3. Se bitnet_config.warmup_steps > 0, inicia em float e converte após warmup
    """

# Nova função:
def convert_to_bitnet(model, config=None):
    """
    Percorre model.named_modules() e substitui nn.Linear → BitLinear.
    Preserva: embedding layers, LM head, normalization layers.
    Converte: attention (q/k/v/o proj), MLP (gate/up/down proj).

    Retorna modelo com ~10x menos VRAM efetivo no forward pass.
    """

# Modificar auto_batch_size():
def auto_batch_size(max_seq_length, bitnet=False):
    """
    Com BitNet, forward usa ~10x menos VRAM → batch size pode ser 5-10x maior.
    Ajustar heurística de VRAM livre.
    """
```

**Arquivo:** `elysium_runner.py` (modificar)

```python
# Em run_work_stealing() e run_diloco(), adicionar:
bitnet_enabled = config.get('bitnet', False)
bitnet_config = config.get('bitnet_config', {})

if bitnet_enabled:
    from els.bitnet import BitNetConfig, convert_to_bitnet
    bc = BitNetConfig(**bitnet_config)
    model = convert_to_bitnet(model, bc)
    log(f"[BitNet] Model converted to 1.58-bit. VRAM saved: ~{vram_saved}MB")
```

**Arquivo:** `services/job_executor.py` (modificar)

```python
# Em execute_client_job(), propagar bitnet config:
job_config['bitnet'] = job.get('bitnet', False)
job_config['bitnet_config'] = job.get('bitnet_config', {})
```

### 1.3 — CPU Training Backend

**Arquivo:** `els/cpu_training.py` (novo, ~200 linhas)

```python
class CPUTrainingConfig:
    """
    Configurações otimizadas para treino em CPU:
    - num_threads: torch.set_num_threads() (default: auto-detect)
    - use_mkl: Intel MKL acceleration (auto-detect)
    - use_openmp: OpenMP parallelism
    - memory_limit_gb: máximo de RAM a usar
    - swap_offload: usar disco como extensão de memória para modelos grandes
    """

def optimize_for_cpu(model, config=None):
    """
    1. Move modelo para CPU
    2. Converte para channels_last memory format
    3. Aplica torch.compile() com backend 'inductor' (CPU-optimized)
    4. Se Intel CPU: aplica IPEX (Intel Extension for PyTorch) optimizations
    5. Se BitNet: substitui matmuls por operações inteiras otimizadas
    """

def cpu_int8_matmul(x_int8, w_ternary, scale_x, scale_w):
    """
    Matmul otimizada para CPU com pesos ternários:
    - Decompõe w_ternary em mask_pos (w==1) e mask_neg (w==-1)
    - y = x @ mask_pos - x @ mask_neg  (soma/subtração, sem multiplicação)
    - Escala: y = y * scale_x * scale_w

    Isso é ~10x mais rápido que float matmul em CPU porque
    elimina todas as multiplicações de ponto flutuante.
    """
```

**Arquivo:** `elysium_node.py` (modificar)

```python
# Em hardware detection, adicionar CPU-only mode:
class WorkerCapabilities:
    """
    Expandir para reportar:
    - gpu_available: bool
    - cpu_cores: int
    - cpu_model: str (para detectar AVX512, AMX, etc.)
    - ram_total_gb: float
    - has_mkl: bool
    - has_ipex: bool
    - estimated_cpu_tflops: float
    - supported_modes: ['gpu_fp16', 'gpu_int8', 'cpu_fp32', 'cpu_bitnet']
    """

# Na seleção de modo de treino:
def select_training_mode(capabilities, job_config):
    """
    Se GPU disponível e VRAM suficiente: GPU training (padrão)
    Se GPU disponível mas VRAM insuficiente: GPU BitNet
    Se CPU-only com BitNet enabled: CPU BitNet training
    Se CPU-only sem BitNet: rejeitar job ou CPU fp32 para modelos pequenos
    """
```

### 1.4 — Compressão de Gradientes para BitNet

**Arquivo:** `training/diloco_compression.py` (modificar)

```python
# Adicionar quantização ternária para pseudo-gradients BitNet:

def quantize_ternary(pseudo_grad):
    """
    Para modelos BitNet, pseudo-gradients também são sparse/ternary.
    Compressão:
      1. Absmean threshold
      2. Mapear para {-1, 0, +1} com escala
      3. Pack: 16 valores ternários em 1 int32 (2 bits cada, com bitpacking)
      4. zlib compress

    Resultado: ~100x compressão vs float32 (vs ~4x do int8 atual)
    """

def dequantize_ternary(data, scales, shapes, device):
    """Reconstituir pseudo-gradients ternários."""

# Adicionar seleção automática de compressão:
def auto_compress(pseudo_grad, model_type='float'):
    """
    model_type='float' → quantize_int8 (4x)
    model_type='bitnet' → quantize_ternary (100x)
    model_type='mixed' → per-layer adaptive
    """
```

### Entregáveis Fase 1
- [ ] `els/bitnet.py` — BitLinear, BitRMSNorm, BitNetConfig, convert_to_bitnet
- [ ] `els/cpu_training.py` — CPUTrainingConfig, optimize_for_cpu, cpu_int8_matmul
- [ ] `els/llm.py` — Parâmetro bitnet em load_model, auto_batch_size ajustado
- [ ] `elysium_runner.py` — Suporte bitnet em work_stealing e diloco modes
- [ ] `elysium_node.py` — WorkerCapabilities expandido, select_training_mode
- [ ] `training/diloco_compression.py` — quantize_ternary, auto_compress
- [ ] `services/job_executor.py` — Propagar bitnet config
- [ ] `tests/test_bitnet.py` — Unit tests para todas as classes
- [ ] `tests/test_cpu_training.py` — Benchmarks CPU vs GPU

---

## FASE 2: ALGORITMOS ALTERNATIVOS (Semanas 3-5)

### Objetivo
Implementar Evolutionary Strategies e Forward-Forward como alternativas ao
backpropagation, habilitando treinamento zero-comunicação em hardware heterogêneo.

### 2.1 — Evolutionary Strategies Engine (NOVO)

**Arquivo:** `training/evolutionary_engine.py` (novo, ~500 linhas)

```python
class EvolutionaryConfig:
    """
    population_size: int = 100        # mutações por geração
    sigma: float = 0.02               # desvio padrão das perturbações
    learning_rate: float = 0.01       # step size
    antithetic: bool = True           # usar pares antitéticos (reduz variância 2x)
    fitness_shaping: bool = True      # rank-based fitness (reduz outlier impact)
    weight_decay: float = 0.005       # L2 regularization
    max_generations: int = 1000
    elite_ratio: float = 0.1         # top 10% sobrevivem sem mutação
    adaptive_sigma: bool = True       # sigma se adapta com base em progresso
    """

class EvolutionaryEngine:
    """
    Natural Evolution Strategies (NES) adaptado para LLM fine-tuning.

    Workflow por geração:
      1. Master gera N seeds aleatórias (cada seed = ~32 bytes)
      2. Cada worker recebe: modelo_base + seed
      3. Worker aplica perturbação: model_i = model_base + sigma * noise(seed_i)
      4. Worker avalia fitness: loss no dataset local
      5. Worker retorna: (seed_i, fitness_i)  ← APENAS 40 bytes!
      6. Master agrega: weighted_gradient = sum(fitness_i * noise(seed_i)) / N
      7. Master atualiza: model = model - lr * weighted_gradient

    Comunicação total por geração: N × 40 bytes ≈ 4KB para 100 workers
    vs DiLoCo: N × model_size ≈ N × 28MB = 2.8GB para 100 workers
    """

    def __init__(self, model, config, evaluator_fn):
        self.model = model
        self.config = config
        self.evaluate = evaluator_fn
        self.param_vector = parameters_to_vector(model)
        self.optimizer = AdamOptimizer(len(self.param_vector), config.learning_rate)

    def generate_seeds(self, generation):
        """Gera N seeds determinísticas para esta geração."""

    def apply_perturbation(self, seed):
        """
        Dado um seed, gera perturbação determinística.
        Usa SharedNoiseTable para evitar gerar/armazenar vetores gigantes.
        Memória: O(1) ao invés de O(params × population).
        """

    def evaluate_perturbation(self, seed, dataset):
        """
        1. Salva pesos atuais
        2. Aplica perturbação com seed
        3. Avalia loss em minibatch do dataset
        4. Restaura pesos
        5. Retorna (seed, fitness)
        """

    def aggregate_fitnesses(self, results):
        """
        Recebe lista de (seed, fitness) de todos os workers.

        1. Rank-based fitness shaping (normaliza para evitar outliers)
        2. Se antithetic: combina fitness+ e fitness- de cada par
        3. Computa gradiente estimado: g = (1/N*sigma) * sum(F_i * noise_i)
        4. Aplica ao optimizer: model -= optimizer.step(g)
        """

    def generation_step(self, worker_results):
        """Executa um passo completo de evolução."""

class SharedNoiseTable:
    """
    Tabela pré-computada de ruído gaussiano (~250MB).
    Cada seed é um índice nesta tabela.
    Todos os workers compartilham a mesma tabela (carregam na inicialização).
    Gerar perturbação = slice da tabela, O(1) memória extra.

    Ref: OpenAI "Evolution Strategies as a Scalable Alternative to RL" (2017)
    """

    def __init__(self, size=250_000_000, seed=42):
        self.noise = np.random.RandomState(seed).randn(size).astype(np.float32)

    def get(self, index, length):
        return self.noise[index:index+length]
```

**Arquivo:** `elysium_runner.py` (modificar)

```python
# Adicionar novo modo de execução:
def run_evolutionary(config):
    """
    Modo 'evolutionary':
    1. Recebe modelo base + lista de seeds do master
    2. Para cada seed:
       a. Aplica perturbação
       b. Avalia fitness (forward pass only, sem backward)
       c. Se antithetic: avalia perturbação negativa também
    3. Retorna lista de (seed, fitness) ao master
    4. Recebe modelo atualizado do master
    5. Repete

    Vantagens:
    - Sem backward pass → 60% menos memória
    - Sem sincronização de gradientes → comunicação mínima
    - Embarassingly parallel → escala linear com workers
    - Tolerante a falhas → worker caiu? Perde 1 avaliação de N
    """
```

**Arquivo:** `elysium_master.py` (modificar)

```python
# Novos endpoints para evolutionary training:

@app.route('/api/evo/seeds/<job_id>', methods=['GET'])
def api_evo_get_seeds(job_id):
    """Worker solicita seeds para avaliar."""

@app.route('/api/evo/fitness/<job_id>', methods=['POST'])
def api_evo_report_fitness(job_id):
    """Worker reporta (seed, fitness). Quando N resultados chegam, agrega."""

@app.route('/api/evo/model/<job_id>', methods=['GET'])
def api_evo_get_model(job_id):
    """Worker baixa modelo atualizado após agregação."""
```

### 2.2 — Forward-Forward Algorithm (NOVO)

**Arquivo:** `training/forward_forward_engine.py` (novo, ~350 linhas)

```python
class ForwardForwardConfig:
    """
    threshold: float = 2.0       # goodness threshold para separar pos/neg
    num_epochs_per_layer: int = 1 # épocas locais por camada
    optimizer_type: str = 'adam'
    layer_lr: float = 0.001      # LR por camada (pode variar)
    negative_data_strategy: str = 'mask_shuffle'  # como gerar dados negativos
    """

class ForwardForwardEngine:
    """
    Implementa o Forward-Forward Algorithm (Hinton, 2022).

    Conceito:
    - Cada camada tem sua própria função objetivo (goodness = sum(h²))
    - Dados positivos: goodness deve ser ALTA (> threshold)
    - Dados negativos: goodness deve ser BAIXA (< threshold)
    - Cada camada treina INDEPENDENTEMENTE

    Implicação para distribuição:
    - Camada 1 pode treinar no Nó A
    - Camada 2 pode treinar no Nó B
    - SEM comunicação durante treino
    - Cada nó só precisa dos dados e da sua camada
    """

    def __init__(self, model, config):
        self.layers = self._extract_trainable_layers(model)
        self.layer_optimizers = {
            name: create_optimizer(layer, config)
            for name, layer in self.layers.items()
        }

    def generate_negative_data(self, positive_batch, strategy='mask_shuffle'):
        """
        Estratégias para gerar dados negativos:
        1. 'mask_shuffle': embaralha labels/tokens dentro do batch
        2. 'random_replace': substitui tokens aleatoriamente
        3. 'hybrid': mix de ambas com probabilidade
        4. 'contrastive': usa outputs de outros batches como negativos
        """

    def train_layer(self, layer_name, positive_data, negative_data):
        """
        Treina uma camada específica:
        1. Forward positive → compute goodness → loss = max(0, threshold - goodness)
        2. Forward negative → compute goodness → loss = max(0, goodness - threshold)
        3. Total loss = positive_loss + negative_loss
        4. Backward (apenas nesta camada, não propaga para outras)
        5. Optimizer step
        """

    def distributed_train_step(self, batch, worker_layer_assignment):
        """
        Para treino distribuído:
        1. Cada worker recebe assignment de quais camadas treinar
        2. Worker computa forward até sua primeira camada assigned
        3. Treina suas camadas localmente
        4. Retorna: (layer_name, state_dict) para cada camada treinada

        Comunicação: apenas o state_dict das camadas treinadas
        (muito menor que gradients do modelo completo)
        """
```

### 2.3 — Hybrid Training Coordinator (NOVO)

**Arquivo:** `training/hybrid_coordinator.py` (novo, ~300 linhas)

```python
class HybridTrainingConfig:
    """
    Configuração para treino híbrido que combina múltiplos algoritmos:

    strategy: str = 'auto'  # 'auto', 'backprop_only', 'evo_only', 'ff_only', 'hybrid'

    # Thresholds para auto-selection:
    gpu_vram_threshold_gb: float = 8.0   # abaixo disso → BitNet ou CPU
    bandwidth_threshold_mbps: float = 10.0  # abaixo disso → evolutionary
    reliability_threshold: float = 0.95   # abaixo disso → async/evolutionary
    """

class HybridCoordinator:
    """
    Coordena treino usando diferentes algoritmos em diferentes nós.

    Auto-assignment:
    ┌──────────────────────────────────────────────────────────────┐
    │ Worker Specs          │ Algorithm Assigned                   │
    ├──────────────────────────────────────────────────────────────┤
    │ GPU ≥24GB, good BW    │ DiLoCo + Backprop (alta precisão)   │
    │ GPU 8-24GB, good BW   │ DiLoCo + BitNet Backprop            │
    │ GPU <8GB or CPU        │ Evolutionary (zero backprop)        │
    │ GPU any, bad BW       │ Evolutionary (mínima comunicação)   │
    │ GPU any, good BW, P2P │ Forward-Forward (layer-parallel)    │
    └──────────────────────────────────────────────────────────────┘

    Agregação hierárquica:
    1. Workers DiLoCo → pseudo-gradients → CheckpointManager
    2. Workers Evo → fitness scores → EvolutionaryEngine → gradient estimate
    3. Workers FF → layer state_dicts → merge per-layer
    4. HybridAggregator combina os 3 com pesos adaptativos
       (peso = precisão histórica de cada método)
    """

    def assign_algorithm(self, worker_capabilities):
        """Decide qual algoritmo cada worker usa."""

    def aggregate_hybrid(self, diloco_grads, evo_grads, ff_updates):
        """
        Combina updates de diferentes algoritmos:
        - diloco_grads: pseudo-gradients fp32/int8 (alta qualidade)
        - evo_grads: estimated gradients (mais noisy)
        - ff_updates: per-layer state dicts

        Weighted combination:
          α = trust_score(diloco_history)
          β = trust_score(evo_history)
          γ = trust_score(ff_history)

          combined = α*diloco + β*evo + γ*ff / (α+β+γ)
        """

    def update_trust_scores(self, validation_loss):
        """
        Após cada outer step, avalia qual método contribuiu mais
        para redução de loss. Ajusta pesos para próximo step.
        """
```

### Entregáveis Fase 2
- [ ] `training/evolutionary_engine.py` — EvolutionaryEngine, SharedNoiseTable
- [ ] `training/forward_forward_engine.py` — ForwardForwardEngine
- [ ] `training/hybrid_coordinator.py` — HybridCoordinator, auto-assignment
- [ ] `elysium_runner.py` — run_evolutionary(), run_forward_forward() modes
- [ ] `elysium_master.py` — /api/evo/* endpoints
- [ ] `training/__init__.py` — Exportar novos engines
- [ ] `tests/test_evolutionary.py` — Test convergence em toy problems
- [ ] `tests/test_forward_forward.py` — Test layer independence

---

## FASE 3: KNOWLEDGE BANK (Semanas 5-7)

### Objetivo
Sistema de reciclagem de conhecimento que permite novos treinos começarem
"80% prontos" usando representações aprendidas em treinos anteriores.

### 3.1 — Skill Vector Extraction (NOVO)

**Arquivo:** `services/knowledge_bank.py` (novo, ~600 linhas)

```python
class SkillVector:
    """
    Representa o 'conhecimento' aprendido em um treino específico.
    É essencialmente um LoRA delta categorizado por domínio.

    Atributos:
    - vector_id: str (UUID)
    - source_job_id: str
    - source_model: str (e.g., 'meta-llama/Llama-3-8B')
    - domain_tags: List[str] (e.g., ['portuguese', 'medical', 'qa'])
    - embedding: np.ndarray (representação vetorial para busca por similaridade)
    - lora_state_dict: Dict[str, Tensor] (os pesos LoRA delta)
    - metadata: dict (loss_final, dataset_info, training_steps, etc.)
    - quality_score: float (0-1, baseado em loss final vs baseline)
    - usage_count: int (quantas vezes foi reutilizado)
    - created_at: datetime
    """

class KnowledgeBank:
    """
    Banco de skill vectors com busca por similaridade.

    Storage: SQLite + filesystem (vectors) ou PostgreSQL + S3
    Index: FAISS para nearest-neighbor search
    """

    def __init__(self, storage_dir, db):
        self.storage_dir = storage_dir
        self.db = db
        self.index = self._load_or_create_faiss_index()

    def extract_skill_vector(self, job_id, model, base_model, dataset_info):
        """
        Após um treino completo:
        1. Computa delta = trained_model - base_model (ou extrai LoRA adapters)
        2. Analisa o dataset para extrair domain tags (auto-classificação)
        3. Gera embedding do skill vector (hash do delta + dataset features)
        4. Computa quality_score = 1 - (final_loss / baseline_loss)
        5. Salva no banco
        """

    def find_relevant_skills(self, target_task_description, target_dataset_sample,
                             base_model, top_k=5):
        """
        Dado um novo job, encontra os skill vectors mais relevantes:
        1. Gera embedding do target task
        2. FAISS nearest-neighbor search no índice
        3. Filtra por compatibilidade (mesmo base_model ou compatível)
        4. Ranqueia por: similaridade × quality_score × recency
        5. Retorna top_k skill vectors
        """

    def compose_initialization(self, skill_vectors, strategy='ties_merge'):
        """
        Combina múltiplos skill vectors em uma inicialização:

        Estratégias:
        1. 'simple_average': média dos deltas (rápido, ok para poucos vectors)
        2. 'ties_merge': TIES merging (trim + elect sign + disjoint merge)
           - Ref: "Resolving Interference When Merging Models" (Yadav et al., 2023)
        3. 'dare_merge': DARE (drop and rescale)
           - Ref: "Language Models are Super Mario" (Yu et al., 2023)
        4. 'task_arithmetic': soma ponderada de task vectors
           - Ref: "Editing Models with Task Arithmetic" (Ilharco et al., 2023)
        5. 'slerp': Spherical Linear Interpolation (para 2 vectors)

        Retorna: LoRA state_dict que pode ser carregado no modelo base.
        """

    def apply_initialization(self, model, composed_skill):
        """
        Aplica a inicialização composta ao modelo:
        1. Carrega LoRA adapters compostos
        2. Se o modelo já tem LoRA: merge com pesos adaptativos
        3. Se não: aplica como LoRA adapters iniciais
        """

    def record_usage(self, vector_ids, job_id, contribution_score):
        """
        Após treino que usou skill vectors:
        1. Incrementa usage_count
        2. Registra contribution_score (quanto acelerou o treino)
        3. Se owner do skill vector original optou por royalties:
           credita ELY tokens proporcionalmente
        """
```

### 3.2 — Database Schema para Knowledge Bank

**Arquivo:** `elysium_db.py` (modificar)

```sql
-- Novas tabelas:

CREATE TABLE IF NOT EXISTS skill_vectors (
    vector_id TEXT PRIMARY KEY,
    source_job_id TEXT REFERENCES client_jobs(job_id),
    source_model TEXT NOT NULL,
    domain_tags TEXT,              -- JSON array
    quality_score REAL DEFAULT 0,
    usage_count INTEGER DEFAULT 0,
    total_royalties REAL DEFAULT 0,
    owner_wallet_id TEXT,
    embedding_path TEXT,           -- caminho para o embedding FAISS
    weights_path TEXT,             -- caminho para o LoRA state_dict
    metadata TEXT,                 -- JSON
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    is_public BOOLEAN DEFAULT 1
);

CREATE TABLE IF NOT EXISTS skill_usage_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    vector_id TEXT REFERENCES skill_vectors(vector_id),
    consumer_job_id TEXT REFERENCES client_jobs(job_id),
    contribution_score REAL,
    royalty_amount REAL DEFAULT 0,
    used_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Índices
CREATE INDEX idx_skill_vectors_model ON skill_vectors(source_model);
CREATE INDEX idx_skill_vectors_quality ON skill_vectors(quality_score DESC);
CREATE INDEX idx_skill_vectors_usage ON skill_vectors(usage_count DESC);
```

### 3.3 — Integração no Pipeline de Treino

**Arquivo:** `services/job_executor.py` (modificar)

```python
# Em execute_client_job(), antes de enviar config aos workers:

def _apply_knowledge_bank(job_config, db):
    """
    1. Verifica se Knowledge Bank está habilitado (config ou plano do usuário)
    2. Busca skill vectors relevantes
    3. Se encontrou com score > threshold:
       a. Compõe inicialização
       b. Salva como checkpoint inicial
       c. Adiciona 'resume_from_checkpoint' ao job_config
       d. Loga: "Initialized from Knowledge Bank: {skills} (estimated speedup: Xx)"
    4. Se não encontrou: treino começa do zero (normal)
    """
```

**Arquivo:** `elysium_runner.py` (modificar, no final do treino)

```python
# Após treino concluir com sucesso:
def _contribute_to_knowledge_bank(config, model, base_model, metrics):
    """
    Se usuário autorizou (config.contribute_to_kb = True):
    1. Extrai skill vector
    2. POST para master /api/knowledge/contribute
    3. Se aceito, credita royalties futuras ao owner
    """
```

### 3.4 — API Endpoints para Knowledge Bank

**Arquivo:** `routes/knowledge.py` (novo)

```python
knowledge_bp = Blueprint('knowledge', __name__)

@knowledge_bp.route('/api/knowledge/search', methods=['POST'])
def search_skills():
    """Busca skill vectors relevantes para um task."""

@knowledge_bp.route('/api/knowledge/contribute', methods=['POST'])
def contribute_skill():
    """Worker contribui skill vector após treino."""

@knowledge_bp.route('/api/knowledge/stats', methods=['GET'])
def knowledge_stats():
    """Estatísticas do Knowledge Bank (total vectors, domains, etc.)."""

@knowledge_bp.route('/api/knowledge/marketplace', methods=['GET'])
def skill_marketplace():
    """Lista skill vectors disponíveis com preços."""

@knowledge_bp.route('/api/knowledge/vectors/<vector_id>', methods=['GET'])
def get_skill_vector(vector_id):
    """Detalhes de um skill vector específico."""
```

### Entregáveis Fase 3
- [ ] `services/knowledge_bank.py` — SkillVector, KnowledgeBank, model merging
- [ ] `routes/knowledge.py` — API endpoints
- [ ] `elysium_db.py` — Tabelas skill_vectors, skill_usage_log
- [ ] `services/job_executor.py` — _apply_knowledge_bank integration
- [ ] `elysium_runner.py` — _contribute_to_knowledge_bank hook
- [ ] `tests/test_knowledge_bank.py` — Test extraction, search, merging

---

## FASE 4: ENERGY ARBITRAGE + SPECULATIVE SGD (Semanas 7-9)

### Objetivo
Scheduler que otimiza custo de energia globalmente e SGD especulativo
que elimina o stragglers problem.

### 4.1 — Energy-Aware Scheduling

**Arquivo:** `services/energy_scheduler.py` (novo, ~350 linhas)

```python
class EnergyProfile:
    """
    Perfil energético de um worker:
    - current_cost_kwh: float (custo atual por kWh)
    - energy_source: str ('grid', 'solar', 'wind', 'mixed')
    - time_zone: str
    - peak_hours: Tuple[int, int] (e.g., (18, 22) = 6pm-10pm)
    - off_peak_cost: float
    - peak_cost: float
    - carbon_intensity_gco2_kwh: float
    - renewable_fraction: float (0-1)
    """

class EnergyAwareScheduler:
    """
    Extensão do Orchestrator existente que considera custo de energia.
    """

    def __init__(self, orchestrator, config):
        self.orchestrator = orchestrator
        self.worker_energy_profiles = {}

    def update_energy_profile(self, worker_id, profile):
        """Worker reporta seu perfil energético no heartbeat."""

    def compute_effective_cost(self, worker_id):
        """
        Custo efetivo por GPU-hora considerando:
        1. Custo de energia local × consumo do hardware
        2. Bônus por energia renovável (desconto no preço para o cliente)
        3. Penalidade por horário de pico (evitar sobrecarga da grid)

        effective_cost = base_rate × energy_multiplier × peak_penalty
        """

    def schedule_with_energy(self, job_spec, available_workers):
        """
        Override do schedule_job() que prioriza workers baratos:
        1. Computa effective_cost para cada worker disponível
        2. Ordena por effective_cost (ascending)
        3. Seleciona workers até atingir compute necessário
        4. Se job não é urgente (priority < 'enterprise'):
           considerar agendar para off-peak hours
        5. Retorna assignment com custo estimado total
        """

    def follow_the_sun(self, job_id, current_assignment):
        """
        Migração dinâmica: a cada hora, reavalia assignment.
        Se workers mais baratos ficaram disponíveis (e.g., entraram em off-peak):
        1. Checkpoint do treino atual
        2. Migra para workers mais baratos
        3. Resume do checkpoint

        Isso faz o treino "seguir o sol" ao redor do planeta.
        """
```

**Arquivo:** `elysium_node.py` (modificar heartbeat)

```python
# No heartbeat, adicionar energy info:
def build_heartbeat_payload(self):
    payload = {
        # ... existing fields ...
        'energy': {
            'cost_kwh': self._get_energy_cost(),
            'source': self._detect_energy_source(),
            'gpu_power_watts': self._get_gpu_power_draw(),
            'timezone': self._get_timezone(),
        }
    }
    return payload

def _get_gpu_power_draw(self):
    """Usa pynvml para ler consumo real do GPU."""

def _get_energy_cost(self):
    """
    Fontes de custo:
    1. Variável de ambiente ELYSIUM_ENERGY_COST_KWH
    2. API pública de preço de energia (se disponível)
    3. Estimativa por região/país (tabela default)
    """
```

### 4.2 — Speculative Asynchronous SGD

**Arquivo:** `training/speculative_sgd.py` (novo, ~400 linhas)

```python
class SpeculativeSGDConfig:
    """
    max_staleness: int = 5          # máximo de steps que um worker pode estar "atrás"
    speculation_window: int = 3      # quantos steps especulativos permitidos
    staleness_correction: str = 'linear'  # 'linear', 'polynomial', 'taylor'
    rollback_threshold: float = 0.1  # se divergência > 10%, rollback
    lambda_staleness: float = 0.1    # fator de correção de staleness
    """

class SpeculativeSGD:
    """
    SGD assíncrono com especulação e correção de staleness.

    Conceito:
    - Cada worker treina localmente sem esperar sincronização
    - Quando gradients globais chegam, verifica se a especulação divergiu
    - Se divergiu pouco: aceita steps especulativos (ganhamos tempo)
    - Se divergiu muito: rollback e recalcula (perdemos poucos steps)

    Na média, ganho de 2-5x em throughput vs SGD síncrono.
    """

    def __init__(self, model, config):
        self.global_version = 0
        self.local_version = 0
        self.speculative_states = []  # lista de (version, state_dict, loss)
        self.config = config

    def local_step(self, loss):
        """
        Executa step local (especulativo):
        1. Backprop normal
        2. Optimizer step
        3. Salva snapshot leve (apenas checksum + loss, não weights completos)
        4. Incrementa local_version
        5. Se local_version - global_version > max_staleness: PAUSA
        """

    def receive_global_update(self, global_state, global_version):
        """
        Recebe atualização global do master:
        1. Computa divergência entre especulação e realidade
        2. Se divergência < rollback_threshold:
           → Aceita steps especulativos, aplica correção de staleness
        3. Se divergência >= rollback_threshold:
           → Rollback para global_state, descarta steps especulativos
        4. Atualiza global_version
        """

    def staleness_correction(self, gradient, staleness):
        """
        Corrige gradient para compensar staleness:

        Linear:     lr_eff = lr / (1 + lambda * staleness)
        Polynomial: lr_eff = lr / (1 + lambda * staleness^2)
        Taylor:     gradient_corrected = gradient - staleness * H * gradient
                    (H estimado via Fisher Information approximation)
        """

    def compute_divergence(self, speculative_state, actual_state):
        """
        Mede quanto o worker especulativo divergiu:
        - Cosine similarity entre peso speculative e actual
        - Se similarity > 0.9: divergência baixa, aceita
        - Se similarity < 0.9: divergência alta, rollback
        """
```

**Integração com DiLoCoEngine:**

**Arquivo:** `training/diloco_engine.py` (modificar)

```python
# Adicionar modo especulativo ao DiLoCoEngine:

class DiLoCoEngine:
    def __init__(self, ..., speculative=False, speculative_config=None):
        if speculative:
            self.speculative = SpeculativeSGD(model, speculative_config)

    def inner_step(self, loss):
        """
        Se speculative mode:
          - Não espera sync no should_sync() boundary
          - Continua treinando especulativamente
          - Quando sync chega, reconcilia via speculative.receive_global_update()
        """

    def should_sync(self):
        """
        Em modo especulativo: retorna True para indicar que PODE sync,
        mas não bloqueia se sync não está disponível.
        Worker continua treinando enquanto espera.
        """
```

### Entregáveis Fase 4
- [ ] `services/energy_scheduler.py` — EnergyProfile, EnergyAwareScheduler
- [ ] `training/speculative_sgd.py` — SpeculativeSGD
- [ ] `training/diloco_engine.py` — Modo especulativo integrado
- [ ] `elysium_node.py` — Energy reporting no heartbeat
- [ ] `elysium_master.py` — Energy-aware scheduling no Orchestrator
- [ ] `tests/test_energy_scheduler.py`
- [ ] `tests/test_speculative_sgd.py`

---

## FASE 5: SWARM AGI ARCHITECTURE (Semanas 9-11)

### Objetivo
Arquitetura de múltiplos experts especializados com router inteligente,
treino contínuo 24/7, e evolução automática de experts.

### 5.1 — Expert Registry & Lifecycle

**Arquivo:** `services/swarm_agi.py` (novo, ~700 linhas)

```python
class Expert:
    """
    Um modelo especializado que faz parte do swarm.

    Atributos:
    - expert_id: str
    - domain: str (e.g., 'code_python', 'medical_pt', 'reasoning_math')
    - model_id: str (referência ao modelo no registry)
    - base_model: str (e.g., 'meta-llama/Llama-3-8B')
    - quality_score: float (0-1, baseado em benchmarks)
    - specialization_score: float (quão melhor é que o base neste domain)
    - assigned_workers: List[str] (workers treinando este expert)
    - status: str ('training', 'ready', 'stale', 'retired')
    - last_trained: datetime
    - training_hours_total: float
    - version: int
    """

class ExpertRegistry:
    """Gerencia o ciclo de vida dos experts no swarm."""

    def register_expert(self, domain, base_model, initial_job_id=None):
        """Cria novo expert. Se initial_job_id: usa modelo treinado como ponto de partida."""

    def get_active_experts(self):
        """Lista experts com status 'ready'."""

    def get_expert_for_domain(self, domain):
        """Busca melhor expert para um domínio."""

    def retire_expert(self, expert_id, reason):
        """Marca expert como retired (substituído por versão melhor)."""

    def evolve_expert(self, expert_id, new_data, config):
        """
        Treina incrementalmente um expert com novos dados.
        Não reinicia do zero — continua de onde parou.
        """

class SwarmOrchestrator:
    """
    Gerencia o swarm como um todo.
    """

    def __init__(self, expert_registry, knowledge_bank, scheduler):
        self.registry = expert_registry
        self.kb = knowledge_bank
        self.scheduler = scheduler
        self.router = ExpertRouter()

    def analyze_demand(self, recent_requests):
        """
        Analisa requests recentes para identificar:
        1. Domínios com alta demanda (precisam de mais workers)
        2. Domínios sem expert (precisam de novo expert)
        3. Experts sub-utilizados (podem liberar workers)
        4. Experts com quality degradada (precisam re-treino)
        """

    def auto_spawn_expert(self, domain, demand_signal):
        """
        Cria automaticamente um novo expert:
        1. Seleciona base model apropriado
        2. Busca skill vectors relevantes no Knowledge Bank
        3. Inicializa com conhecimento composto
        4. Aloca workers ociosos para treino
        5. Quando quality_score > threshold: status → 'ready'
        """

    def rebalance_workers(self):
        """
        Redistribui workers entre experts baseado em:
        - Demanda por domínio
        - Quality score atual
        - Custo de energia dos workers
        - Prioridade dos jobs em fila
        """

    def continuous_training_loop(self):
        """
        Loop contínuo (roda como background thread):
        1. analyze_demand()
        2. auto_spawn_expert() se necessário
        3. rebalance_workers()
        4. evolve_expert() para experts que ficaram stale
        5. retire_expert() para experts que foram superados
        6. Sleep 5 minutos, repete
        """
```

### 5.2 — Expert Router (Meta-Learner)

**Arquivo:** `services/expert_router.py` (novo, ~300 linhas)

```python
class ExpertRouter:
    """
    Decide qual expert(s) usar para cada request.
    É essencialmente um Mixture-of-Experts router distribuído.
    """

    def __init__(self, expert_registry):
        self.registry = expert_registry
        self.routing_history = []  # para aprendizado contínuo
        self.router_model = None   # pequeno modelo de classificação

    def route(self, request):
        """
        Dado um request (prompt, task_type, language, etc.):
        1. Extrai features: idioma, domínio, complexidade, tipo
        2. Se router_model treinado: usa predição do modelo
        3. Se não: usa heurísticas (keyword matching + language detection)
        4. Retorna: ranked list de (expert_id, confidence)
        5. Se confidence < threshold: combina outputs de múltiplos experts
        """

    def route_with_cascade(self, request):
        """
        Routing em cascata para requests complexos:
        1. Expert principal processa
        2. Se confidence baixa, consulta expert secundário
        3. Se discordam, consulta expert de reasoning para arbitrar

        Isso simula deliberação/raciocínio distribuído.
        """

    def learn_from_feedback(self, request, expert_used, user_feedback):
        """
        Melhora o router com base em feedback:
        1. Registra (request_features, expert_used, feedback_score)
        2. Periodicamente re-treina router_model com dados acumulados
        3. Router fica mais preciso com o tempo
        """

class ExpertCombiner:
    """
    Combina outputs de múltiplos experts quando nenhum é confiante o suficiente.

    Estratégias:
    1. 'weighted_average': média ponderada por confidence
    2. 'best_of_n': gera N outputs, seleciona melhor (reward model)
    3. 'chain_of_experts': experts processam sequencialmente, cada um refina
    4. 'debate': experts "debatem", judge model seleciona melhor argumento
    """
```

### 5.3 — Continuous Learning Pipeline

**Arquivo:** `services/continuous_learning.py` (novo, ~250 linhas)

```python
class ContinuousLearningPipeline:
    """
    Pipeline que mantém experts sempre atualizados.
    """

    def __init__(self, swarm_orchestrator, data_sources):
        self.swarm = swarm_orchestrator
        self.data_sources = data_sources
        self.data_buffer = {}  # per-expert data buffer

    def ingest_data(self, data, domain_tags):
        """
        Recebe novos dados (de users, APIs, scraping, etc.)
        e distribui para os buffers dos experts relevantes.
        """

    def should_retrain(self, expert_id):
        """
        Decide se um expert precisa ser re-treinado:
        1. Buffer acumulou dados suficientes (> min_samples)
        2. Expert quality degradou (benchmark periódico)
        3. Dados do domínio mudaram (data drift detection)
        4. Novo knowledge available no Knowledge Bank
        """

    def incremental_train(self, expert_id):
        """
        Treino incremental (não do zero):
        1. Carrega expert atual
        2. Treina com dados novos do buffer (poucas epochs)
        3. Valida em test set: melhorou?
        4. Se sim: atualiza expert, incrementa version
        5. Se não: descarta, mantém versão anterior
        6. Contribui skill vector para Knowledge Bank
        """

    def detect_data_drift(self, expert_id, new_data):
        """
        Detecta se distribuição dos dados mudou significativamente.
        Usa: KL divergence, MMD, ou classifier two-sample test.
        Se drift detectado: trigger retrain com prioridade.
        """
```

### 5.4 — Database Schema para Swarm AGI

**Arquivo:** `elysium_db.py` (modificar)

```sql
CREATE TABLE IF NOT EXISTS experts (
    expert_id TEXT PRIMARY KEY,
    domain TEXT NOT NULL,
    base_model TEXT NOT NULL,
    model_registry_id TEXT,
    quality_score REAL DEFAULT 0,
    specialization_score REAL DEFAULT 0,
    status TEXT DEFAULT 'training',
    version INTEGER DEFAULT 1,
    training_hours_total REAL DEFAULT 0,
    assigned_workers TEXT,  -- JSON array
    config TEXT,            -- JSON
    last_trained TIMESTAMP,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS expert_routing_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    request_hash TEXT,
    expert_id TEXT,
    confidence REAL,
    user_feedback_score REAL,
    latency_ms INTEGER,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS expert_benchmarks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    expert_id TEXT REFERENCES experts(expert_id),
    benchmark_name TEXT,
    score REAL,
    baseline_score REAL,
    version INTEGER,
    evaluated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
```

### Entregáveis Fase 5
- [ ] `services/swarm_agi.py` — Expert, ExpertRegistry, SwarmOrchestrator
- [ ] `services/expert_router.py` — ExpertRouter, ExpertCombiner
- [ ] `services/continuous_learning.py` — ContinuousLearningPipeline
- [ ] `elysium_db.py` — Tabelas experts, expert_routing_log, expert_benchmarks
- [ ] `routes/swarm.py` — API endpoints para o swarm
- [ ] `elysium_master.py` — Integração do continuous_training_loop
- [ ] `tests/test_swarm_agi.py`

---

## FASE 6: INTEGRAÇÃO — DASHBOARD, SDK, CONTRIBUTOR APP (Semanas 11-12)

### Objetivo
Expor todas as inovações ao usuário via Dashboard, SDK, e App para contribuidores.

### 6.1 — Dashboard: Novas Páginas e Componentes

**Novos arquivos em `dashboard/src/`:**

```
pages/
  KnowledgeBank.tsx       — Marketplace de skill vectors
  SwarmDashboard.tsx      — Visualização do swarm (experts, status, routing)
  NetworkMap.tsx          — Mapa global de workers + custo de energia
  ContributorDashboard.tsx — Para donos de GPU: earnings, stats, settings

api/
  knowledge.ts            — Hooks: useSkillVectors, useSkillSearch, useContribute
  swarm.ts               — Hooks: useExperts, useRouter, useSwarmStats
  energy.ts              — Hooks: useNetworkMap, useEnergyStats
  contributor.ts         — Hooks: useEarnings, useWorkerStats

components/
  swarm/
    ExpertCard.tsx        — Card de um expert (domain, quality, status)
    SwarmTopology.tsx     — Grafo visual do swarm (D3.js ou react-flow)
    RouterVisualization.tsx — Animação do routing em tempo real
  knowledge/
    SkillVectorCard.tsx   — Card de um skill vector (tags, quality, usage)
    MergePreview.tsx      — Preview do merge antes de aplicar
  network/
    WorldMap.tsx          — Mapa mundi com workers (react-simple-maps)
    EnergyCostChart.tsx   — Gráfico de custo por região em tempo real
  contributor/
    EarningsChart.tsx     — Gráfico de ganhos do contribuidor
    HardwareMonitor.tsx   — Status do hardware em tempo real
```

**Arquivo:** `dashboard/src/i18n/translations.ts` (modificar)

```typescript
// Adicionar ~200 novas chaves para:
// - Knowledge Bank UI
// - Swarm AGI UI
// - Network Map UI
// - Contributor Dashboard UI
// - BitNet training options
// - Energy scheduling options
// Em pt e en
```

### 6.2 — SDK: Novos Métodos

**Arquivo:** `elysium_sdk.py` (modificar)

```python
class Client:
    # --- Knowledge Bank ---
    def search_skills(self, query=None, domain=None, model=None, top_k=10):
        """Busca skill vectors no Knowledge Bank."""

    def get_skill_vector(self, vector_id):
        """Detalhes de um skill vector."""

    def apply_skills(self, job_id, vector_ids, strategy='ties_merge'):
        """Aplica skill vectors como inicialização de um job."""

    # --- BitNet Training ---
    def train_bitnet(self, model_id, dataset, bitnet_config=None, **kwargs):
        """Treino com BitNet 1.58-bit (wrapper do train())."""

    # --- Swarm AGI ---
    def list_experts(self, domain=None, status='ready'):
        """Lista experts disponíveis no swarm."""

    def query_swarm(self, prompt, domain=None, cascade=False):
        """Envia query ao swarm router, retorna resposta do expert mais adequado."""

    def get_swarm_stats(self):
        """Estatísticas do swarm (experts, workers, routing accuracy)."""

    # --- Network / Energy ---
    def get_network_stats(self):
        """Estatísticas da rede (workers, regiões, custo médio por GPU-hr)."""

    def get_energy_map(self):
        """Mapa de custo de energia por região."""

# --- Novos Configs ---
class BitNetConfig:
    """Config para BitNet training via SDK."""
    num_groups: int = 1
    activation_bits: int = 8
    warmup_steps: int = 100

class SwarmQueryConfig:
    """Config para queries ao swarm."""
    cascade: bool = False
    max_experts: int = 3
    combine_strategy: str = 'best_of_n'
```

### 6.3 — Contributor App (Desktop)

**Arquivo:** `elysium_app.py` (modificar significativamente)

```python
# Adicionar modo "Contributor":
# - System tray icon com status (idle/training/paused)
# - Dashboard de earnings (gráfico de ganhos)
# - Hardware monitor (GPU temp, utilization, power draw)
# - Energy cost config (input do custo por kWh)
# - Auto-pause quando user está jogando/trabalhando
# - Notificações de novos earnings
# - Settings: max GPU%, max power, schedule de disponibilidade

class ContributorMode(QWidget):
    """
    Interface principal para contribuidores de GPU.

    Sections:
    1. Status: Connected/Training/Paused + current job info
    2. Earnings: Total, today, this month + chart
    3. Hardware: GPU name, VRAM, temp, utilization, power
    4. Settings:
       - Max GPU utilization %
       - Max power draw W
       - Schedule (available hours)
       - Energy cost $/kWh
       - Auto-pause on user activity
    5. Network: Connected peers, region, your rank
    """
```

### 6.4 — Training Job Creation: Novas Opções

**Arquivo:** `dashboard/src/pages/Train.tsx` (modificar)

```typescript
// No Step 3 (Advanced Config), adicionar:

// 1. Training Mode selector:
//    - Standard (backprop) — default
//    - BitNet 1.58-bit — para hardware limitado
//    - Evolutionary — para redes instáveis
//    - Hybrid Auto — plataforma decide o melhor

// 2. Knowledge Bank toggle:
//    - "Initialize from Knowledge Bank" checkbox
//    - Se ativo: mostra skill vectors sugeridos + estimated speedup
//    - "Contribute to Knowledge Bank after training" checkbox

// 3. Energy preference:
//    - "Optimize for cost" — prioriza workers baratos
//    - "Optimize for speed" — usa todos os workers disponíveis
//    - "Green mode" — prioriza energia renovável
```

### 6.5 — API Routes para Novas Features

**Arquivo:** `routes/swarm.py` (novo)

```python
swarm_bp = Blueprint('swarm', __name__)

@swarm_bp.route('/api/swarm/experts', methods=['GET'])
@swarm_bp.route('/api/swarm/experts/<expert_id>', methods=['GET'])
@swarm_bp.route('/api/swarm/query', methods=['POST'])
@swarm_bp.route('/api/swarm/stats', methods=['GET'])
@swarm_bp.route('/api/swarm/routing-log', methods=['GET'])
```

**Arquivo:** `routes/energy.py` (novo)

```python
energy_bp = Blueprint('energy', __name__)

@energy_bp.route('/api/energy/map', methods=['GET'])
@energy_bp.route('/api/energy/stats', methods=['GET'])
@energy_bp.route('/api/energy/worker/<worker_id>/profile', methods=['POST'])
```

### Entregáveis Fase 6
- [ ] Dashboard: 4 novas páginas, 4 novos API modules, ~15 novos componentes
- [ ] SDK: ~10 novos métodos, 2 novos configs
- [ ] Desktop App: ContributorMode com earnings, monitoring, settings
- [ ] Routes: swarm.py, energy.py, knowledge.py
- [ ] i18n: ~200 novas chaves pt/en
- [ ] Train page: novos controls (mode, KB, energy)

---

## RESUMO DE TODOS OS ARQUIVOS

### Novos Arquivos (16)
| Arquivo | Linhas est. | Fase |
|---------|------------|------|
| `els/bitnet.py` | ~400 | 1 |
| `els/cpu_training.py` | ~200 | 1 |
| `training/evolutionary_engine.py` | ~500 | 2 |
| `training/forward_forward_engine.py` | ~350 | 2 |
| `training/hybrid_coordinator.py` | ~300 | 2 |
| `training/speculative_sgd.py` | ~400 | 4 |
| `services/knowledge_bank.py` | ~600 | 3 |
| `services/energy_scheduler.py` | ~350 | 4 |
| `services/swarm_agi.py` | ~700 | 5 |
| `services/expert_router.py` | ~300 | 5 |
| `services/continuous_learning.py` | ~250 | 5 |
| `routes/knowledge.py` | ~100 | 3 |
| `routes/swarm.py` | ~100 | 5 |
| `routes/energy.py` | ~80 | 4 |
| `tests/test_*.py` (6 arquivos) | ~600 | 1-5 |
| Dashboard (20+ arquivos) | ~2000 | 6 |

### Arquivos Modificados (12)
| Arquivo | Mudanças | Fase |
|---------|----------|------|
| `els/llm.py` | +bitnet param, convert_to_bitnet | 1 |
| `elysium_runner.py` | +3 modos (evo, ff, bitnet) | 1,2 |
| `elysium_node.py` | +capabilities, energy, CPU mode | 1,4 |
| `elysium_master.py` | +evo endpoints, energy scheduling | 2,4 |
| `elysium_db.py` | +3 tabelas (skills, experts, benchmarks) | 3,5 |
| `elysium_sdk.py` | +~10 métodos, +2 configs | 6 |
| `elysium_app.py` | +ContributorMode | 6 |
| `services/job_executor.py` | +knowledge bank, +bitnet config | 1,3 |
| `services/scheduler.py` | +energy-aware scheduling | 4 |
| `training/diloco_engine.py` | +speculative mode | 4 |
| `training/diloco_compression.py` | +ternary quantization | 1 |
| `training/__init__.py` | +exports | 1-5 |

### Total Estimado
- **~7,200 linhas de código novo** (sem testes)
- **~1,200 linhas de testes**
- **~2,000 linhas de frontend** (React/TypeScript)
- **~10,400 linhas total**

---

## CRONOGRAMA VISUAL

```
Semana  1  2  3  4  5  6  7  8  9  10  11  12
        ├──┴──┤                                   FASE 1: BitNet + CPU
              ├──┴──┤                              FASE 2: Evo + FF
                    ├──┴──┤                        FASE 3: Knowledge Bank
                          ├──┴──┤                  FASE 4: Energy + Speculative
                                ├──┴──┤            FASE 5: Swarm AGI
                                      ├──┴──┤      FASE 6: Integration
```

## MÉTRICAS DE SUCESSO

| Métrica | Baseline | Target |
|---------|----------|--------|
| Custo para fine-tune 7B | ~$50 (GPU cloud) | ~$2-5 (Elysium) |
| VRAM mínimo para treino 7B | 24GB (RTX 4090) | 4GB (BitNet) ou CPU |
| Comunicação por sync (DiLoCo) | ~28MB int8 | ~280KB ternary |
| Speedup com Knowledge Bank | 1x (do zero) | 3-10x |
| Workers suportados | GPU only | GPU + CPU + mobile |
| Tempo para iniciar treino | Manual setup | 1 comando |
| Hardware utilization | ~60% (stragglers) | ~90% (speculative) |

---

## RISCOS E MITIGAÇÕES

| Risco | Impacto | Mitigação |
|-------|---------|-----------|
| BitNet quality loss | Modelos piores | Warmup steps em fp16 → gradual quantization |
| Evolutionary convergência lenta | Treino demora mais | Hybrid: evo para CPUs, backprop para GPUs |
| Knowledge Bank poisoning | Skills maliciosos | Validação automática + quality threshold |
| Energy data unreliable | Scheduling ruim | Fallback para scheduling padrão |
| Speculative rollback frequente | Desperdício de compute | Adaptive speculation window |
| Swarm routing inaccurate | Respostas ruins | Fallback para single expert + feedback loop |

---

## ORDEM DE IMPLEMENTAÇÃO RECOMENDADA

Para cada fase, a ordem interna de implementação:

**FASE 1:**
1. `els/bitnet.py` (core, sem dependências)
2. `tests/test_bitnet.py` (validar antes de integrar)
3. `els/llm.py` modifications (integrar no pipeline)
4. `els/cpu_training.py` (paralelo ao 3)
5. `training/diloco_compression.py` (ternary compression)
6. `elysium_runner.py` (integrar BitNet nos run modes)
7. `elysium_node.py` (capabilities expansion)
8. `services/job_executor.py` (propagar config)

**FASE 2:**
1. `training/evolutionary_engine.py` (core, mais impactante)
2. `tests/test_evolutionary.py`
3. `training/forward_forward_engine.py` (independente do 1)
4. `training/hybrid_coordinator.py` (depende de 1 e 3)
5. `elysium_runner.py` (novos run modes)
6. `elysium_master.py` (evo endpoints)

**FASE 3:**
1. `elysium_db.py` (tabelas primeiro)
2. `services/knowledge_bank.py` (core)
3. `routes/knowledge.py` (API)
4. `services/job_executor.py` (integração)
5. `elysium_runner.py` (contribuição pós-treino)

**FASE 4:**
1. `training/speculative_sgd.py` (core)
2. `training/diloco_engine.py` (integrar speculative)
3. `services/energy_scheduler.py` (independente)
4. `elysium_node.py` (energy reporting)
5. `elysium_master.py` (energy-aware scheduling)

**FASE 5:**
1. `elysium_db.py` (tabelas experts)
2. `services/swarm_agi.py` (core)
3. `services/expert_router.py` (depende de 2)
4. `services/continuous_learning.py` (depende de 2)
5. `routes/swarm.py` (API)

**FASE 6:**
1. Backend routes (knowledge.py, swarm.py, energy.py)
2. SDK methods (elysium_sdk.py)
3. Dashboard API modules
4. Dashboard pages e components
5. Desktop app ContributorMode
6. i18n translations
