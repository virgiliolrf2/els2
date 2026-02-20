# import dill # REMOVED FOR SECURITY
import os
import sys
import signal

# Ensure local modules (like els) can be found
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import json
import time
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
import torch
import accelerate
import shutil
import elysium_logging
import logging

# Gradient compression
try:
    from elysium_compression import AdaptiveTopKCompressor, compress_torch_gradients
    HAS_COMPRESSION = True
except ImportError:
    HAS_COMPRESSION = False

# Checkpoint system
try:
    from elysium_checkpoint import VersionedCheckpointStore
    HAS_CHECKPOINT = True
except ImportError:
    HAS_CHECKPOINT = False

# Security modules
try:
    from elysium_crypto_v2 import X25519Keypair, E2EChannel, ChaCha20Cipher
    from elysium_key_manager import KeyManager, init_key_manager
    from elysium_secure_storage import SecureNodeStorage, init_secure_storage
    from elysium_secure_memory import SecureKeyStore, get_key_store, MemoryGuard
    HAS_SECURITY = True
except ImportError:
    HAS_SECURITY = False
    print("[RUNNER] ⚠️ Security modules not available")

# Differential Privacy
try:
    from elysium_dp import DPTrainingWrapper
    HAS_DP = True
except ImportError:
    HAS_DP = False

# Configure verbose logging for libraries
logging.basicConfig(level=logging.DEBUG)
logging.getLogger("datasets").setLevel(logging.DEBUG)
logging.getLogger("transformers").setLevel(logging.DEBUG)
logging.getLogger("urllib3").setLevel(logging.DEBUG)

# Add current directory to path
sys.path.append(os.getcwd())

# Enable ELS imports
try:
    import els.llm
    import els.vision
    import els.audio
    import els.data
    import els.classification
    import els.rl
    from els.models import detect_model_family, get_model_config
except ImportError as _els_err:
    print(f"[RUNNER] ⚠️ ELS library not fully available: {_els_err}")

# Fix Windows Unicode Output (Emojis)
if sys.platform == "win32":
    sys.stdout.reconfigure(encoding='utf-8')
    sys.stderr.reconfigure(encoding='utf-8')

MASTER_URL = "http://127.0.0.1:5000"  # Defaults, can be env var
COORDINATOR_URL = None  # Will be discovered at runtime

# Graceful shutdown flag
_shutdown_requested = False

def _create_session():
    """Create a persistent requests.Session with connection pooling and retry logic."""
    session = requests.Session()
    retry_strategy = Retry(
        total=3,
        backoff_factor=0.5,  # 0.5s, 1s, 2s
        status_forcelist=[500, 502, 503, 504],
        allowed_methods=["GET", "POST", "PUT", "DELETE"],
    )
    adapter = HTTPAdapter(
        pool_connections=10,
        pool_maxsize=10,
        max_retries=retry_strategy
    )
    session.mount("http://", adapter)
    session.mount("https://", adapter)
    return session

# Global persistent session
SESSION = _create_session()

def _signal_handler(signum, frame):
    """Handle SIGTERM/SIGINT for graceful shutdown."""
    global _shutdown_requested
    sig_name = signal.Signals(signum).name if hasattr(signal, 'Signals') else str(signum)
    print(f"\n[WORKER] 🛑 Received {sig_name}, completing current task before shutdown...")
    _shutdown_requested = True

# Register signal handlers
signal.signal(signal.SIGINT, _signal_handler)
signal.signal(signal.SIGTERM, _signal_handler)

def discover_coordinator(worker_id: str) -> str:
    """
    Discover the regional coordinator for this worker.
    Returns coordinator URL or None if worker should report directly to Master.
    """
    global COORDINATOR_URL
    
    try:
        resp = SESSION.get(
            f"{MASTER_URL}/api/coordinator/find",
            params={"worker_id": worker_id},
            timeout=5
        )
        data = resp.json()
        
        if data.get("found") and data.get("coordinator"):
            COORDINATOR_URL = data["coordinator"]["url"]
            print(f"[ROUTING] 🌍 This worker will report to coordinator: {COORDINATOR_URL}")
            return COORDINATOR_URL
        else:
            print(f"[ROUTING] 📡 No regional coordinator - reporting directly to Master")
            COORDINATOR_URL = None
            return None
    except Exception as e:
        print(f"[ROUTING] ⚠️ Coordinator discovery failed: {e}. Using Master directly.")
        COORDINATOR_URL = None
        return None

def get_checkpoint_target() -> str:
    """Get URL to send checkpoints/gradients to (coordinator or master)."""
    return COORDINATOR_URL if COORDINATOR_URL else MASTER_URL

def run():
    print("[RUNNER] 🚀 Initializing Elysium Worker...")
    
    # 1. Load Configuration
    config = {}
    if os.path.exists("job_config.json"):
        print("[RUNNER] 📄 Loading Job Configuration (JSON)...")
        try:
            with open("job_config.json", "r") as f:
                config = json.load(f)
        except Exception as e:
            print(f"[RUNNER] ❌ Failed to parse job_config.json: {e}")
            sys.exit(1)
            
    elif os.path.exists("payload.pkl"):
        print("[RUNNER] 📄 Loading Job Configuration (Pickle)...")
        try:
            import pickle
            with open("payload.pkl", "rb") as f:
                config = pickle.load(f)
        except Exception as e:
            print(f"[RUNNER] ⚠️ Pickle load failed: {e}. Trying JSON...")
            try:
                with open("payload.pkl", "r") as f:
                    config = json.load(f)
            except Exception as e2:
                print(f"[RUNNER] ❌ Failed to parse payload.pkl: {e2}")
                sys.exit(1)
    
    else:
        print("[RUNNER] ❌ No job_config.json or payload.pkl found!")
        sys.exit(1)
        
    # Check Mode
    mode = config.get("mode", "legacy")
    print(f"[RUNNER] ⚙️ Execution Mode: {mode}")

    if mode == "work_stealing":
        run_work_stealing(config)
        
    elif mode == "prebuilt" or mode == "legacy":
        # Legacy Static Sharding
        shard_start = int(os.environ.get("SHARD_START", 0))
        shard_total = int(os.environ.get("SHARD_TOTAL", 0))
        if shard_total == 0:
            shard_total = config.get('max_steps', 1000)
            print(f"[RUNNER] ℹ️ SHARD_TOTAL not set, defaulting to {shard_total}")
        model_display = config.get('model_id') or config.get('model_name') or '(auto-detect)'
        print(f"[RUNNER] 🤗 Executing Pre-built Transformer Job ({mode}): {model_display}")
        run_prebuilt_legacy(config, shard_start, shard_total)
        
    else:
        print(f"[RUNNER] ❓ Unknown mode: {mode}")
        sys.exit(1)
        
    print("[RUNNER] ✅ Job Completed.")

def _slice_dataset(full_dataset, start_idx, count, is_streaming=False):
    """Slice a dataset shard, handling both regular and streaming modes."""
    if is_streaming:
        return full_dataset.skip(start_idx).take(count)
    else:
        end_idx = min(start_idx + count, len(full_dataset))
        start_idx = min(start_idx, len(full_dataset))
        ds = full_dataset.select(range(start_idx, end_idx))
        return ds


def _fetch_and_prepare_task(master_url, worker_id, full_dataset, is_streaming):
    """Fetch next task from master and prepare the dataset shard (for prefetch thread)."""
    try:
        resp = SESSION.get(f"{master_url}/api/job/get_task/{worker_id}", timeout=5)
        task_data = resp.json()

        if task_data.get('task') in ('EMPTY', 'WAIT'):
            return task_data, None

        start_idx = task_data['start']
        count = task_data['count']
        task_dataset = _slice_dataset(full_dataset, start_idx, count, is_streaming)
        return task_data, task_dataset
    except Exception as e:
        return {'task': 'ERROR', 'error': str(e)}, None


def _save_lora_checkpoint_bytes(model):
    """Save only LoRA adapter weights and return compressed bytes.
    Falls back to full state_dict if model has no save_pretrained."""
    import tempfile
    import zlib
    import io
    import base64

    try:
        # Try LoRA-only save (PEFT / Unsloth models)
        with tempfile.TemporaryDirectory() as tmp_dir:
            model.save_pretrained(tmp_dir)
            # Read all saved files into a tar-like buffer
            buf = io.BytesIO()
            import tarfile
            with tarfile.open(fileobj=buf, mode='w') as tar:
                for fname in os.listdir(tmp_dir):
                    fpath = os.path.join(tmp_dir, fname)
                    if os.path.isfile(fpath):
                        tar.add(fpath, arcname=fname)
            raw = buf.getvalue()
    except Exception:
        # Fallback: serialize state_dict (only trainable params)
        import pickle
        trainable = {k: v.cpu() for k, v in model.state_dict().items() if v.requires_grad}
        if not trainable:
            trainable = {k: v.cpu() for k, v in model.state_dict().items()
                         if 'lora' in k.lower() or 'adapter' in k.lower()}
        if not trainable:
            trainable = model.state_dict()
        raw = pickle.dumps(trainable)

    compressed = zlib.compress(raw, level=6)
    b64 = base64.b64encode(compressed).decode('utf-8')
    print(f"[CHECKPOINT] LoRA weights: {len(raw) / 1024 / 1024:.1f} MB -> {len(compressed) / 1024 / 1024:.1f} MB compressed")
    return b64


def run_work_stealing(config):
    """
    Work Stealing Mode with optimizations:
    - Streaming dataset for large datasets (>50k samples)
    - Trainer reuse between tasks (keeps optimizer state)
    - Prefetch next shard in background thread
    - LoRA-only checkpoint sync (MBs not GBs)
    - Smart final save with disk space check
    - Gradient accumulation passthrough from config
    """
    import els
    from concurrent.futures import ThreadPoolExecutor

    worker_id = os.environ.get("ELYSIUM_WORKER_ID", "unknown")
    job_id = os.environ.get("ELYSIUM_JOB_ID", "unknown")

    # Handle Case Sensitivity
    params = config.get('hyperparameters') or config.get('HyperParameters', {})

    model_id = config.get('model_id') or config.get('model_name') or params.get('model_id')
    dataset_name = config.get('dataset') or config.get('dataset_path') or params.get('dataset')

    if not model_id:
        print("[WORKER] ❌ Error: Missing model_id in config")
        sys.exit(1)

    # Extract Model Type (default to llm/text)
    model_type = params.get('model_type', 'llm').lower()
    if model_type == 'text': model_type = 'llm'

    print(f"[WORKER] 🆔 {worker_id} joining swarm for Job {job_id}")
    print(f"[WORKER] 📦 Model: {model_id} ({model_type})")
    print(f"[WORKER] 📚 Dataset: {dataset_name}")

    # ========== PRIVACY & SECURITY SETUP ==========
    privacy_level = params.get('privacy_level', config.get('privacy_level', 'standard'))
    print(f"[SECURITY] 🔒 Privacy level: {privacy_level}")

    # E2E encrypted channel with master
    e2e_channel = None
    if HAS_SECURITY and privacy_level in ('high', 'maximum'):
        try:
            worker_keypair = X25519Keypair.generate()
            worker_pub_hex = worker_keypair.get_public_bytes().hex()

            key_resp = SESSION.post(
                f"{MASTER_URL}/api/job/key_exchange",
                json={"worker_id": worker_id, "public_key": worker_pub_hex},
                timeout=10
            )
            if key_resp.status_code == 200:
                master_pub_hex = key_resp.json().get('master_public_key')
                if master_pub_hex:
                    master_pub_bytes = bytes.fromhex(master_pub_hex)
                    e2e_channel = E2EChannel.establish(
                        our_keypair=worker_keypair,
                        their_public=master_pub_bytes,
                        channel_id=f"master-worker-{worker_id}",
                        is_initiator=False
                    )
                    print(f"[SECURITY] 🔐 E2E encrypted channel established with master")
            else:
                print(f"[SECURITY] ⚠️ Key exchange failed: {key_resp.status_code}")
        except Exception as e:
            print(f"[SECURITY] ⚠️ E2E setup failed: {e}")

    # Secure storage for encrypted disk (Phase 5)
    secure_storage = None
    if HAS_SECURITY and privacy_level in ('high', 'maximum'):
        try:
            secure_storage = init_secure_storage(
                base_path=os.path.join(".", ".secure_data", job_id)
            )
            print(f"[SECURITY] 💾 Secure encrypted storage initialized")
        except Exception as e:
            print(f"[SECURITY] ⚠️ Secure storage init failed: {e}")

    # Secure memory for cryptographic keys (Phase 6)
    memory_guard = None
    secure_key_store = None
    if HAS_SECURITY and privacy_level == 'maximum':
        try:
            secure_key_store = get_key_store()
            memory_guard = MemoryGuard()
            # Store E2E channel keys in secure memory
            if e2e_channel:
                secure_key_store.store(f"e2e_send_{job_id}", e2e_channel.send_key)
                secure_key_store.store(f"e2e_recv_{job_id}", e2e_channel.recv_key)
            print(f"[SECURITY] 🧠 Secure memory (mlock) active for cryptographic material")
        except Exception as e:
            print(f"[SECURITY] ⚠️ Secure memory init failed: {e}")

    # Differential Privacy wrapper (Phase 3)
    dp_wrapper = None
    if HAS_DP and privacy_level in ('high', 'maximum'):
        dp_epsilon = float(params.get('dp_epsilon', 8.0))
        dp_delta = float(params.get('dp_delta', 1e-5))
        dp_max_grad_norm = float(params.get('dp_max_grad_norm', 1.0))
        try:
            dp_wrapper = DPTrainingWrapper(
                max_grad_norm=dp_max_grad_norm,
                target_epsilon=dp_epsilon,
                target_delta=dp_delta
            )
            print(f"[SECURITY] 📊 Differential Privacy enabled: ε={dp_epsilon}, δ={dp_delta}, max_norm={dp_max_grad_norm}")
        except Exception as e:
            print(f"[SECURITY] ⚠️ DP init failed: {e}")

    # Legacy encryption key fetch (for backward compat)
    encryption_key = None
    try:
        key_resp = SESSION.get(
            f"{MASTER_URL}/api/job/encryption_key",
            params={"worker_id": worker_id},
            headers={"X-Worker-ID": worker_id},
            timeout=5
        )
        if key_resp.status_code == 200:
            encryption_key = key_resp.json().get('key')
            print(f"[SECURITY] 🔐 Encryption key received")
    except Exception as e:
        print(f"[SECURITY] ⚠️ Could not get encryption key: {e}")

    # ========== DISCOVER COORDINATOR ==========
    discover_coordinator(worker_id)

    # ========== PHASE 1: LOAD MODEL & DATASET ==========
    print(f"[INIT] 🧠 Loading {model_type.upper()} Model with ELS...")

    model = None
    tokenizer = None  # or processor
    trainer = None
    full_dataset = None
    is_streaming = False  # track if dataset is in streaming mode

    STREAMING_THRESHOLD = params.get('streaming_threshold', 50000)

    # Resolve quantization setting early (before model loading)
    quantization = params.get('quantization', '4bit')
    training_method = params.get('training_method', 'lora')

    try:
        load_in_4bit = (quantization == '4bit')

        if model_type == 'vision':
            # --- VISION ---
            model, tokenizer = els.vision.load_model(
                model_name=model_id,
                load_in_4bit=load_in_4bit
            )
            if training_method not in ('full', 'pretrain'):
                print("[INIT] 🔧 Adding Vision LoRA Adapters...")
                model = els.vision.add_lora_adapters(
                    model,
                    r=params.get('lora_r', 16),
                    alpha=params.get('lora_alpha', 32)
                )
            else:
                print(f"[INIT] 🔧 {training_method.title()} mode (no LoRA) for Vision")
            print(f"[INIT] 📚 Loading Vision Dataset: {dataset_name}...")
            from datasets import load_dataset
            full_dataset = load_dataset(dataset_name, split="train")

        elif model_type == 'audio':
            # --- AUDIO ---
            model, tokenizer, feature_extractor = els.audio.load_whisper(
                model_name=model_id,
                language=params.get('language', 'pt')
            )
            if training_method not in ('full', 'pretrain'):
                print("[INIT] 🔧 Adding Audio LoRA Adapters...")
                try:
                    from peft import LoraConfig, get_peft_model, prepare_model_for_kbit_training
                    model = prepare_model_for_kbit_training(model)
                    audio_lora_config = LoraConfig(
                        r=params.get('lora_r', 16),
                        lora_alpha=params.get('lora_alpha', 32),
                        lora_dropout=lora_dropout,
                        target_modules=["q_proj", "v_proj"],
                        task_type="SEQ_2_SEQ_LM"
                    )
                    model = get_peft_model(model, audio_lora_config)
                    print("[INIT] ✅ Audio LoRA adapters added via PEFT")
                except Exception as e:
                    print(f"[INIT] ⚠️ Audio LoRA failed: {e}. Proceeding without LoRA.")
            else:
                print(f"[INIT] 🔧 {training_method.title()} mode (no LoRA) for Audio")

            print(f"[INIT] 📚 Loading Audio Dataset: {dataset_name}...")
            full_dataset = els.audio.prepare_asr_dataset(
                path=dataset_name,
                processor=tokenizer
            )

        elif model_type == 'classification':
            # --- CLASSIFICATION ---
            num_labels = params.get('num_labels', 2)
            print(f"[INIT] 🏷️ Loading Classification Model ({num_labels} labels)...")
            model, tokenizer = els.classification.load_classifier(
                model_name=model_id,
                num_labels=num_labels
            )
            if training_method not in ('full', 'pretrain'):
                print("[INIT] 🔧 Adding Classification LoRA Adapters...")
                model_config = get_model_config(model_id)
                model = els.llm.add_lora_adapters(
                    model,
                    r=params.get('lora_r', 16),
                    alpha=params.get('lora_alpha', 32),
                    target_modules=model_config.target_modules,
                    dropout=lora_dropout
                )
            print(f"[INIT] 📚 Loading Classification Dataset: {dataset_name}...")
            full_dataset = els.classification.prepare_classification_dataset(
                path=dataset_name,
                tokenizer=tokenizer
            )

        else:
            # --- LLM (Default) ---
            model, tokenizer = els.llm.load_model(
                model_name=model_id,
                load_in_4bit=load_in_4bit,
                max_seq_length=max_seq_length
            )
            if training_method not in ('full', 'pretrain'):
                print("[INIT] 🔧 Adding LLM LoRA Adapters...")
                # Auto-detect target modules from model registry
                model_config = get_model_config(model_id)
                target_modules = model_config.target_modules
                print(f"[INIT] 🔍 Auto-detected target modules for {detect_model_family(model_id)}: {target_modules}")

                model = els.llm.add_lora_adapters(
                    model,
                    r=params.get('lora_r', 16),
                    alpha=params.get('lora_alpha', 32),
                    target_modules=target_modules,
                    dropout=lora_dropout
                )
            else:
                print(f"[INIT] 🔧 {training_method.title()} mode (no LoRA)")
            print(f"[INIT] 📚 Loading Text Dataset: {dataset_name}...")
            dataset_config = params.get('dataset_config')

            # Resolve auth/credentials from config to pass to data loaders
            data_kwargs = {}
            hf_token = params.get('hf_token') or config.get('hf_token') or os.environ.get('HF_TOKEN')
            if hf_token:
                data_kwargs['hf_token'] = hf_token
            cred_block = params.get('credentials') or config.get('credentials') or {}
            data_kwargs.update(cred_block)

            # Decide: streaming vs full load
            # Try to get dataset size info first
            dataset_size = None
            try:
                from datasets import load_dataset_builder
                builder_kwargs = {}
                if hf_token:
                    builder_kwargs['token'] = hf_token
                builder = load_dataset_builder(dataset_name, dataset_config, **builder_kwargs)
                if hasattr(builder, 'info') and builder.info.splits:
                    dataset_size = builder.info.splits.get('train', None)
                    if dataset_size:
                        dataset_size = dataset_size.num_examples
            except Exception:
                pass

            if dataset_size and dataset_size > STREAMING_THRESHOLD:
                print(f"[INIT] 🌊 Dataset has {dataset_size} samples (>{STREAMING_THRESHOLD}), using STREAMING mode")
                full_dataset = els.data.prepare_text_dataset_streaming(
                    path=dataset_name,
                    name=dataset_config,
                    split="train",
                    format="raw",
                    **data_kwargs
                )
                is_streaming = True
            else:
                full_dataset = els.data.prepare_text_dataset(
                    path=dataset_name,
                    name=dataset_config,
                    split="train",
                    format="raw",
                    **data_kwargs
                )
                if not is_streaming and hasattr(full_dataset, '__len__') and len(full_dataset) > STREAMING_THRESHOLD:
                    print(f"[INIT] ℹ️ Dataset loaded with {len(full_dataset)} samples (full mode)")

    except Exception as e:
        print(f"[INIT] ❌ Model/Dataset Load Failed: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)

    # Training config
    steps_per_task = params.get('steps_per_task', 10)
    learning_rate = params.get('learning_rate', 2e-4)
    batch_size = params.get('batch_size')  # None = auto-detect in setup_trainer
    gradient_accumulation_steps = params.get('gradient_accumulation_steps', 4)
    checkpoint_interval = params.get('checkpoint_interval', 5)

    # Advanced hyperparameters (propagated from master config)
    optimizer = params.get('optimizer', 'adamw_torch_fused' if torch.cuda.is_available() else 'adamw_torch')
    scheduler_type = params.get('scheduler', 'linear')
    precision = params.get('precision', 'auto')
    quantization = params.get('quantization', '4bit')
    seed = params.get('seed', 42)
    warmup_steps = params.get('warmup_steps', 5)
    weight_decay = params.get('weight_decay', 0.01)
    lora_dropout = params.get('lora_dropout', 0.0)
    gradient_clipping = params.get('gradient_clipping', 1.0)
    training_method = params.get('training_method', 'lora')
    max_seq_length = params.get('max_seq_length', 2048)

    print(f"[WORKER] ⚙️ Advanced: method={training_method}, optimizer={optimizer}, scheduler={scheduler_type}, "
          f"quant={quantization}, seed={seed}, warmup={warmup_steps}")

    # Initialize gradient compressor
    gradient_compressor = None
    if HAS_COMPRESSION and params.get('gradient_compression', True):
        gradient_compressor = AdaptiveTopKCompressor(
            initial_k=params.get('compression_k', 0.01),
        )
        print(f"[COMPRESS] 📦 Gradient compression enabled (Top-K, k={gradient_compressor.k})")

    # Initialize versioned checkpoint store for auto-save
    checkpoint_store = None
    recovered_step = 0
    if HAS_CHECKPOINT:
        ckpt_dir = os.path.join(".", "checkpoints", "versioned", job_id)
        checkpoint_store = VersionedCheckpointStore(ckpt_dir, keep_versions=3)
        print(f"[CHECKPOINT] 📁 Versioned checkpoint store: {ckpt_dir}")

        # Try to recover from latest checkpoint
        try:
            result = checkpoint_store.load()
            if result:
                weights_bytes, meta = result
                print(f"[RECOVERY] 🔄 Found checkpoint v{meta.version} at step {meta.step}")
                # Load weights into model
                import pickle
                import zlib
                try:
                    raw = zlib.decompress(weights_bytes)
                except:
                    raw = weights_bytes
                state_dict = pickle.loads(raw)
                model.load_state_dict(state_dict, strict=False)
                recovered_step = meta.step
                print(f"[RECOVERY] ✅ Recovered from step {recovered_step}")
        except Exception as e:
            print(f"[RECOVERY] ℹ️ No valid checkpoint to recover from: {e}")

    print(f"[WORKER] ⚙️ Config: {steps_per_task} steps/task, lr={learning_rate}, ckpt every {checkpoint_interval} tasks")

    # ========== PHASE 2: WORK STEALING LOOP ==========
    tasks_completed = 0
    total_loss = 0.0
    empty_count = 0
    max_empty_retries = 10

    # Prefetch executor for fetching next task in background
    prefetch_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="prefetch")
    prefetch_future = None

    max_steps = params.get('max_steps', 0)

    print("[WORKER] 🔄 Entering Work Stealing Loop...")

    while True:
        # Check for graceful shutdown
        if _shutdown_requested:
            print("[WORKER] 🛑 Graceful shutdown: finishing and reporting to master...")
            break
        # Stop if we've reached max_steps
        if max_steps > 0 and (tasks_completed * steps_per_task) >= max_steps:
            print(f"[WORKER] 🏁 Reached max_steps ({max_steps}). Stopping.")
            break
        try:
            # ---- Get task data (from prefetch or direct fetch) ----
            if prefetch_future is not None:
                try:
                    task_data, task_dataset = prefetch_future.result(timeout=30)
                    prefetch_future = None
                except Exception:
                    task_data, task_dataset = _fetch_and_prepare_task(
                        MASTER_URL, worker_id, full_dataset, is_streaming
                    )
                    prefetch_future = None
            else:
                task_data, task_dataset = _fetch_and_prepare_task(
                    MASTER_URL, worker_id, full_dataset, is_streaming
                )

            # Handle error from prefetch
            if task_data.get('task') == 'ERROR':
                print(f"[WORKER] ⚠️ Fetch error: {task_data.get('error')}")
                time.sleep(5)
                continue

            # Handle EMPTY/WAIT
            if task_data.get('task') == 'EMPTY':
                reason = task_data.get('reason', '')
                if reason == 'Finished':
                    print("[WORKER] 🏁 All tasks completed! Job finished.")
                    break
                elif reason == 'No active job':
                    print("[WORKER] ⏸️ No active job. Exiting.")
                    break
                else:
                    empty_count += 1
                    if empty_count >= max_empty_retries:
                        print("[WORKER] ⏹️ Max retries reached. Stopping.")
                        break
                    time.sleep(2)
                    continue
            elif task_data.get('task') == 'WAIT':
                time.sleep(2)
                continue

            # Got a real task!
            empty_count = 0
            task_id = task_data['id']
            start_idx = task_data['start']
            count = task_data['count']

            print(f"[TASK] 📋 Task {task_id}: samples {start_idx} to {start_idx + count}")

            # Start prefetching NEXT task in background while we train
            prefetch_future = prefetch_executor.submit(
                _fetch_and_prepare_task, MASTER_URL, worker_id, full_dataset, is_streaming
            )

            # Check for empty shard (only works for non-streaming)
            if not is_streaming and task_dataset is not None and len(task_dataset) == 0:
                print(f"[TASK] ⚠️ Empty shard, marking complete")
                SESSION.post(f"{MASTER_URL}/api/job/task_complete", json={
                    'job_id': job_id, 'task_id': task_id, 'worker_id': worker_id
                }, timeout=5)
                tasks_completed += 1
                continue

            # Train on this shard
            task_start_time = time.time()
            print(f"[TRAIN] 🚀 Training on shard...")

            # Set step offset for global tracking
            os.environ["ELYSIUM_STEP_OFFSET"] = str(tasks_completed * steps_per_task)

            # Setup or REUSE Trainer
            if trainer is None:
                # First task: create trainer
                if model_type == 'vision':
                    trainer = els.vision.setup_trainer(
                        model=model,
                        processor=tokenizer,
                        dataset=task_dataset,
                        output_dir="./outputs",
                        max_steps=steps_per_task,
                        learning_rate=learning_rate,
                        per_device_batch_size=batch_size
                    )
                elif model_type == 'audio':
                    trainer = els.audio.setup_whisper_trainer(
                        model=model,
                        processor=tokenizer,
                        dataset=task_dataset,
                        config=els.audio.AudioConfig(
                            batch_size=batch_size or 2,
                            learning_rate=learning_rate,
                            max_steps=steps_per_task
                        )
                    )
                elif model_type == 'classification':
                    # Classification trainer
                    trainer = els.classification.setup_classification_trainer(
                        model=model,
                        tokenizer=tokenizer,
                        dataset=task_dataset,
                        output_dir="./outputs",
                        max_steps=steps_per_task,
                        learning_rate=learning_rate,
                        per_device_train_batch_size=batch_size or 16,
                    )
                elif training_method == 'dpo':
                    # DPO trainer
                    import copy
                    ref_model = copy.deepcopy(model)
                    ref_model.eval()
                    for p in ref_model.parameters():
                        p.requires_grad = False

                    dpo_config = els.rl.RLConfig(
                        beta=params.get('dpo_beta', 0.1),
                        learning_rate=learning_rate,
                        batch_size=batch_size or 2,
                        max_steps=steps_per_task,
                        max_length=max_seq_length,
                        max_prompt_length=params.get('max_prompt_length', 256)
                    )
                    trainer = els.rl.setup_dpo_trainer(
                        model=model,
                        ref_model=ref_model,
                        tokenizer=tokenizer,
                        dataset=task_dataset,
                        config=dpo_config
                    )
                elif training_method in ('rlhf', 'ppo'):
                    # PPO/RLHF trainer
                    reward_model_name = params.get('reward_model')
                    if reward_model_name:
                        reward_model, _ = els.rl.load_reward_model(reward_model_name)
                        ppo_config = els.rl.RLConfig(
                            algorithm="ppo",
                            learning_rate=learning_rate,
                            batch_size=batch_size or 4,
                            max_steps=steps_per_task,
                        )
                        trainer = els.rl.setup_ppo_trainer(
                            model=model,
                            tokenizer=tokenizer,
                            reward_model=reward_model,
                            dataset=task_dataset,
                            config=ppo_config
                        )
                    else:
                        print("[WARN] RLHF/PPO requested but no reward_model specified. Falling back to SFT.")
                        trainer = els.llm.setup_trainer(
                            model=model, tokenizer=tokenizer, dataset=task_dataset,
                            output_dir="./outputs", max_steps=steps_per_task,
                            learning_rate=learning_rate, per_device_batch_size=batch_size,
                            gradient_accumulation_steps=gradient_accumulation_steps,
                            warmup_steps=warmup_steps, optim=optimizer,
                            lr_scheduler_type=scheduler_type, seed=seed,
                            weight_decay=weight_decay, max_grad_norm=gradient_clipping,
                        )
                elif training_method == 'orpo':
                    # ORPO trainer (no reference model needed)
                    orpo_config = els.rl.RLConfig(
                        algorithm="orpo",
                        learning_rate=learning_rate,
                        batch_size=batch_size or 2,
                        max_steps=steps_per_task,
                        max_length=max_seq_length,
                    )
                    trainer = els.rl.setup_orpo_trainer(
                        model=model,
                        tokenizer=tokenizer,
                        dataset=task_dataset,
                        config=orpo_config
                    )
                elif training_method == 'pretrain':
                    # Pre-training from scratch: full weights, CLM objective, packing enabled
                    print("[TRAIN] 🏗️ Pre-training mode: full model weights, no LoRA")
                    trainer = els.llm.setup_trainer(
                        model=model,
                        tokenizer=tokenizer,
                        dataset=task_dataset,
                        output_dir="./outputs",
                        max_steps=steps_per_task,
                        learning_rate=learning_rate,
                        per_device_batch_size=batch_size,
                        gradient_accumulation_steps=gradient_accumulation_steps,
                        warmup_steps=warmup_steps,
                        optim=optimizer,
                        lr_scheduler_type=scheduler_type,
                        seed=seed,
                        weight_decay=weight_decay,
                        max_grad_norm=gradient_clipping,
                    )
                else:
                    # LLM SFT - create with auto batch size if batch_size is None
                    trainer = els.llm.setup_trainer(
                        model=model,
                        tokenizer=tokenizer,
                        dataset=task_dataset,
                        output_dir="./outputs",
                        max_steps=steps_per_task,
                        learning_rate=learning_rate,
                        per_device_batch_size=batch_size,
                        gradient_accumulation_steps=gradient_accumulation_steps,
                        warmup_steps=warmup_steps,
                        optim=optimizer,
                        lr_scheduler_type=scheduler_type,
                        seed=seed,
                        weight_decay=weight_decay,
                        max_grad_norm=gradient_clipping,
                    )
                print("[TRAIN] 🔧 Trainer created (will be reused for subsequent tasks)")
            else:
                # REUSE trainer: just swap dataset and reset steps
                # Tokenize new dataset the same way the trainer expects
                if model_type == 'llm' or model_type not in ('vision', 'audio'):
                    if hasattr(task_dataset, 'column_names') and 'text' in task_dataset.column_names:
                        task_dataset = task_dataset.map(
                            lambda examples: tokenizer(
                                examples['text'],
                                truncation=True,
                                max_length=params.get('max_seq_length', 2048),
                                padding="max_length",
                            ),
                            batched=True,
                            remove_columns=task_dataset.column_names,
                        )
                    trainer.train_dataset = task_dataset
                else:
                    trainer.train_dataset = task_dataset

                # Reset max_steps for this task
                trainer.args.max_steps = tasks_completed * steps_per_task + steps_per_task

            # Train
            trainer.train(resume_from_checkpoint=False if tasks_completed > 0 else None)

            # Get loss
            task_loss = 0.0
            if hasattr(trainer, 'state') and trainer.state.log_history:
                for log in reversed(trainer.state.log_history):
                    if 'loss' in log:
                        task_loss = log['loss']
                        break

            total_loss += task_loss
            tasks_completed += 1

            # Report task completion
            SESSION.post(f"{MASTER_URL}/api/job/task_complete", json={
                'job_id': job_id,
                'task_id': task_id,
                'worker_id': worker_id,
                'steps': steps_per_task
            }, timeout=5)

            # Metrics
            SESSION.post(f"{MASTER_URL}/api/job/metrics", json={
                'job_id': job_id,
                'worker_id': worker_id,
                'step': tasks_completed * steps_per_task,
                'loss': task_loss,
                'learning_rate': learning_rate,
                'throughput': count / max(time.time() - task_start_time, 0.1)  # samples/sec
            }, timeout=5)

            # Report loss and progress to dashboard
            try:
                avg_loss = total_loss / tasks_completed if tasks_completed > 0 else 0
                max_steps = params.get('max_steps', 0)
                current_step = tasks_completed * steps_per_task
                progress = int((current_step / max_steps) * 100) if max_steps > 0 else 0
                progress = min(progress, 99)  # Don't report 100% until truly done
                SESSION.post(f"{MASTER_URL}/api/job/client-progress", json={
                    'job_id': job_id,
                    'status': 'ACTIVE',
                    'loss': avg_loss,
                    'progress': progress
                }, timeout=5)
            except Exception:
                pass

            # Apply Differential Privacy to gradients (Phase 3)
            if dp_wrapper is not None and model is not None:
                try:
                    grad_dict = {}
                    for name, param in model.named_parameters():
                        if param.grad is not None:
                            grad_dict[name] = param.grad.clone()
                    if grad_dict:
                        noisy_grads = dp_wrapper.process_gradients(grad_dict)
                        # Apply DP gradients back to model
                        for name, param in model.named_parameters():
                            if name in noisy_grads:
                                param.grad = noisy_grads[name]
                        eps_spent, delta_spent = dp_wrapper.get_privacy_spent()
                        if tasks_completed % 5 == 0:
                            print(f"[DP] 📊 Privacy spent: ε={eps_spent:.2f}, δ={delta_spent:.1e}")
                except Exception as e:
                    print(f"[DP] ⚠️ DP gradient processing failed: {e}")

            # Send compressed gradients to coordinator/master
            if gradient_compressor is not None and model is not None:
                try:
                    compressed_grads = compress_torch_gradients(model, gradient_compressor)
                    if compressed_grads:
                        import base64 as b64_mod
                        # Serialize compressed sparse gradients
                        grad_payload = {}
                        for name, data in compressed_grads.items():
                            # Phase 2: Encrypt gradient data if E2E channel exists
                            if e2e_channel:
                                data = e2e_channel.encrypt(data)
                            grad_payload[name] = b64_mod.b64encode(data).decode('utf-8')
                        target_url = get_checkpoint_target()
                        SESSION.post(f"{target_url}/api/job/gradient", json={
                            'worker_id': worker_id,
                            'job_id': job_id,
                            'step': tasks_completed * steps_per_task,
                            'gradients': grad_payload,
                            'compressed': True,
                            'encrypted': e2e_channel is not None
                        }, timeout=10)
                        stats = gradient_compressor.get_stats()
                        if tasks_completed % 5 == 0:
                            print(f"[COMPRESS] 📊 Ratio: {stats['compression_ratio']:.1f}x, k={stats['current_k']:.4f}")
                        # Adapt compression based on loss
                        gradient_compressor.adapt_k(task_loss)
                except Exception as e:
                    print(f"[COMPRESS] ⚠️ Gradient send failed: {e}")

            # LoRA-only Checkpoint Sync (every N tasks, default 5)
            if tasks_completed % checkpoint_interval == 0:
                try:
                    weights_b64 = _save_lora_checkpoint_bytes(model)

                    # Phase 2: Encrypt checkpoint if E2E channel exists
                    checkpoint_encrypted = False
                    if e2e_channel:
                        try:
                            raw = b64_mod.b64decode(weights_b64) if 'b64_mod' in dir() else __import__('base64').b64decode(weights_b64)
                            encrypted = e2e_channel.encrypt(raw)
                            weights_b64 = __import__('base64').b64encode(encrypted).decode('utf-8')
                            checkpoint_encrypted = True
                        except Exception as enc_e:
                            print(f"[CHECKPOINT] ⚠️ Encryption failed: {enc_e}")

                    # Phase 5: Save encrypted copy locally
                    if secure_storage:
                        try:
                            import base64 as b64_local
                            ckpt_bytes = b64_local.b64decode(weights_b64)
                            secure_storage.save(job_id, f"checkpoint_{tasks_completed * steps_per_task}", ckpt_bytes)
                        except Exception:
                            pass

                    target_url = get_checkpoint_target()
                    SESSION.post(f"{target_url}/api/job/checkpoint", json={
                        'job_id': job_id,
                        'worker_id': worker_id,
                        'weights': weights_b64,
                        'step': tasks_completed * steps_per_task,
                        'lora_only': True,
                        'encrypted': checkpoint_encrypted
                    }, timeout=30)
                    print(f"[CHECKPOINT] 📤 LoRA checkpoint uploaded at task {tasks_completed}" +
                          (" (encrypted)" if checkpoint_encrypted else ""))
                except Exception as e:
                    print(f"[CHECKPOINT] ⚠️ Upload failed: {e}")

                # Auto-save to versioned checkpoint store (local)
                if checkpoint_store is not None:
                    try:
                        import pickle
                        import zlib as zlib_mod
                        trainable = {k: v.cpu() for k, v in model.state_dict().items()
                                     if 'lora' in k.lower() or 'adapter' in k.lower()}
                        if not trainable:
                            trainable = model.state_dict()
                        raw = pickle.dumps(trainable)
                        compressed_ckpt = zlib_mod.compress(raw, level=3)
                        path, ver = checkpoint_store.save(
                            compressed_ckpt,
                            step=tasks_completed * steps_per_task,
                            contributors=[worker_id]
                        )
                        print(f"[CHECKPOINT] 💾 Auto-saved v{ver} at step {tasks_completed * steps_per_task}")
                    except Exception as e:
                        print(f"[CHECKPOINT] ⚠️ Auto-save failed: {e}")

            # Download merged checkpoint every 10 tasks (to sync with others)
            if tasks_completed % (checkpoint_interval * 2) == 0 and tasks_completed > 0:
                try:
                    target_url = get_checkpoint_target()
                    ckpt_resp = SESSION.get(f"{target_url}/api/job/latest_checkpoint", timeout=10)
                    ckpt_data = ckpt_resp.json()
                    if ckpt_data.get('weights') and ckpt_data['step'] > tasks_completed * steps_per_task - 20:
                        print(f"[CHECKPOINT] 📥 Syncing checkpoint from step {ckpt_data['step']}")
                except Exception:
                    pass

            print(f"[TASK] ✅ Task {task_id} complete! Loss: {task_loss:.4f}")

        except requests.exceptions.RequestException as e:
            print(f"[WORKER] ⚠️ Network error: {e}")
            prefetch_future = None
            time.sleep(5)
        except Exception as e:
            print(f"[WORKER] ❌ Error: {e}")
            import traceback
            traceback.print_exc()
            prefetch_future = None
            time.sleep(2)

    # Shutdown prefetch executor
    prefetch_executor.shutdown(wait=False)

    # ========== SECURITY CLEANUP ==========
    # Phase 5: Auto-wipe all secure data from disk
    if secure_storage:
        try:
            secure_storage.wipe_job(job_id)
            print(f"[SECURITY] 🧹 Secure data wiped for job {job_id}")
        except Exception as e:
            print(f"[SECURITY] ⚠️ Secure wipe failed: {e}")

    # Phase 6: Zero cryptographic keys from memory
    if secure_key_store:
        try:
            secure_key_store.delete(f"e2e_send_{job_id}")
            secure_key_store.delete(f"e2e_recv_{job_id}")
            print(f"[SECURITY] 🧠 Cryptographic keys zeroed from memory")
        except Exception:
            pass

    if memory_guard:
        try:
            memory_guard.__exit__(None, None, None)
        except Exception:
            pass

    # Report final DP budget if used
    if dp_wrapper:
        eps, delta = dp_wrapper.get_privacy_spent()
        print(f"[DP] 📊 Final privacy budget spent: ε={eps:.2f}, δ={delta:.1e}")

    # ========== PHASE 3: FINALIZE ==========
    avg_loss = total_loss / max(tasks_completed, 1)
    print(f"[WORKER] 📊 Completed {tasks_completed} tasks, avg loss: {avg_loss:.4f}")

    # Smart Save: LoRA-only with disk space check
    print("[SAVE] 💾 Saving LoRA Checkpoint...")
    checkpoint_dir = "./checkpoints"
    os.makedirs(checkpoint_dir, exist_ok=True)

    # Check disk space before saving
    disk_usage = shutil.disk_usage(checkpoint_dir)
    free_gb = disk_usage.free / (1024 ** 3)
    print(f"[SAVE] 💿 Free disk space: {free_gb:.1f} GB")

    # Clean old intermediate checkpoints to free space
    outputs_dir = "./outputs"
    if os.path.exists(outputs_dir):
        for item in os.listdir(outputs_dir):
            item_path = os.path.join(outputs_dir, item)
            if os.path.isdir(item_path) and item.startswith("checkpoint-"):
                shutil.rmtree(item_path, ignore_errors=True)
                print(f"[SAVE] 🗑️ Cleaned intermediate checkpoint: {item}")

    if free_gb < 1.0:
        print("[SAVE] ⚠️ Low disk space! Saving LoRA-only (minimal).")

    # Save LoRA adapter only (much smaller than full model)
    lora_save_path = os.path.join(checkpoint_dir, "lora_adapter")
    try:
        model.save_pretrained(lora_save_path)
        print(f"[SAVE] ✅ LoRA adapter saved to {lora_save_path}")
    except Exception as e:
        print(f"[SAVE] ⚠️ save_pretrained failed ({e}), falling back to state_dict")
        # Fallback: save only LoRA/adapter params
        lora_state = {k: v.cpu() for k, v in model.state_dict().items()
                      if 'lora' in k.lower() or 'adapter' in k.lower()}
        if lora_state:
            save_path = os.path.join(checkpoint_dir, "lora_weights.pt")
            torch.save(lora_state, save_path)
            print(f"[SAVE] ✅ LoRA weights saved ({len(lora_state)} tensors)")
        else:
            save_path = os.path.join(checkpoint_dir, "model_latest.pt")
            torch.save(model.state_dict(), save_path)
            print(f"[SAVE] ✅ Full model saved (no LoRA params detected)")

    # Upload final checkpoint (LoRA-only, compressed)
    for attempt in range(3):
        try:
            weights_b64 = _save_lora_checkpoint_bytes(model)
            target_url = get_checkpoint_target()
            SESSION.post(f"{target_url}/api/job/checkpoint", json={
                'job_id': job_id,
                'worker_id': worker_id,
                'weights': weights_b64,
                'step': 'final',
                'lora_only': True
            }, timeout=120)
            print("[SAVE] ☁️ Final LoRA checkpoint uploaded to Master.")
            break
        except Exception as e:
            print(f"[SAVE] ⚠️ Final upload attempt {attempt+1}/3 failed: {e}")
            if attempt < 2:
                time.sleep(5)

    # Notify Master that this worker is done
    try:
        SESSION.post(
            f"{MASTER_URL}/api/job/complete",
            json={
                'job_id': job_id,
                'worker_id': worker_id,
                'status': 'SUCCESS',
                'final_loss': avg_loss,
                'tasks_completed': tasks_completed
            },
            timeout=10
        )
        print("[WORKER] 💸 Job completion reported to Master.")
    except Exception as e:
        print(f"[WORKER] ⚠️ Completion report failed: {e}")

    # Report COMPLETED to dashboard (client-progress endpoint)
    try:
        SESSION.post(f"{MASTER_URL}/api/job/client-progress", json={
            'job_id': job_id, 'status': 'COMPLETED', 'progress': 100,
            'loss': avg_loss, 'message': 'Training completed successfully!'
        }, timeout=10)
    except Exception:
        pass

    print("[WORKER] ✅ Work Stealing Complete!")

def run_prebuilt_legacy(config, start, count):
    # ... (Keep existing code for rollback/hybrid support) ...
    try:
        from datasets import load_dataset
        from transformers import AutoModelForSequenceClassification, AutoTokenizer, TrainingArguments, Trainer
    except ImportError as e:
        print(f"[RUNNER] ❌ ImportError: {e}")
        sys.exit(1)
    except Exception as e:
        import traceback
        print(f"[RUNNER] ❌ Unexpected error during imports: {e}")
        traceback.print_exc()
        sys.exit(1)
    
    # Robust parameter extraction
    params = config.get('hyperparameters') or config.get('HyperParameters', {})
    
    model_id = config.get('model_id') or config.get('model_name') or params.get('model_id') or params.get('model_name')
    dataset_name = config.get('dataset') or config.get('dataset_path') or params.get('dataset')
    
    if not model_id:
        print("[RUNNER] ❌ Error: Missing model_id in config")
        sys.exit(1)
        
    if not dataset_name:
        print("[RUNNER] ❌ Error: Missing dataset in config")
        sys.exit(1)
    
    print(f"[DATA] 🌊 Streaming dataset '{dataset_name}'...", flush=True)
    try:
        # Special handling for wikitext which requires a config name
        if 'wikitext' in dataset_name.lower():
            try:
                # Try default config first if none provided
                dataset = load_dataset(dataset_name, "wikitext-2-raw-v1", split="train", streaming=True)
                print("[DATA] ℹ️ Auto-selected config: wikitext-2-raw-v1", flush=True)
            except:
                # Fallback or original attempt
                dataset = load_dataset(dataset_name, split="train", streaming=True)
        else:
            print(f"[DATA] ⏳ Downloading '{dataset_name}' from HuggingFace Hub (this may take a moment)...", flush=True)
            dataset = load_dataset(dataset_name, split="train", streaming=True)
            
        print("[DATA] ℹ️ Dataset loaded, creating shard...", flush=True)
        my_shard = dataset.skip(start).take(count)
        
        # Verify if shard has data (peek)
        try:
            print("[DATA] ℹ️ Verifying shard data...", flush=True)
            first_item = next(iter(my_shard))
            print("[DATA] ✅ Dataset verification passed (data available)", flush=True)
        except StopIteration:
            print(f"[DATA] ❌ Error: Dataset shard is empty! (Start: {start}, Count: {count})", flush=True)
            print("[DATA] 💡 This might mean the dataset is smaller than the requested shard start index.", flush=True)
            sys.exit(1)
        except Exception as e:
            import traceback
            print(f"[DATA] ❌ Unexpected error during verification: {e}", flush=True)
            traceback.print_exc()
            sys.exit(1)
            
        # Re-create shard since valid
        my_shard = dataset.skip(start).take(count)
        print("[DATA] ℹ️ Shard re-created ready for processing", flush=True)
            
    except Exception as e:
        import traceback
        print(f"[RUNNER] ❌ Failed to load dataset: {e}", flush=True)
        traceback.print_exc()
        sys.exit(1)
    
    try:
        tokenizer = AutoTokenizer.from_pretrained(model_id)
        if tokenizer.pad_token is None:
            tokenizer.pad_token = tokenizer.eos_token
            
        def tokenize_function(examples): 
            text = examples.get("text", "") or examples.get("content", "")
            return tokenizer(text, padding="max_length", truncation=True, max_length=128)
            
        tokenized_dataset = my_shard.map(tokenize_function, batched=False)
    except Exception as e:
        print(f"[RUNNER] ❌ Failed to tokenizer: {e}")
        sys.exit(1)
    
    model = AutoModelForSequenceClassification.from_pretrained(model_id, num_labels=2)
    if tokenizer.pad_token_id is not None:
        model.config.pad_token_id = tokenizer.pad_token_id

    job_id = os.environ.get("ELYSIUM_JOB_ID", "unknown")
    worker_id = os.environ.get("ELYSIUM_WORKER_ID", "unknown")
    max_steps = config.get('max_steps', 10)

    # Report job is now ACTIVE
    try:
        SESSION.post(f"{MASTER_URL}/api/job/client-progress", json={
            'job_id': job_id, 'status': 'ACTIVE', 'progress': 0,
            'message': f'Training started: {model_id}'
        }, timeout=5)
    except Exception:
        pass

    # Custom callback to report progress during training
    from transformers import TrainerCallback
    class ProgressCallback(TrainerCallback):
        def on_step_end(self, args, state, control, **kwargs):
            if state.max_steps > 0:
                progress = int((state.global_step / state.max_steps) * 100)
                loss = None
                lr = None
                if state.log_history:
                    for entry in reversed(state.log_history):
                        if 'loss' in entry:
                            loss = entry['loss']
                            lr = entry.get('learning_rate')
                            break
                try:
                    SESSION.post(f"{MASTER_URL}/api/job/client-progress", json={
                        'job_id': job_id, 'status': 'ACTIVE',
                        'progress': progress, 'loss': loss
                    }, timeout=5)
                except Exception:
                    pass
                # Also report metrics for dashboard chart and step count
                if loss is not None:
                    try:
                        SESSION.post(f"{MASTER_URL}/api/job/metrics", json={
                            'job_id': job_id,
                            'step': state.global_step,
                            'loss': loss,
                            'learning_rate': lr or 0.0
                        }, timeout=5)
                    except Exception:
                        pass

    # Use config output_dir so model is saved where master expects it
    output_dir = config.get('output_dir', './results')
    os.makedirs(output_dir, exist_ok=True)

    # Enable GPU performance flags
    if torch.cuda.is_available():
        torch.backends.cudnn.benchmark = True
        torch.backends.cuda.matmul.allow_tf32 = True
        torch.backends.cudnn.allow_tf32 = True

    fp16 = torch.cuda.is_available() and not torch.cuda.is_bf16_supported()
    bf16 = torch.cuda.is_available() and torch.cuda.is_bf16_supported()

    training_args = TrainingArguments(
        output_dir=output_dir,
        per_device_train_batch_size=config.get('batch_size', 8),
        gradient_accumulation_steps=config.get('gradient_accumulation_steps', 4),
        max_steps=max_steps,
        logging_steps=1,
        fp16=fp16,
        bf16=bf16,
        dataloader_pin_memory=torch.cuda.is_available(),
        dataloader_num_workers=4 if torch.cuda.is_available() else 0,
        report_to="none",
    )
    trainer = Trainer(model=model, args=training_args, train_dataset=tokenized_dataset,
                      callbacks=[ProgressCallback()])
    trainer.train()

    # Report completion
    final_loss = None
    if hasattr(trainer, 'state') and trainer.state.log_history:
        for log in reversed(trainer.state.log_history):
            if 'loss' in log:
                final_loss = log['loss']
                break

    # Save final model to output directory for download
    try:
        model.save_pretrained(output_dir)
        tokenizer.save_pretrained(output_dir)
        print(f"[RUNNER] ✅ Final model saved to {output_dir}")
    except Exception as e:
        print(f"[RUNNER] ⚠️ Local model save failed: {e}")

    # Upload final model weights to master (backup via API)
    for attempt in range(3):
        try:
            weights_b64 = _save_lora_checkpoint_bytes(model)
            SESSION.post(f"{MASTER_URL}/api/job/checkpoint", json={
                'job_id': job_id,
                'worker_id': worker_id,
                'weights': weights_b64,
                'step': 'final',
                'lora_only': False
            }, timeout=120)
            print("[RUNNER] ✅ Final model weights uploaded to Master.")
            break
        except Exception as e:
            print(f"[RUNNER] ⚠️ Final weights upload attempt {attempt+1}/3 failed: {e}")
            if attempt < 2:
                time.sleep(5)

    # Report job completion to /api/job/complete (updates CLIENT_JOBS + DB)
    try:
        SESSION.post(f"{MASTER_URL}/api/job/complete", json={
            'job_id': job_id,
            'worker_id': worker_id,
            'status': 'SUCCESS',
            'final_loss': final_loss or 0.0,
            'tasks_completed': 1
        }, timeout=10)
    except Exception as e:
        print(f"[RUNNER] ⚠️ Job complete report failed: {e}")

    # Also report to client-progress endpoint for dashboard
    try:
        SESSION.post(f"{MASTER_URL}/api/job/client-progress", json={
            'job_id': job_id, 'status': 'COMPLETED', 'progress': 100,
            'loss': final_loss, 'message': 'Training completed successfully!'
        }, timeout=10)
        print("[RUNNER] Job completion reported to Master.")
    except Exception as e:
        print(f"[RUNNER] ⚠️ Completion report failed: {e}")

if __name__ == "__main__":
    run()
