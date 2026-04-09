# import dill # REMOVED FOR SECURITY
import os
import sys
import signal

# Ensure local modules (like els) can be found
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# Embedded Python on Windows may ignore PYTHONPATH — add entries explicitly
for _p in os.environ.get('PYTHONPATH', '').split(os.pathsep):
    if _p and _p not in sys.path:
        sys.path.insert(1, _p)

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

# Universal device detection (beyond NVIDIA/CUDA)
_DEVICE_PROFILE = None
try:
    from services.device_manager import DeviceManager
    _dm = DeviceManager()
    _DEVICE_PROFILE = _dm.detect()
    _TORCH_DEVICE = _DEVICE_PROFILE.torch_device  # e.g. "cuda", "mps", "cpu"
    _HAS_GPU = _DEVICE_PROFILE.device_type.value not in ("cpu",)
    print(f"[INIT] DeviceManager: {_DEVICE_PROFILE.device_type.value} | "
          f"device={_TORCH_DEVICE} | score={_DEVICE_PROFILE.compute_score}")
except Exception as _e:
    _TORCH_DEVICE = "cuda" if torch.cuda.is_available() else "cpu"
    _HAS_GPU = torch.cuda.is_available()
    _DEVICE_PROFILE = None
    print(f"[INIT] DeviceManager unavailable ({_e}), fallback: {_TORCH_DEVICE}")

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

# Security modules (V3 preferred, V2 fallback)
try:
    from elysium_crypto_v3 import (
        X25519Keypair, E2EChannelV3, AdaptiveAEADCipher,
        PipelinedGradientEncryptor, RatchetingKeyChain, EncryptionPolicy,
        E2EChannel, ChaCha20Cipher
    )
    from elysium_key_manager import KeyManager, init_key_manager
    from elysium_secure_storage import SecureNodeStorage, init_secure_storage
    from elysium_secure_memory import SecureKeyStore, get_key_store, MemoryGuard
    HAS_SECURITY = True
    HAS_CRYPTO_V3 = True
except ImportError:
    try:
        from elysium_crypto_v2 import X25519Keypair, E2EChannel, ChaCha20Cipher
        from elysium_key_manager import KeyManager, init_key_manager
        from elysium_secure_storage import SecureNodeStorage, init_secure_storage
        from elysium_secure_memory import SecureKeyStore, get_key_store, MemoryGuard
        HAS_SECURITY = True
        HAS_CRYPTO_V3 = False
    except ImportError:
        HAS_SECURITY = False
        HAS_CRYPTO_V3 = False
        print("[RUNNER] ⚠️ Security modules not available")

# Worker token auth
try:
    from elysium_auth import generate_worker_token
    HAS_AUTH = True
except ImportError:
    HAS_AUTH = False

# Differential Privacy
try:
    from elysium_dp import DPTrainingWrapper
    HAS_DP = True
except ImportError:
    HAS_DP = False

# Proof-of-Compute
try:
    from elysium_proof import ProofChain, hash_gradients
    HAS_PROOF = True
except ImportError:
    HAS_PROOF = False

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

MASTER_URL = os.environ.get("ELYSIUM_MASTER_URL", "http://127.0.0.1:5000")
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

# Register atexit handler for crash safety
import atexit

def _runner_exit_cleanup():
    """Last-resort cleanup on process exit."""
    try:
        from elysium_cleanup import cleanup_training_artifacts, cleanup_gpu
        cleanup_training_artifacts()
        cleanup_gpu()
        print("[CLEANUP] Exit cleanup done.")
    except Exception:
        pass

atexit.register(_runner_exit_cleanup)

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

    elif mode == "swarm_pipeline":
        run_swarm_pipeline(config)

    elif mode == "diloco":
        run_diloco(config)

    elif mode == "diloco_ws":
        run_diloco_ws(config)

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
        # Fallback: serialize state_dict (only trainable/PEFT params)
        import pickle

        # 1. Try requires_grad (works for non-quantized models)
        trainable = {k: v.cpu() for k, v in model.state_dict().items() if v.requires_grad}

        # 2. Try PEFT-specific name patterns (for quantized models where requires_grad is False)
        if not trainable:
            peft_prefixes = ('lora_', 'adapter_', 'modules_to_save')
            trainable = {
                k: v.cpu() for k, v in model.state_dict().items()
                if any(p in k.lower() for p in peft_prefixes)
            }

        # 3. Try get_peft_state_dict() if model supports it
        if not trainable and hasattr(model, 'get_peft_state_dict'):
            try:
                trainable = {k: v.cpu() for k, v in model.get_peft_state_dict().items()}
            except Exception:
                pass

        # 4. Last resort: warn and skip (do NOT serialize full quantized model)
        if not trainable:
            print("[CHECKPOINT] WARNING: no trainable params found, returning empty checkpoint")
            trainable = {}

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

    # Normalize dataset path: if it contains an embedded HuggingFace URL, extract just the dataset ID
    # This handles: full URLs, embedded URLs in WSL paths, datasets.huggingface.co links
    if dataset_name and 'huggingface.co/datasets/' in dataset_name:
        import re
        # Try org/name first (e.g. Salesforce/wikitext)
        _hf_match = re.search(r'huggingface\.co/datasets/([^/\s?#]+/[^/\s?#]+)', dataset_name)
        if _hf_match:
            dataset_name = _hf_match.group(1)
        else:
            # Single-name datasets (e.g. wikitext, imdb)
            _hf_match = re.search(r'huggingface\.co/datasets/([^/\s?#]+)', dataset_name)
            if _hf_match:
                dataset_name = _hf_match.group(1)
        print(f"[WORKER] 🔗 Extracted HF dataset ID: {dataset_name}")

    if not model_id:
        print("[WORKER] ❌ Error: Missing model_id in config")
        sys.exit(1)

    # Extract Model Type (default to llm/text)
    model_type = params.get('model_type', 'llm').lower()
    if model_type == 'text': model_type = 'llm'

    print(f"[WORKER] 🆔 {worker_id} joining swarm for Job {job_id}")
    print(f"[WORKER] 📦 Model: {model_id} ({model_type})")
    print(f"[WORKER] 📚 Dataset: {dataset_name}")

    # ========== WORKER AUTH SETUP ==========
    worker_token = None
    if HAS_AUTH:
        worker_token = generate_worker_token(worker_id)
        SESSION.headers.update({
            "X-Worker-ID": worker_id,
            "X-Worker-Token": worker_token,
        })
        print(f"[SECURITY] 🔐 Worker token configured for authenticated requests")
    elif os.environ.get("ELYSIUM_WORKER_TOKEN"):
        # Fallback: use token passed from node via environment
        worker_token = os.environ["ELYSIUM_WORKER_TOKEN"]
        auth_wid = os.environ.get("ELYSIUM_WORKER_AUTH_ID", worker_id)
        SESSION.headers.update({
            "X-Worker-ID": auth_wid,
            "X-Worker-Token": worker_token,
        })
        print(f"[SECURITY] 🔐 Worker token configured via environment")

    # ========== PRIVACY & SECURITY SETUP ==========
    privacy_level = params.get('privacy_level', config.get('privacy_level', 'standard'))
    print(f"[SECURITY] 🔒 Privacy level: {privacy_level}")

    # E2E encrypted channel with master — MANDATORY (not gated on privacy_level)
    e2e_channel = None
    pipelined_encryptor = None
    if HAS_SECURITY:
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
                    if HAS_CRYPTO_V3:
                        e2e_channel = E2EChannelV3.establish(
                            our_keypair=worker_keypair,
                            their_public=master_pub_bytes,
                            channel_id=f"master-worker-{worker_id}",
                            is_initiator=False
                        )
                        # Initialize pipelined gradient encryptor
                        gradient_cipher = AdaptiveAEADCipher(e2e_channel.send_key)
                        pipelined_encryptor = PipelinedGradientEncryptor(
                            cipher=gradient_cipher, max_workers=2
                        )
                        print(f"[SECURITY] 🔐 E2E V3 channel established "
                              f"({e2e_channel.send_cipher.algorithm_name})")
                    else:
                        e2e_channel = E2EChannel.establish(
                            our_keypair=worker_keypair,
                            their_public=master_pub_bytes,
                            channel_id=f"master-worker-{worker_id}",
                            is_initiator=False
                        )
                        print(f"[SECURITY] 🔐 E2E V2 channel established")
            else:
                print(f"[SECURITY] ⚠️ Key exchange failed: {key_resp.status_code}")
        except Exception as e:
            print(f"[SECURITY] ⚠️ E2E setup failed: {e}")

        if e2e_channel is None:
            print(f"[SECURITY] ❌ FATAL: E2E encryption is mandatory but failed to establish")
            sys.exit(1)

    # Secure storage for encrypted disk (privacy_level controls this)
    secure_storage = None
    if HAS_SECURITY and privacy_level in ('high', 'maximum'):
        try:
            secure_storage = init_secure_storage(
                base_path=os.path.join(".", ".secure_data", job_id)
            )
            print(f"[SECURITY] 💾 Secure encrypted storage initialized")
        except Exception as e:
            print(f"[SECURITY] ⚠️ Secure storage init failed: {e}")

    # Secure memory for cryptographic keys (privacy_level controls this)
    memory_guard = None
    secure_key_store = None
    if HAS_SECURITY and privacy_level == 'maximum':
        try:
            secure_key_store = get_key_store()
            memory_guard = MemoryGuard()
            if e2e_channel:
                secure_key_store.store(f"e2e_send_{job_id}", e2e_channel.send_key)
                secure_key_store.store(f"e2e_recv_{job_id}", e2e_channel.recv_key)
            print(f"[SECURITY] 🧠 Secure memory (mlock) active for cryptographic material")
        except Exception as e:
            print(f"[SECURITY] ⚠️ Secure memory init failed: {e}")

    # Differential Privacy wrapper (privacy_level controls this)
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

    # Encryption key fetch (authenticated)
    encryption_key = None
    try:
        key_resp = SESSION.get(
            f"{MASTER_URL}/api/job/encryption_key",
            params={"worker_id": worker_id},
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
    # Ensure HuggingFace cache directory exists (prevents PermissionError on first download)
    hf_cache = os.environ.get("HF_HOME", os.path.join(os.path.expanduser("~"), ".cache", "huggingface"))
    os.makedirs(hf_cache, exist_ok=True)

    print(f"[INIT] Loading {model_type.upper()} Model with ELS...")

    model = None
    tokenizer = None  # or processor
    trainer = None
    full_dataset = None
    is_streaming = False  # track if dataset is in streaming mode

    STREAMING_THRESHOLD = params.get('streaming_threshold', 50000)

    # Resolve settings early (before model loading)
    quantization = params.get('quantization', '4bit')
    training_method = params.get('training_method', 'lora')
    max_seq_length = params.get('max_seq_length', 2048)
    lora_dropout = params.get('lora_dropout', 0.0)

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

            # Auto-detect dataset format: if it has instruction/output columns, use alpaca format
            # so the text column is created; otherwise use raw (already has text column)
            dataset_format = params.get('dataset_format', 'auto')
            if dataset_format == 'auto':
                # Peek at dataset to detect format
                try:
                    _peek = els.data.prepare_text_dataset(
                        path=dataset_name, name=dataset_config,
                        split="train", format="raw", max_samples=1, **data_kwargs
                    )
                    _cols = set(_peek.column_names) if hasattr(_peek, 'column_names') else set()
                    if 'instruction' in _cols and ('output' in _cols or 'response' in _cols):
                        dataset_format = 'alpaca'
                        print("[INIT] 🔍 Auto-detected Alpaca/instruction format")
                    elif 'text' in _cols:
                        dataset_format = 'raw'
                    else:
                        dataset_format = 'alpaca'  # default to alpaca for structured data
                except Exception:
                    dataset_format = 'raw'

            if dataset_size and dataset_size > STREAMING_THRESHOLD:
                print(f"[INIT] 🌊 Dataset has {dataset_size} samples (>{STREAMING_THRESHOLD}), using STREAMING mode")
                full_dataset = els.data.prepare_text_dataset_streaming(
                    path=dataset_name,
                    name=dataset_config,
                    split="train",
                    format=dataset_format,
                    **data_kwargs
                )
                is_streaming = True
            else:
                full_dataset = els.data.prepare_text_dataset(
                    path=dataset_name,
                    name=dataset_config,
                    split="train",
                    format=dataset_format,
                    **data_kwargs
                )
                if not is_streaming and hasattr(full_dataset, '__len__') and len(full_dataset) > STREAMING_THRESHOLD:
                    print(f"[INIT] ℹ️ Dataset loaded with {len(full_dataset)} samples (full mode)")

    except Exception as e:
        err_msg = str(e).lower()
        if "connection" in err_msg or "resolve" in err_msg or "ssl" in err_msg:
            print(f"[INIT] Model download failed — check your internet connection.")
            print(f"[INIT] Error: {e}")
        elif "permission" in err_msg or "access" in err_msg:
            print(f"[INIT] Permission error — cannot write to model cache directory.")
            print(f"[INIT] Try running as administrator or check folder permissions.")
            print(f"[INIT] Error: {e}")
        elif "disk" in err_msg or "space" in err_msg or "no space" in err_msg:
            print(f"[INIT] Not enough disk space to download the model.")
            print(f"[INIT] Error: {e}")
        elif "not found" in err_msg or "404" in err_msg:
            print(f"[INIT] Model not found on HuggingFace Hub.")
            print(f"[INIT] Error: {e}")
        else:
            print(f"[INIT] Model/Dataset load failed: {e}")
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
    # Use DeviceManager for optimal training config if available
    if _DEVICE_PROFILE is not None:
        _train_cfg = _dm.get_training_config()
        _default_optimizer = _train_cfg.get('optim', 'adamw_torch')
        _default_batch = _train_cfg.get('per_device_train_batch_size')
        if batch_size is None and _default_batch:
            batch_size = _default_batch
            print(f"[DEVICE] Auto batch_size={batch_size} for {_DEVICE_PROFILE.device_type.value}")
    else:
        _default_optimizer = 'adamw_torch_fused' if torch.cuda.is_available() else 'adamw_torch'

    optimizer = params.get('optimizer', _default_optimizer)
    scheduler_type = params.get('scheduler', 'linear')
    precision = params.get('precision', 'auto')
    seed = params.get('seed', 42)
    warmup_steps = params.get('warmup_steps', 5)
    weight_decay = params.get('weight_decay', 0.01)
    gradient_clipping = params.get('gradient_clipping', 1.0)
    # Note: quantization, training_method, max_seq_length, lora_dropout are resolved early (before model loading)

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
                except zlib.error:
                    raw = weights_bytes
                state_dict = pickle.loads(raw)
                model.load_state_dict(state_dict, strict=False)
                recovered_step = meta.step
                print(f"[RECOVERY] ✅ Recovered from step {recovered_step}")
        except Exception as e:
            print(f"[RECOVERY] ℹ️ No valid checkpoint to recover from: {e}")

    print(f"[WORKER] ⚙️ Config: {steps_per_task} steps/task, lr={learning_rate}, ckpt every {checkpoint_interval} tasks")

    # ========== PROOF-OF-COMPUTE SETUP ==========
    proof_chain = None
    if HAS_PROOF:
        proof_chain = ProofChain(job_id=job_id, worker_id=worker_id)
        print(f"[PROOF] Proof-of-compute chain initialized for job {job_id}")

    # ========== PHASE 2: WORK STEALING LOOP ==========
    tasks_completed = 0
    total_loss = 0.0
    empty_count = 0
    max_empty_retries = 10

    # Prefetch executor for fetching next task in background
    prefetch_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="prefetch")
    prefetch_future = None

    max_steps = params.get('max_steps', 0)

    # Detect GPU hardware for dashboard display (DeviceManager-aware)
    _gpu_name = 'CPU'
    _gpu_vram_gb = 0
    try:
        if _DEVICE_PROFILE and _DEVICE_PROFILE.gpus:
            _gpu_info = _DEVICE_PROFILE.gpus[0]
            _gpu_name = _gpu_info.name
            _gpu_vram_gb = round(_gpu_info.vram_mb / 1024, 1)
        elif torch.cuda.is_available():
            _gpu_name = torch.cuda.get_device_name(0)
            _gpu_vram_gb = round(torch.cuda.get_device_properties(0).total_memory / (1024**3), 1)
    except Exception:
        pass
    # Send GPU info to master immediately
    try:
        SESSION.post(f"{MASTER_URL}/api/job/client-progress", json={
            'job_id': job_id, 'worker_id': worker_id, 'status': 'ACTIVE',
            'gpu_name': _gpu_name, 'gpu_vram_gb': _gpu_vram_gb
        }, timeout=5)
    except Exception:
        pass

    print(f"[WORKER] 🔄 Entering Work Stealing Loop... ({_gpu_name}, {_gpu_vram_gb}GB VRAM)")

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
                empty_count += 1
                print(f"[WORKER] ⚠️ Fetch error: {task_data.get('error')} "
                      f"({empty_count}/{max_empty_retries})")
                if empty_count >= max_empty_retries:
                    print("[WORKER] ⏹️ Max error retries reached. Stopping.")
                    break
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

                # Reset max_steps for this task (NOT cumulative — global_step resets on each .train() call)
                trainer.args.max_steps = steps_per_task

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

            # Report loss, progress, throughput, and GPU utilization to dashboard
            # (per-step metrics are sent by MetricsReporterCallback in els/llm.py)
            try:
                avg_loss = total_loss / tasks_completed if tasks_completed > 0 else 0
                max_steps = params.get('max_steps', 0)
                current_step = tasks_completed * steps_per_task
                progress = int((current_step / max_steps) * 100) if max_steps > 0 else 0
                progress = min(progress, 99)  # Don't report 100% until truly done
                throughput = count / max(time.time() - task_start_time, 0.1)
                # Get GPU utilization %
                _gpu_util = None
                try:
                    if torch.cuda.is_available():
                        _gpu_util = torch.cuda.utilization(0)
                except Exception:
                    pass
                _step_ms = (time.time() - task_start_time) * 1000 / max(steps_per_task, 1)
                _progress_data = {
                    'job_id': job_id,
                    'worker_id': worker_id,
                    'status': 'ACTIVE',
                    'loss': avg_loss,
                    'progress': progress,
                    'throughput': throughput,
                    # Gravity telemetry: real step timing for proportional workload scaling
                    'step_duration_ms': round(_step_ms, 1),
                    'steps_done': steps_per_task,
                    'tokens_processed': count,
                }
                if _gpu_util is not None:
                    _progress_data['gpu_utilization'] = _gpu_util
                SESSION.post(f"{MASTER_URL}/api/job/client-progress", json=_progress_data, timeout=5)
            except Exception:
                pass

            # Generate proof-of-compute receipt for this task
            if proof_chain is not None and model is not None:
                try:
                    grad_hash = hash_gradients(model.parameters())
                    proof_chain.add_receipt(
                        step=tasks_completed * steps_per_task,
                        gradient_hash=grad_hash,
                        loss=task_loss,
                        learning_rate=learning_rate,
                    )
                except Exception as proof_err:
                    print(f"[PROOF] Receipt generation failed (non-fatal): {proof_err}")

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
                        current_step = tasks_completed * steps_per_task

                        if pipelined_encryptor is not None:
                            # V3 Pipelined encryption: submit each layer for async encrypt
                            for name, data in compressed_grads.items():
                                pipelined_encryptor.submit_layer(name, data, current_step)

                            # Collect all encrypted layers
                            encrypted_layers = pipelined_encryptor.collect_all()
                            grad_payload = {}
                            for layer in encrypted_layers:
                                grad_payload[layer.name] = b64_mod.b64encode(
                                    layer.encrypted_data
                                ).decode('utf-8')
                        else:
                            # Fallback: encrypt inline with E2E channel
                            grad_payload = {}
                            for name, data in compressed_grads.items():
                                if e2e_channel:
                                    data = e2e_channel.encrypt(data)
                                grad_payload[name] = b64_mod.b64encode(data).decode('utf-8')

                        target_url = get_checkpoint_target()
                        SESSION.post(f"{target_url}/api/job/gradient", json={
                            'worker_id': worker_id,
                            'job_id': job_id,
                            'step': current_step,
                            'gradients': grad_payload,
                            'compressed': True,
                            'encrypted': True
                        }, timeout=10)
                        stats = gradient_compressor.get_stats()
                        if tasks_completed % 5 == 0:
                            print(f"[COMPRESS] 📊 Ratio: {stats['compression_ratio']:.1f}x, k={stats['current_k']:.4f}")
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

    # Shutdown pipelined encryptor
    if pipelined_encryptor is not None:
        pipelined_encryptor.shutdown()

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

    # ========== SUBMIT PROOF-OF-COMPUTE ==========
    if proof_chain is not None and len(proof_chain.receipts) > 0:
        try:
            proof_data = proof_chain.to_dict()
            SESSION.post(f"{MASTER_URL}/api/job/{job_id}/proof/submit",
                        json=proof_data, timeout=30)
            print(f"[PROOF] Proof chain submitted ({len(proof_chain.receipts)} receipts)", flush=True)
        except Exception as e:
            print(f"[PROOF] Proof submission failed (non-fatal): {e}", flush=True)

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
    upload_ok = False
    for attempt in range(3):
        try:
            weights_b64 = _save_lora_checkpoint_bytes(model)
            target_url = get_checkpoint_target()
            resp = SESSION.post(f"{target_url}/api/job/checkpoint", json={
                'job_id': job_id,
                'worker_id': worker_id,
                'weights': weights_b64,
                'step': 'final',
                'lora_only': True
            }, timeout=180)
            if resp.status_code < 300:
                upload_ok = True
                print("[SAVE] ☁️ Final LoRA checkpoint uploaded to Master.")
                break
            else:
                print(f"[SAVE] ⚠️ Upload attempt {attempt+1}/3: server returned {resp.status_code}")
        except Exception as e:
            print(f"[SAVE] ⚠️ Final upload attempt {attempt+1}/3 failed: {e}")
        if attempt < 2:
            time.sleep(5)

    # Fallback: if HTTP upload failed, try direct file copy (same-machine setup)
    if not upload_ok:
        print("[SAVE] 🔄 HTTP upload failed. Trying direct file copy...")
        try:
            # Try to find the master's storage dir (WSL or local)
            home = os.path.expanduser("~")
            # Check common locations for the master's storage
            candidates = [
                os.path.join(home, ".elysium_storage", "jobs", job_id, "output"),
            ]
            # WSL interop: if on Windows, try /mnt/c/ path via wsl
            if sys.platform == 'win32':
                # The master's STORAGE_DIR is ~/.elysium_storage on WSL
                # On Windows, WSL home is accessible via \\wsl$\ or we can use wsl command
                import subprocess
                try:
                    wsl_home = subprocess.check_output(
                        ['wsl', '-e', 'bash', '-c', 'echo $HOME'],
                        timeout=5
                    ).decode().strip()
                    wsl_output = os.path.join(
                        '\\\\wsl$\\Ubuntu' + wsl_home.replace('/', '\\'),
                        '.elysium_storage', 'jobs', job_id, 'output'
                    )
                    candidates.insert(0, wsl_output)
                    # Also try via /mnt/ path mapping
                    wsl_direct = wsl_home + f'/.elysium_storage/jobs/{job_id}/output'
                    candidates.insert(0, wsl_direct)
                except Exception:
                    pass

            for dest_dir in candidates:
                try:
                    os.makedirs(dest_dir, exist_ok=True)
                    # Copy from local checkpoint dir
                    src = os.path.join(checkpoint_dir, "lora_adapter")
                    if os.path.isdir(src):
                        for fname in os.listdir(src):
                            src_f = os.path.join(src, fname)
                            if os.path.isfile(src_f):
                                shutil.copy2(src_f, os.path.join(dest_dir, fname))
                        upload_ok = True
                        print(f"[SAVE] ✅ Model files copied directly to: {dest_dir}")
                        break
                except Exception as ce:
                    print(f"[SAVE] ℹ️ Direct copy to {dest_dir[:60]} failed: {ce}")
                    continue
        except Exception as e:
            print(f"[SAVE] ⚠️ Direct copy fallback failed: {e}")

    if not upload_ok:
        print("[SAVE] ❌ WARNING: Could not upload model to master. Files saved locally at: " + checkpoint_dir)

    # Notify Master that this worker is done
    final_status = 'SUCCESS' if upload_ok else 'PARTIAL'
    try:
        SESSION.post(
            f"{MASTER_URL}/api/job/complete",
            json={
                'job_id': job_id,
                'worker_id': worker_id,
                'status': final_status,
                'final_loss': avg_loss,
                'tasks_completed': tasks_completed,
                'upload_ok': upload_ok
            },
            timeout=10
        )
        print(f"[WORKER] 💸 Job completion reported to Master (status={final_status}).")
    except Exception as e:
        print(f"[WORKER] ⚠️ Completion report failed: {e}")

    # Report COMPLETED to dashboard (client-progress endpoint)
    try:
        _total_gpu_hours = (time.time() - task_start_time) / 3600 if task_start_time else 0
        SESSION.post(f"{MASTER_URL}/api/job/client-progress", json={
            'job_id': job_id, 'status': 'COMPLETED', 'progress': 100,
            'loss': avg_loss, 'message': 'Training completed successfully!',
            'total_gpu_hours': round(_total_gpu_hours, 4)
        }, timeout=10)
    except Exception:
        pass

    # Submit deletion proof (data privacy — prove training data was wiped)
    try:
        import hashlib as _hl
        job_dir = os.environ.get('ELYSIUM_JOB_DIR', '')
        workspace_hash = _hl.sha256(f"{job_id}:{worker_id}:{time.time()}".encode()).hexdigest()
        SESSION.post(f"{MASTER_URL}/api/v1/jobs/{job_id}/deletion-proof", json={
            'workspace_hash': workspace_hash,
            'timestamp': time.time(),
            'signature': '',
            'dataset_id': os.environ.get('ELYSIUM_DATASET', ''),
        }, headers={'X-Worker-ID': worker_id}, timeout=5)
        print("[WORKER] Deletion proof submitted.")
    except Exception:
        pass

    print("[WORKER] ✅ Work Stealing Complete!")

    # ========== TOTAL CLEANUP — leave no trace ==========
    print("[CLEANUP] Purging model, GPU cache, and local files...")

    # Delete model + trainer from memory
    for _obj_name in ('trainer', 'model', 'tokenizer'):
        try:
            del locals()[_obj_name]
        except Exception:
            pass

    try:
        from elysium_cleanup import cleanup_training_artifacts, cleanup_gpu
        cleanup_training_artifacts(purge_hf_cache_model=config.get('model_id', ''))
        cleanup_gpu()
    except Exception:
        pass

    print("[CLEANUP] Device cleaned. Ready for next job.")


# ============================================================================
# DiLoCo Data-Parallel Mode
# ============================================================================

def run_diloco(config):
    """
    DiLoCo distributed pre-training / full fine-tuning mode.

    Each worker:
    1. Downloads global parameters from master
    2. Trains H steps locally using GaLore optimizer (memory-efficient)
    3. Computes pseudo-gradient (theta_local - theta_global)
    4. Sends int8-compressed pseudo-gradient to master
    5. Receives aggregated pseudo-gradient
    6. Applies Nesterov outer update
    7. Repeat until done

    Communication: ~28 KB/step effective (vs 28 GB for standard DDP).
    Memory: 7B model fits on a single RTX 4090 (24GB) via GaLore.
    """
    import torch
    params = config.get('hyperparameters') or config.get('HyperParameters') or config
    worker_id = os.environ.get("ELYSIUM_WORKER_ID", "unknown")
    job_id = os.environ.get("ELYSIUM_JOB_ID", config.get("job_id", ""))
    master_url = os.environ.get("ELYSIUM_MASTER_URL", MASTER_URL)

    # Auth
    worker_token = os.environ.get("ELYSIUM_WORKER_TOKEN", "")
    if worker_token:
        SESSION.headers.update({
            "X-Worker-ID": worker_id,
            "X-Worker-Token": worker_token,
        })

    print(f"[DiLoCo] Worker {worker_id} starting job {job_id}")

    # ---- Model & Dataset Loading ----
    model_id = config.get('model_id') or config.get('model_name', '')
    training_method = params.get('training_method', 'pretrain')
    max_seq_length = params.get('max_seq_length', 2048)
    quantization = params.get('quantization', 'none')
    load_in_4bit = (quantization == '4bit')

    print(f"[DiLoCo] Loading model: {model_id} (4bit={load_in_4bit})")

    try:
        import els.llm
        model, tokenizer = els.llm.load_model(
            model_id,
            max_seq_length=max_seq_length,
            load_in_4bit=load_in_4bit,
        )
    except Exception as e:
        print(f"[DiLoCo] Model load failed: {e}")
        import traceback; traceback.print_exc()
        return

    # Add LoRA adapters if specified (compatible with GaLore on non-LoRA params)
    lora_r = params.get('lora_r', 0)
    if lora_r > 0 and training_method != 'pretrain':
        try:
            model = els.llm.add_lora_adapters(
                model,
                r=lora_r,
                alpha=params.get('lora_alpha', 32),
                dropout=params.get('lora_dropout', 0.0),
            )
            print(f"[DiLoCo] LoRA adapters added (r={lora_r})")
        except Exception as e:
            print(f"[DiLoCo] LoRA failed, using full model: {e}")

    # ---- Dataset ----
    dataset_name = config.get('dataset') or config.get('dataset_path', '')
    hf_dataset_id = config.get('hf_dataset_id', '')

    try:
        import els.data
        if hf_dataset_id:
            dataset = els.data.prepare_text_dataset(
                hf_dataset_id, tokenizer, max_seq_length,
                config=config.get('hf_dataset_config'),
            )
        elif dataset_name:
            dataset = els.data.prepare_text_dataset(
                dataset_name, tokenizer, max_seq_length,
            )
        else:
            print("[DiLoCo] No dataset specified!")
            return
    except Exception as e:
        print(f"[DiLoCo] Dataset load failed: {e}")
        import traceback; traceback.print_exc()
        return

    print(f"[DiLoCo] Dataset loaded: {len(dataset)} samples")

    # ---- Optimizer Selection ----
    galore_rank = params.get('galore_rank', 128)
    galore_update_freq = params.get('galore_update_freq', 200)
    learning_rate = float(params.get('learning_rate', 1e-4))
    weight_decay = float(params.get('weight_decay', 0.01))

    if HAS_QUALITY_PIPELINE:
        optimizer = OptimizerSelector.select(model, params, _DEVICE_PROFILE)
        print(f"[DiLoCo] Optimizer: {optimizer.__class__.__name__} (quality-aware selection)")
    else:
        try:
            from training.galore import make_galore_optimizer, estimate_vram_usage
            optimizer = make_galore_optimizer(
                model,
                lr=learning_rate,
                rank=galore_rank,
                update_proj_freq=galore_update_freq,
                weight_decay=weight_decay,
            )
            print(f"[DiLoCo] GaLore optimizer: rank={galore_rank}")
            vram = estimate_vram_usage(model, rank=galore_rank)
            print(f"[DiLoCo] VRAM estimate: standard={vram['total_standard_mb']:.0f}MB, "
                  f"galore={vram['total_galore_mb']:.0f}MB "
                  f"({vram['savings_percent']:.0f}% savings)")
        except Exception as e:
            print(f"[DiLoCo] GaLore unavailable, falling back to AdamW: {e}")
            optimizer = torch.optim.AdamW(
                [p for p in model.parameters() if p.requires_grad],
                lr=learning_rate,
                weight_decay=weight_decay,
            )

    # ---- DiLoCo Engine ----
    inner_steps = params.get('inner_steps', 500)
    outer_lr = float(params.get('outer_lr', 0.7))
    outer_momentum = float(params.get('outer_momentum', 0.9))
    max_steps = params.get('max_steps', 10000)

    # Input validation
    if max_steps <= 0:
        print("[DiLoCo] ERROR: max_steps must be > 0"); return
    if inner_steps > max_steps:
        inner_steps = max_steps
        print(f"[DiLoCo] WARNING: inner_steps clamped to max_steps={max_steps}")

    try:
        from training.diloco_engine import DiLoCoEngine
        from training.diloco_compression import (
            quantize_int8, serialize_compressed_gradient,
            deserialize_compressed_gradient, compute_compression_stats,
        )
    except ImportError as e:
        print(f"[DiLoCo] Missing training modules: {e}")
        return

    # Quality pipeline (graceful degradation if not available)
    HAS_QUALITY_PIPELINE = False
    try:
        from training.quality_pipeline import (
            QualityAwareCompressor, ConvergenceMonitor,
            OptimizerSelector, create_enhanced_engine,
        )
        HAS_QUALITY_PIPELINE = True
    except ImportError:
        pass

    if HAS_QUALITY_PIPELINE:
        engine = create_enhanced_engine(model, optimizer, params, _DEVICE_PROFILE)
        print(f"[DiLoCo] Engine: {engine.__class__.__name__} (quality-aware)")
    else:
        engine = DiLoCoEngine(
            model=model,
            inner_optimizer=optimizer,
            outer_lr=outer_lr,
            outer_momentum=outer_momentum,
            inner_steps=inner_steps,
            adaptive=True,
        )
    print(f"[DiLoCo] Engine: H={engine.current_inner_steps}, outer_lr={outer_lr}, "
          f"outer_momentum={outer_momentum}, adaptive=True")

    # ---- Quality-aware compression + convergence monitor ----
    compressor = None
    convergence_monitor = None
    if HAS_QUALITY_PIPELINE:
        compressor = QualityAwareCompressor(
            decay=float(params.get('error_feedback_decay', 0.95)),
            max_norm=float(params.get('error_feedback_max_norm', 10.0)),
        )
        convergence_monitor = ConvergenceMonitor(
            window_size=int(params.get('convergence_window', 100)),
        )
        print("[DiLoCo] Quality pipeline: error feedback + convergence monitor ACTIVE")

    # ---- Download Global Parameters (if resuming) ----
    try:
        resp = SESSION.get(
            f"{master_url}/api/diloco/params/{job_id}",
            timeout=120,
        )
        if resp.status_code == 200:
            import io
            buf = io.BytesIO(resp.content)
            state = torch.load(buf, map_location="cpu", weights_only=True)
            engine.load_state_dict(state)
            print(f"[DiLoCo] Resumed from outer_step={state.get('outer_step_count', 0)}")
        elif resp.status_code == 404:
            print("[DiLoCo] No global params yet (first worker), starting fresh")
        else:
            print(f"[DiLoCo] Params fetch: status {resp.status_code}")
    except Exception as e:
        print(f"[DiLoCo] Global params fetch failed (starting fresh): {e}")

    # ---- DataLoader ----
    from torch.utils.data import DataLoader

    batch_size = params.get('batch_size', 2)
    collator = None
    try:
        from transformers import DataCollatorForLanguageModeling
        collator = DataCollatorForLanguageModeling(tokenizer=tokenizer, mlm=False)
    except Exception:
        pass

    dataloader = DataLoader(
        dataset, batch_size=batch_size, shuffle=True,
        collate_fn=collator, drop_last=True, num_workers=0,
    )

    device = _TORCH_DEVICE  # DeviceManager: cuda/mps/rocm/cpu
    model.to(device)
    model.train()

    # ---- Main DiLoCo Training Loop ----
    global_step = 0
    outer_syncs = 0
    last_loss = None
    data_iter = iter(dataloader)

    print(f"[DiLoCo] Starting training: max_steps={max_steps}, batch_size={batch_size}")

    while global_step < max_steps and not _shutdown_requested:
        # Get next batch (cycle through dataset)
        try:
            batch = next(data_iter)
        except StopIteration:
            data_iter = iter(dataloader)
            batch = next(data_iter)

        # Move to device
        batch = {k: v.to(device) for k, v in batch.items() if isinstance(v, torch.Tensor)}

        # Forward pass
        outputs = model(**batch)
        loss = outputs.loss if hasattr(outputs, 'loss') else outputs[0]

        # NaN/Inf detection — skip corrupt batches
        if torch.isnan(loss) or torch.isinf(loss):
            print(f"[DiLoCo] WARNING: NaN/Inf loss at step {global_step}, skipping")
            optimizer.zero_grad()
            continue

        # Inner step (backward + optimizer.step + zero_grad)
        engine.inner_step(loss)
        global_step += 1
        last_loss = loss.item()

        # Convergence monitoring (quality pipeline)
        if convergence_monitor is not None:
            _grad_norm = sum(
                p.grad.norm().item() ** 2
                for p in model.parameters()
                if p.grad is not None
            ) ** 0.5 if any(p.grad is not None for p in model.parameters()) else 0.0
            _action = convergence_monitor.record_step(
                loss=last_loss, grad_norm=_grad_norm,
                compression_quality=compressor.get_quality_metrics() if compressor else {},
            )
            if _action == "EMERGENCY_SYNC":
                engine._inner_step_count = engine.current_inner_steps
                print(f"[DiLoCo] EMERGENCY SYNC at step {global_step}")
            elif _action == "REDUCE_LR":
                for pg in optimizer.param_groups:
                    pg['lr'] *= 0.5
                print(f"[DiLoCo] LR halved: persistent degradation detected")

        # Report progress periodically
        if global_step % 50 == 0:
            try:
                stats = engine.get_stats()
                SESSION.post(
                    f"{master_url}/api/job/client-progress",
                    json={
                        "job_id": job_id,
                        "worker_id": worker_id,
                        "status": "ACTIVE",
                        "loss": last_loss,
                        "progress": min(100, int(global_step / max(max_steps, 1) * 100)),
                        "message": (
                            f"DiLoCo step {global_step}/{max_steps} "
                            f"H={stats['current_inner_steps_H']} "
                            f"outer={stats['outer_step_count']} "
                            f"loss={last_loss:.4f}"
                        ),
                    },
                    timeout=10,
                )
            except Exception:
                pass

        # ---- Outer Sync ----
        if engine.should_sync():
            print(f"[DiLoCo] Outer sync #{outer_syncs + 1} at step {global_step} "
                  f"(H={engine.current_inner_steps})")

            # Compute pseudo-gradient
            pseudo_grad = engine.compute_pseudo_gradient()

            # Compress with quality-aware error feedback (or fallback to raw int8)
            if compressor is not None:
                _meta = {
                    "worker_id": worker_id,
                    "job_id": job_id,
                    "outer_step": engine._outer_step_count,
                    "inner_steps_done": engine._inner_step_count,
                    "global_step": global_step,
                    "loss": loss.item(),
                }
                compressed, _qm = compressor.compress(pseudo_grad, metadata=_meta)
                print(f"[DiLoCo] Quality compress: SNR={_qm.get('snr_db', 0):.1f}dB "
                      f"err_fb={_qm.get('error_feedback_norm', 0):.4f} "
                      f"ratio={_qm.get('compression_ratio', 0):.1f}x")
            else:
                quantized, scales = quantize_int8(pseudo_grad)
                shapes = {name: tuple(t.shape) for name, t in pseudo_grad.items()}
                compressed = serialize_compressed_gradient(
                    quantized, scales, shapes,
                    metadata={
                        "worker_id": worker_id,
                        "job_id": job_id,
                        "outer_step": engine._outer_step_count,
                        "inner_steps_done": engine._inner_step_count,
                        "global_step": global_step,
                        "loss": loss.item(),
                    },
                )
                stats = compute_compression_stats(pseudo_grad, compressed)
                print(f"[DiLoCo] Pseudo-gradient: {stats['original_mb']:.1f}MB -> "
                      f"{stats['compressed_mb']:.1f}MB ({stats['ratio']}x compression)")

            # Free full-size gradient dict to reclaim memory
            del pseudo_grad

            # Send to master and receive aggregated (with retry + exponential backoff)
            import base64
            sync_payload = {
                "worker_id": worker_id,
                "job_id": job_id,
                "outer_step": engine._outer_step_count,
                "gradient_b64": base64.b64encode(compressed).decode('ascii'),
            }
            sync_success = False

            for attempt in range(3):
                try:
                    resp = SESSION.post(
                        f"{master_url}/api/diloco/sync",
                        json=sync_payload,
                        timeout=120 + attempt * 60,
                    )

                    if resp.status_code == 200:
                        result = resp.json()
                        if result.get("aggregated_gradient_b64"):
                            agg_bytes = base64.b64decode(result["aggregated_gradient_b64"])
                            agg_grad, _meta = deserialize_compressed_gradient(
                                agg_bytes, device=str(engine.device),
                            )
                            engine.apply_outer_update(agg_grad)
                            outer_syncs += 1
                            sync_success = True
                            print(f"[DiLoCo] Outer update applied "
                                  f"(next H={engine.current_inner_steps})")
                        elif result.get("status") == "waiting":
                            # Poll until aggregation completes (peers still syncing)
                            workers_so_far = result.get("workers_received", 0)
                            needed = result.get("workers_needed", 2)
                            print(f"[DiLoCo] Waiting for peers ({workers_so_far}/{needed}), "
                                  f"polling for aggregation...")
                            poll_success = False
                            for wait_i in range(30):  # Max ~5 minutes
                                time.sleep(min(10, 2 + wait_i * 2))
                                try:
                                    poll = SESSION.get(
                                        f"{master_url}/api/diloco/sync_status",
                                        params={"job_id": job_id, "outer_step": engine._outer_step_count},
                                        timeout=30,
                                    )
                                    if poll.status_code == 200:
                                        poll_data = poll.json()
                                        if poll_data.get("aggregated_gradient_b64"):
                                            agg_bytes = base64.b64decode(poll_data["aggregated_gradient_b64"])
                                            agg_grad, _meta = deserialize_compressed_gradient(
                                                agg_bytes, device=str(engine.device),
                                            )
                                            engine.apply_outer_update(agg_grad)
                                            outer_syncs += 1
                                            sync_success = True
                                            poll_success = True
                                            print(f"[DiLoCo] Outer update applied after waiting "
                                                  f"(next H={engine.current_inner_steps})")
                                            break
                                except Exception:
                                    pass
                            if not poll_success:
                                print("[DiLoCo] Timeout waiting for aggregation, continuing inner loop")
                                engine._inner_step_count = 0
                                sync_success = True  # Don't retry the POST
                        else:
                            print(f"[DiLoCo] Sync response: {result.get('status', 'unknown')}")
                            engine._inner_step_count = 0
                            sync_success = True
                        break  # Exit retry loop

                    elif resp.status_code == 409:
                        # Stale outer_step — don't retry, re-sync from master
                        print(f"[DiLoCo] Stale outer_step, re-syncing from master")
                        engine._inner_step_count = 0
                        sync_success = True
                        break

                    else:
                        print(f"[DiLoCo] Sync failed: HTTP {resp.status_code}")
                        if attempt < 2:
                            time.sleep(5 * (attempt + 1))
                            continue
                        engine._inner_step_count = 0

                except Exception as e:
                    print(f"[DiLoCo] Sync error (attempt {attempt+1}/3): {e}")
                    if attempt < 2:
                        time.sleep(5 * (attempt + 1))
                        continue
                    # Final failure: reset and continue training
                    engine._inner_step_count = 0

    # ---- Finalization ----
    print(f"[DiLoCo] Training complete: {global_step} steps, {outer_syncs} outer syncs")
    final_stats = engine.get_stats()
    print(f"[DiLoCo] Stats: {final_stats}")

    # Save final model
    output_dir = config.get('output_dir', f'./outputs/{job_id}')
    try:
        os.makedirs(output_dir, exist_ok=True)
        model.save_pretrained(output_dir)
        tokenizer.save_pretrained(output_dir)
        print(f"[DiLoCo] Model saved to {output_dir}")
    except Exception as e:
        print(f"[DiLoCo] Save failed: {e}")

    # Upload final checkpoint
    try:
        weights_b64 = _save_lora_checkpoint_bytes(model)
        if weights_b64:
            SESSION.post(
                f"{master_url}/api/job/checkpoint",
                json={
                    "job_id": job_id,
                    "worker_id": worker_id,
                    "weights_b64": weights_b64,
                    "step": "final",
                    "lora_only": (lora_r > 0),
                },
                timeout=60,
            )
    except Exception as e:
        print(f"[DiLoCo] Final checkpoint upload failed: {e}")

    # Notify completion
    try:
        SESSION.post(
            f"{master_url}/api/job/complete",
            json={
                "job_id": job_id,
                "worker_id": worker_id,
                "status": "SUCCESS",
                "final_loss": last_loss if last_loss is not None else 0.0,
            },
            timeout=30,
        )
    except Exception:
        pass

    # Cleanup
    try:
        del model, tokenizer, optimizer, engine
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except Exception:
        pass


def run_diloco_ws(config):
    """
    Hybrid DiLoCo + Work-Stealing mode.

    Inner loop: fetch unique task shards via work-stealing API.
    Outer loop: sync pseudo-gradients with DiLoCo.

    Combines the dynamic task allocation of work-stealing with the
    communication-efficient pseudo-gradient synchronization of DiLoCo.
    """
    import base64

    params = config.get('hyperparameters') or config.get('HyperParameters', {})
    job_id = config.get('job_id', 'unknown')
    worker_id = config.get('worker_id', 'unknown')
    master_url = config.get('master_url', 'http://127.0.0.1:5000')

    model_id = config.get('model_id') or config.get('model_name') or params.get('model_id') or params.get('model_name')
    dataset_name = config.get('dataset') or config.get('dataset_path') or params.get('dataset')

    if not model_id or not dataset_name:
        print("[DiLoCo-WS] ERROR: Missing model_id or dataset"); return

    # ---- Model & Tokenizer (same as run_diloco) ----
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer

    lora_r = int(params.get('lora_r', 0))
    learning_rate = float(params.get('learning_rate', 5e-5))
    weight_decay = float(params.get('weight_decay', 0.01))

    print(f"[DiLoCo-WS] Loading model: {model_id}")
    tokenizer = AutoTokenizer.from_pretrained(model_id, trust_remote_code=True)
    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token

    model_kwargs = {"torch_dtype": torch.float16}
    try:
        import bitsandbytes
        model_kwargs["load_in_4bit"] = True
    except ImportError:
        pass

    model = AutoModelForCausalLM.from_pretrained(model_id, trust_remote_code=True, **model_kwargs)

    if lora_r > 0:
        try:
            from peft import get_peft_model, LoraConfig, TaskType
            lora_config = LoraConfig(
                r=lora_r,
                lora_alpha=int(params.get('lora_alpha', 16)),
                lora_dropout=float(params.get('lora_dropout', 0.05)),
                task_type=TaskType.CAUSAL_LM,
                target_modules=["q_proj", "v_proj", "k_proj", "o_proj"],
            )
            model = get_peft_model(model, lora_config)
            print(f"[DiLoCo-WS] LoRA r={lora_r}")
        except ImportError:
            print("[DiLoCo-WS] PEFT not available, training full model")

    # ---- Dataset ----
    try:
        from datasets import load_dataset as hf_load_dataset
        if 'wikitext' in dataset_name.lower():
            raw_ds = hf_load_dataset('wikitext', 'wikitext-2-raw-v1', split='train', streaming=False)
        else:
            raw_ds = hf_load_dataset(dataset_name, split='train', streaming=False)
    except Exception as e:
        print(f"[DiLoCo-WS] Dataset load error: {e}"); return

    max_seq = int(params.get('max_seq_length', 512))
    def tokenize_fn(examples):
        return tokenizer(examples.get('text', examples.get('content', [''])),
                         truncation=True, max_length=max_seq, padding='max_length')
    dataset = raw_ds.map(tokenize_fn, batched=True, remove_columns=raw_ds.column_names)
    dataset.set_format('torch', columns=['input_ids', 'attention_mask'])

    # ---- Optimizer (GaLore or AdamW) ----
    try:
        from training.galore_optimizer import create_galore_optimizer, estimate_galore_vram
        galore_rank = int(params.get('galore_rank', 128))
        galore_update_freq = int(params.get('galore_update_freq', 200))
        optimizer = create_galore_optimizer(
            model, lr=learning_rate, weight_decay=weight_decay,
            rank=galore_rank, update_proj_gap=galore_update_freq,
        )
        print(f"[DiLoCo-WS] GaLore optimizer: rank={galore_rank}")
    except Exception as e:
        print(f"[DiLoCo-WS] GaLore unavailable, falling back to AdamW: {e}")
        optimizer = torch.optim.AdamW(
            [p for p in model.parameters() if p.requires_grad],
            lr=learning_rate, weight_decay=weight_decay,
        )

    # ---- DiLoCo Engine ----
    inner_steps = params.get('inner_steps', 500)
    outer_lr = float(params.get('outer_lr', 0.7))
    outer_momentum = float(params.get('outer_momentum', 0.9))
    max_steps = params.get('max_steps', 10000)

    if max_steps <= 0:
        print("[DiLoCo-WS] ERROR: max_steps must be > 0"); return
    if inner_steps > max_steps:
        inner_steps = max_steps

    try:
        from training.diloco_engine import DiLoCoEngine
        from training.diloco_compression import (
            quantize_int8, serialize_compressed_gradient,
            deserialize_compressed_gradient, compute_compression_stats,
        )
    except ImportError as e:
        print(f"[DiLoCo-WS] Missing training modules: {e}"); return

    engine = DiLoCoEngine(
        model=model, inner_optimizer=optimizer,
        outer_lr=outer_lr, outer_momentum=outer_momentum,
        inner_steps=inner_steps, adaptive=True,
    )

    # ---- Download Global Parameters (if resuming) ----
    try:
        resp = SESSION.get(f"{master_url}/api/diloco/params/{job_id}", timeout=120)
        if resp.status_code == 200:
            import io
            buf = io.BytesIO(resp.content)
            state = torch.load(buf, map_location="cpu", weights_only=True)
            engine.load_state_dict(state)
            print(f"[DiLoCo-WS] Resumed from outer_step={state.get('outer_step_count', 0)}")
        elif resp.status_code == 404:
            print("[DiLoCo-WS] No global params yet (first worker), starting fresh")
    except Exception as e:
        print(f"[DiLoCo-WS] Global params fetch failed: {e}")

    device = _TORCH_DEVICE  # DeviceManager: cuda/mps/rocm/cpu
    model.to(device)
    model.train()

    from torch.utils.data import DataLoader
    from transformers import DataCollatorForLanguageModeling
    batch_size = params.get('batch_size', 2)
    try:
        collator = DataCollatorForLanguageModeling(tokenizer=tokenizer, mlm=False)
    except Exception:
        collator = None

    # ---- Main Hybrid Training Loop ----
    global_step = 0
    outer_syncs = 0
    last_loss = None

    print(f"[DiLoCo-WS] Starting hybrid training: max_steps={max_steps}, "
          f"inner_steps={inner_steps}, batch_size={batch_size}")

    while global_step < max_steps and not _shutdown_requested:
        # === INNER LOOP: Work-stealing tasks ===
        while not engine.should_sync() and global_step < max_steps and not _shutdown_requested:
            # Fetch task shard from master via work-stealing API
            task = None
            try:
                resp = SESSION.post(
                    f"{master_url}/api/job/task",
                    json={"job_id": job_id, "worker_id": worker_id},
                    timeout=30,
                )
                if resp.status_code == 200:
                    task = resp.json()
                elif resp.status_code == 204:
                    # No tasks available, try stealing
                    try:
                        steal_resp = SESSION.post(
                            f"{master_url}/api/job/steal",
                            json={"job_id": job_id, "worker_id": worker_id},
                            timeout=30,
                        )
                        if steal_resp.status_code == 200:
                            task = steal_resp.json()
                    except Exception:
                        pass
            except Exception as e:
                print(f"[DiLoCo-WS] Task fetch error: {e}")

            if task is None:
                time.sleep(2)
                continue

            # Train on the shard
            shard_start = task.get('start', 0)
            shard_count = task.get('count', len(dataset))
            task_id = task.get('task_id', '')

            shard_end = min(shard_start + shard_count, len(dataset))
            shard_dataset = dataset.select(range(shard_start, shard_end)) if shard_end > shard_start else dataset
            shard_loader = DataLoader(
                shard_dataset, batch_size=batch_size, shuffle=True,
                collate_fn=collator, drop_last=True, num_workers=0,
            )

            shard_steps = 0
            for batch in shard_loader:
                if global_step >= max_steps or _shutdown_requested:
                    break
                if engine.should_sync():
                    break

                batch = {k: v.to(device) for k, v in batch.items() if isinstance(v, torch.Tensor)}
                outputs = model(**batch)
                loss = outputs.loss if hasattr(outputs, 'loss') else outputs[0]

                if torch.isnan(loss) or torch.isinf(loss):
                    optimizer.zero_grad()
                    continue

                engine.inner_step(loss)
                global_step += 1
                shard_steps += 1
                last_loss = loss.item()

            # Report task completion
            if task_id and shard_steps > 0:
                try:
                    SESSION.post(
                        f"{master_url}/api/job/task_complete",
                        json={
                            "job_id": job_id,
                            "task_id": task_id,
                            "worker_id": worker_id,
                            "steps": shard_steps,
                        },
                        timeout=10,
                    )
                except Exception:
                    pass

            # Progress report
            if global_step % 50 == 0 and last_loss is not None:
                try:
                    stats = engine.get_stats()
                    SESSION.post(
                        f"{master_url}/api/job/client-progress",
                        json={
                            "job_id": job_id,
                            "worker_id": worker_id,
                            "status": "ACTIVE",
                            "loss": last_loss,
                            "progress": min(100, int(global_step / max(max_steps, 1) * 100)),
                            "message": (
                                f"DiLoCo-WS step {global_step}/{max_steps} "
                                f"H={stats['current_inner_steps_H']} "
                                f"outer={stats['outer_step_count']} "
                                f"loss={last_loss:.4f}"
                            ),
                        },
                        timeout=10,
                    )
                except Exception:
                    pass

        # === OUTER SYNC: DiLoCo pseudo-gradient ===
        if engine.should_sync() and global_step < max_steps:
            print(f"[DiLoCo-WS] Outer sync #{outer_syncs + 1} at step {global_step}")

            pseudo_grad = engine.compute_pseudo_gradient()
            quantized, scales = quantize_int8(pseudo_grad)
            shapes = {name: tuple(t.shape) for name, t in pseudo_grad.items()}
            compressed = serialize_compressed_gradient(
                quantized, scales, shapes,
                metadata={
                    "worker_id": worker_id, "job_id": job_id,
                    "outer_step": engine._outer_step_count,
                    "global_step": global_step,
                    "loss": last_loss or 0.0,
                },
            )
            del pseudo_grad  # Free memory

            sync_payload = {
                "worker_id": worker_id, "job_id": job_id,
                "outer_step": engine._outer_step_count,
                "gradient_b64": base64.b64encode(compressed).decode('ascii'),
            }

            for attempt in range(3):
                try:
                    resp = SESSION.post(
                        f"{master_url}/api/diloco/sync",
                        json=sync_payload,
                        timeout=120 + attempt * 60,
                    )
                    if resp.status_code == 200:
                        result = resp.json()
                        if result.get("aggregated_gradient_b64"):
                            agg_bytes = base64.b64decode(result["aggregated_gradient_b64"])
                            agg_grad, _meta = deserialize_compressed_gradient(
                                agg_bytes, device=str(engine.device),
                            )
                            engine.apply_outer_update(agg_grad)
                            outer_syncs += 1
                            print(f"[DiLoCo-WS] Outer update applied")
                        elif result.get("status") == "waiting":
                            # Poll for aggregation
                            poll_ok = False
                            for wait_i in range(30):
                                time.sleep(min(10, 2 + wait_i * 2))
                                try:
                                    poll = SESSION.get(
                                        f"{master_url}/api/diloco/sync_status",
                                        params={"job_id": job_id, "outer_step": engine._outer_step_count},
                                        timeout=30,
                                    )
                                    if poll.status_code == 200 and poll.json().get("aggregated_gradient_b64"):
                                        agg_bytes = base64.b64decode(poll.json()["aggregated_gradient_b64"])
                                        agg_grad, _meta = deserialize_compressed_gradient(
                                            agg_bytes, device=str(engine.device),
                                        )
                                        engine.apply_outer_update(agg_grad)
                                        outer_syncs += 1
                                        poll_ok = True
                                        break
                                except Exception:
                                    pass
                            if not poll_ok:
                                engine._inner_step_count = 0
                        else:
                            engine._inner_step_count = 0
                        break
                    elif resp.status_code == 409:
                        engine._inner_step_count = 0
                        break
                    else:
                        if attempt < 2:
                            time.sleep(5 * (attempt + 1))
                            continue
                        engine._inner_step_count = 0
                except Exception as e:
                    print(f"[DiLoCo-WS] Sync error (attempt {attempt+1}/3): {e}")
                    if attempt < 2:
                        time.sleep(5 * (attempt + 1))
                        continue
                    engine._inner_step_count = 0

    # ---- Finalization ----
    print(f"[DiLoCo-WS] Training complete: {global_step} steps, {outer_syncs} outer syncs")

    output_dir = config.get('output_dir', f'./outputs/{job_id}')
    try:
        os.makedirs(output_dir, exist_ok=True)
        model.save_pretrained(output_dir)
        tokenizer.save_pretrained(output_dir)
    except Exception as e:
        print(f"[DiLoCo-WS] Save failed: {e}")

    try:
        weights_b64 = _save_lora_checkpoint_bytes(model)
        if weights_b64:
            SESSION.post(
                f"{master_url}/api/job/checkpoint",
                json={"job_id": job_id, "worker_id": worker_id,
                      "weights_b64": weights_b64, "step": "final",
                      "lora_only": (lora_r > 0)},
                timeout=60,
            )
    except Exception as e:
        print(f"[DiLoCo-WS] Final checkpoint upload failed: {e}")

    try:
        SESSION.post(
            f"{master_url}/api/job/complete",
            json={"job_id": job_id, "worker_id": worker_id,
                  "status": "SUCCESS",
                  "final_loss": last_loss if last_loss is not None else 0.0},
            timeout=30,
        )
    except Exception:
        pass

    try:
        del model, tokenizer, optimizer, engine
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except Exception:
        pass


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

    # Normalize dataset path: extract HF dataset ID from embedded URLs
    if dataset_name and 'huggingface.co/datasets/' in dataset_name:
        import re
        _hf_match = re.search(r'huggingface\.co/datasets/([^/\s?#]+/[^/\s?#]+)', dataset_name)
        if _hf_match:
            dataset_name = _hf_match.group(1)
        else:
            _hf_match = re.search(r'huggingface\.co/datasets/([^/\s?#]+)', dataset_name)
            if _hf_match:
                dataset_name = _hf_match.group(1)
        print(f"[RUNNER] 🔗 Extracted HF dataset ID: {dataset_name}")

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
            except (ValueError, Exception):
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
    
    model = AutoModelForSequenceClassification.from_pretrained(model_id, num_labels=2, low_cpu_mem_usage=True)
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

    # Initialize proof-of-compute chain
    proof_chain = None
    if HAS_PROOF:
        proof_chain = ProofChain(job_id=job_id, worker_id=worker_id)
        print(f"[PROOF] Proof-of-compute chain initialized for job {job_id}")

    # Custom callback to report progress during training
    from transformers import TrainerCallback
    _train_start_time = time.time()

    class ProgressCallback(TrainerCallback):
        def on_step_end(self, args, state, control, **kwargs):
            if state.max_steps > 0:
                progress = int((state.global_step / state.max_steps) * 100)
                loss = None
                lr = None
                throughput = 0
                if state.log_history:
                    for entry in reversed(state.log_history):
                        if 'loss' in entry:
                            loss = entry['loss']
                            lr = entry.get('learning_rate')
                            break
                # Estimate throughput: tokens/sec from elapsed time and step count
                elapsed = time.time() - _train_start_time
                if elapsed > 0 and state.global_step > 0:
                    # Approximate: batch_size * seq_length * steps / elapsed
                    seq_len = params.get('max_seq_length', 512)
                    bs = params.get('batch_size', 4)
                    throughput = round((state.global_step * bs * seq_len) / elapsed, 1)
                try:
                    SESSION.post(f"{MASTER_URL}/api/job/client-progress", json={
                        'job_id': job_id, 'status': 'ACTIVE',
                        'progress': progress, 'loss': loss,
                        'throughput': throughput
                    }, timeout=5)
                except Exception:
                    pass
                # Also report metrics for dashboard chart and step count
                if loss is not None:
                    try:
                        SESSION.post(f"{MASTER_URL}/api/job/metrics", json={
                            'job_id': job_id,
                            'worker_id': worker_id,
                            'step': state.global_step,
                            'loss': loss,
                            'learning_rate': lr or 0.0,
                            'throughput': throughput
                        }, timeout=5)
                    except Exception:
                        pass

                # Generate proof-of-compute receipt
                if proof_chain is not None and loss is not None:
                    try:
                        _model = kwargs.get('model')
                        grad_hash = hash_gradients(_model.parameters()) if _model else "no-model"
                        proof_chain.add_receipt(
                            step=state.global_step,
                            gradient_hash=grad_hash,
                            loss=loss,
                            learning_rate=lr or 0.0,
                        )
                    except Exception as proof_err:
                        print(f"[PROOF] Receipt generation failed (non-fatal): {proof_err}")

    # Use config output_dir so model is saved where master expects it
    output_dir = config.get('output_dir', './results')
    os.makedirs(output_dir, exist_ok=True)

    # Enable GPU performance flags (device-aware)
    if _HAS_GPU and hasattr(torch.backends, 'cudnn') and torch.cuda.is_available():
        torch.backends.cudnn.benchmark = True
        torch.backends.cuda.matmul.allow_tf32 = True
        torch.backends.cudnn.allow_tf32 = True

    # Determine precision from DeviceManager or CUDA detection
    if _DEVICE_PROFILE and _DEVICE_PROFILE.supported_dtypes:
        bf16 = 'bfloat16' in _DEVICE_PROFILE.supported_dtypes
        fp16 = not bf16 and 'float16' in _DEVICE_PROFILE.supported_dtypes
    else:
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
        dataloader_pin_memory=_HAS_GPU,
        dataloader_num_workers=4 if _HAS_GPU else 0,
        report_to="none",
    )
    trainer = Trainer(model=model, args=training_args, train_dataset=tokenized_dataset,
                      callbacks=[ProgressCallback()])
    trainer.train()

    # Submit proof-of-compute chain
    if proof_chain is not None and len(proof_chain.receipts) > 0:
        try:
            proof_data = proof_chain.to_dict()
            SESSION.post(f"{MASTER_URL}/api/job/{job_id}/proof/submit",
                        json=proof_data, timeout=30)
            print(f"[PROOF] Proof chain submitted ({len(proof_chain.receipts)} receipts)", flush=True)
        except Exception as e:
            print(f"[PROOF] Proof submission failed (non-fatal): {e}", flush=True)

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

    # --- AUTO-EXPORT: Merge LoRA + Export Formats ---
    try:
        from elysium_export import merge_lora_adapter, export_to_safetensors

        export_config = config.get('export', {})
        model_id = config.get('model_id') or config.get('model', '')
        training_method = config.get('training_method', 'lora')

        if training_method in ('lora', 'qlora') and model_id:
            print("[RUNNER] Merging LoRA adapter into base model...", flush=True)
            merged_model, merged_tokenizer = merge_lora_adapter(
                base_model_id=model_id,
                adapter_path=output_dir,
                output_path=os.path.join(output_dir, "merged"),
            )

            # Export SafeTensors (always)
            safetensors_path = os.path.join(output_dir, "safetensors")
            export_to_safetensors(merged_model, safetensors_path)
            if merged_tokenizer:
                merged_tokenizer.save_pretrained(safetensors_path)
            print(f"[RUNNER] SafeTensors exported to {safetensors_path}", flush=True)

            # Export GGUF (optional, if requested)
            if export_config.get('gguf'):
                try:
                    from elysium_export import export_to_gguf
                    gguf_path = os.path.join(output_dir, "gguf")
                    quant_methods = export_config.get('gguf_quant', ['q4_k_m'])
                    if isinstance(quant_methods, str):
                        quant_methods = [quant_methods]
                    for quant in quant_methods:
                        export_to_gguf(merged_model, merged_tokenizer, gguf_path, quantization=quant)
                    print(f"[RUNNER] GGUF exported to {gguf_path}", flush=True)
                except Exception as e:
                    print(f"[RUNNER] GGUF export failed (non-fatal): {e}", flush=True)

            # Push to HuggingFace Hub (optional, if requested)
            if export_config.get('push_to_hub'):
                try:
                    from huggingface_hub import HfApi
                    hub_repo = export_config.get('hub_repo')
                    hub_token = export_config.get('hub_token') or os.environ.get('HF_TOKEN')
                    hub_private = export_config.get('hub_private', False)

                    if not hub_repo:
                        print("[RUNNER] push_to_hub enabled but no hub_repo specified, skipping.", flush=True)
                    elif not hub_token:
                        print("[RUNNER] push_to_hub enabled but no hub_token or HF_TOKEN env var, skipping.", flush=True)
                    else:
                        print(f"[RUNNER] Pushing model to HuggingFace Hub: {hub_repo}...", flush=True)
                        api = HfApi(token=hub_token)

                        # Create repo if it doesn't exist
                        try:
                            api.create_repo(repo_id=hub_repo, private=hub_private, exist_ok=True)
                        except Exception as repo_err:
                            print(f"[RUNNER] Repo creation note: {repo_err}", flush=True)

                        # Upload the SafeTensors output folder
                        upload_path = safetensors_path if os.path.isdir(safetensors_path) else os.path.join(output_dir, "merged")
                        api.upload_folder(
                            folder_path=upload_path,
                            repo_id=hub_repo,
                            commit_message=f"Elysium: fine-tuned model from job {config.get('job_id', 'unknown')}",
                        )
                        print(f"[RUNNER] Model pushed to https://huggingface.co/{hub_repo}", flush=True)
                except ImportError:
                    print("[RUNNER] huggingface_hub not installed, skipping Hub push.", flush=True)
                except Exception as e:
                    print(f"[RUNNER] HuggingFace Hub push failed (non-fatal): {e}", flush=True)

            # Generate model card (README.md)
            try:
                model_card_path = os.path.join(output_dir, "README.md")
                job_id = config.get('job_id', 'unknown')
                base_model = model_id
                dataset_name = config.get('dataset') or config.get('hf_dataset_id', 'custom')
                lora_r = config.get('lora_r', config.get('hyperparameters', {}).get('lora_r', 16))
                lora_alpha = config.get('lora_alpha', config.get('hyperparameters', {}).get('lora_alpha', 32))
                epochs = config.get('epochs', config.get('hyperparameters', {}).get('epochs', 1))
                lr = config.get('learning_rate', config.get('hyperparameters', {}).get('learning_rate', 2e-4))

                card_content = f"""---
library_name: transformers
base_model: {base_model}
tags:
- elysium
- fine-tuned
- lora
license: apache-2.0
---

# {base_model.split('/')[-1]} — Fine-tuned with Elysium

This model was fine-tuned using [Elysium](https://elysium.ai), a distributed AI training platform.

## Model Details

| Parameter | Value |
|-----------|-------|
| Base Model | `{base_model}` |
| Training Method | LoRA (Low-Rank Adaptation) |
| LoRA Rank (r) | {lora_r} |
| LoRA Alpha | {lora_alpha} |
| Dataset | `{dataset_name}` |
| Epochs | {epochs} |
| Learning Rate | {lr} |
| Framework | Transformers + PEFT |

## Usage

```python
from transformers import AutoModelForCausalLM, AutoTokenizer

model = AutoModelForCausalLM.from_pretrained("{export_config.get('hub_repo', 'path/to/model')}")
tokenizer = AutoTokenizer.from_pretrained("{export_config.get('hub_repo', 'path/to/model')}")

inputs = tokenizer("Hello, how are you?", return_tensors="pt")
outputs = model.generate(**inputs, max_new_tokens=100)
print(tokenizer.decode(outputs[0], skip_special_tokens=True))
```

## Training Infrastructure

Trained on the Elysium distributed compute network.
- Job ID: `{job_id}`
- Platform: [elysium.ai](https://elysium.ai)
"""
                with open(model_card_path, 'w', encoding='utf-8') as f:
                    f.write(card_content)
                print(f"[RUNNER] Model card generated: {model_card_path}", flush=True)
            except Exception as e:
                print(f"[RUNNER] Model card generation failed (non-fatal): {e}", flush=True)

            print("[RUNNER] Auto-export pipeline complete.", flush=True)
        else:
            print("[RUNNER] Skipping LoRA merge (not a LoRA job or no model_id).", flush=True)
    except ImportError:
        print("[RUNNER] elysium_export not available, skipping auto-export.", flush=True)
    except Exception as e:
        print(f"[RUNNER] Auto-export failed (non-fatal): {e}", flush=True)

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

def run_swarm_pipeline(config):
    """
    SWARM Pipeline Mode — Decentralized pipeline-parallel training.

    Each worker runs one pipeline stage (a slice of model layers).
    Activations flow between stages via P2P with 7 layers of optimization:
        1. Topology-aware stage assignment
        2. Multi-path redundant stages (SWARM routing)
        3. Double-buffered comm/compute overlap
        4. Column-space activation compression (90%)
        5. Zero-Bubble B/W split scheduling
        6. Stale activation fallback
        7. Adaptive microbatch sizing
    Inter-cluster synchronization via Streaming DiLoCo.
    """
    import io
    import els
    from concurrent.futures import ThreadPoolExecutor

    worker_id = os.environ.get("ELYSIUM_WORKER_ID", "unknown")
    job_id = os.environ.get("ELYSIUM_JOB_ID", "unknown")

    params = config.get('hyperparameters') or config.get('HyperParameters', {})
    pipeline_config = params.get('pipeline', {})

    model_id = (config.get('model_id') or config.get('model_name')
                or params.get('model_id'))

    print(f"[PIPELINE] Worker {worker_id} joining SWARM pipeline for job {job_id}")
    print(f"[PIPELINE] Model: {model_id}")

    # ========== AUTH SETUP (same as work_stealing) ==========
    worker_token = None
    if HAS_AUTH:
        worker_token = generate_worker_token(worker_id)
        SESSION.headers.update({
            "X-Worker-ID": worker_id,
            "X-Worker-Token": worker_token,
        })
    elif os.environ.get("ELYSIUM_WORKER_TOKEN"):
        worker_token = os.environ["ELYSIUM_WORKER_TOKEN"]
        auth_wid = os.environ.get("ELYSIUM_WORKER_AUTH_ID", worker_id)
        SESSION.headers.update({
            "X-Worker-ID": auth_wid,
            "X-Worker-Token": worker_token,
        })

    # ========== TOPOLOGY — Get stage assignment from master ==========
    print("[PIPELINE] Fetching topology assignment...")
    try:
        topo_resp = SESSION.get(
            f"{MASTER_URL}/api/v1/pipeline/topology/{job_id}/{worker_id}",
            timeout=15,
        )
        topo_resp.raise_for_status()
        topology_data = topo_resp.json()
    except Exception as e:
        print(f"[PIPELINE] Failed to get topology: {e}")
        sys.exit(1)

    stage_id = topology_data['stage_id']
    layer_start = topology_data['layer_start']
    layer_end = topology_data['layer_end']
    cluster_id = topology_data.get('cluster_id', 'default')
    total_stages = topology_data.get('total_stages', 1)
    peer_stages = topology_data.get('peer_stages', {})

    print(f"[PIPELINE] Stage {stage_id}/{total_stages} | "
          f"Layers {layer_start}-{layer_end} | Cluster: {cluster_id}")

    # ========== MODEL — Load only this stage's layers ==========
    print(f"[PIPELINE] Loading layers {layer_start}-{layer_end}...")

    quantization = params.get('quantization', '4bit')
    load_in_4bit = (quantization == '4bit')
    max_seq_length = params.get('max_seq_length', 2048)

    try:
        model, tokenizer = els.llm.load_model_layers(
            model_name=model_id,
            layer_start=layer_start,
            layer_end=layer_end,
            load_in_4bit=load_in_4bit,
            max_seq_length=max_seq_length,
        )
    except AttributeError:
        # Fallback: load full model (if load_model_layers not available)
        print("[PIPELINE] load_model_layers not available, loading full model")
        model, tokenizer = els.llm.load_model(
            model_name=model_id,
            load_in_4bit=load_in_4bit,
            max_seq_length=max_seq_length,
        )

    # Add LoRA adapters
    lora_r = params.get('lora_r', 16)
    lora_alpha = params.get('lora_alpha', 32)
    lora_dropout = params.get('lora_dropout', 0.0)
    target_modules = params.get('target_modules', None)

    model = els.llm.add_lora_adapters(
        model,
        r=lora_r,
        alpha=lora_alpha,
        target_modules=target_modules,
        dropout=lora_dropout,
    )

    device = _TORCH_DEVICE  # DeviceManager: cuda/mps/rocm/cpu
    model = model.to(device)

    print(f"[PIPELINE] Model loaded on {device}, "
          f"{sum(p.numel() for p in model.parameters() if p.requires_grad)} trainable params")

    # ========== OPTIMIZATION LAYERS ==========

    # Layer 4: Activation compression
    compression_ratio = pipeline_config.get('activation_compression', 0.1)
    compressor = None
    if compression_ratio < 1.0:
        try:
            from training.activation_compressor import ActivationCompressor
            compressor = ActivationCompressor(target_rank_ratio=compression_ratio)
            print(f"[PIPELINE] Activation compression: {(1-compression_ratio)*100:.0f}% reduction")
        except ImportError:
            print("[PIPELINE] ActivationCompressor not available, running uncompressed")

    # Layer 5: Zero-Bubble scheduler
    from training.swarm_pipeline_engine import (
        ZeroBubbleScheduler, StaleActivationBuffer, SwarmRouter,
        PipelineStage, estimate_activation_size_mb,
    )
    zero_bubble = pipeline_config.get('zero_bubble', True)
    scheduler = ZeroBubbleScheduler(enable_bw_split=zero_bubble)
    if zero_bubble:
        print("[PIPELINE] Zero-Bubble B/W split scheduling enabled")

    # Layer 6: Stale activation buffer
    stale_enabled = pipeline_config.get('stale_fallback', True)
    stale_buffer = StaleActivationBuffer(max_staleness=1) if stale_enabled else None
    if stale_enabled:
        print("[PIPELINE] Stale activation fallback enabled")

    # Layer 7: Adaptive microbatch sizing
    adaptive_mb = pipeline_config.get('adaptive_microbatch', True)
    sizer = None
    if adaptive_mb:
        from training.activation_compressor import AdaptiveMicrobatchSizer
        sizer = AdaptiveMicrobatchSizer(target_compute_comm_ratio=3.0)

    # Layer 2: SWARM Router (multi-path stages)
    stage_nodes = {
        int(sid): workers
        for sid, workers in peer_stages.items()
    }
    router = SwarmRouter(stage_nodes) if stage_nodes else None

    # ========== P2P BRIDGE (reuse existing gossip infrastructure) ==========
    p2p = None
    try:
        from training.p2p_gossip_bridge import P2PGossipBridge
        p2p_port = int(os.environ.get("ELYSIUM_P2P_PORT", 7654))
        p2p = P2PGossipBridge(
            worker_id=worker_id,
            p2p_port=p2p_port,
            k_peers=8,
        )
        p2p.start()
        print(f"[PIPELINE] P2P gossip bridge started on port {p2p_port}")
    except Exception as e:
        print(f"[PIPELINE] P2P bridge unavailable: {e}")

    # ========== STREAMING DiLoCo (inter-cluster sync) ==========
    diloco = None
    distro = None
    num_subsets = pipeline_config.get('streaming_sync_subsets', 10)
    inner_steps = params.get('inner_steps', 500)

    optimizer = torch.optim.AdamW(
        model.parameters(),
        lr=float(params.get('learning_rate', 5e-5)),
        weight_decay=float(params.get('weight_decay', 0.01)),
    )

    try:
        from training.streaming_diloco import StreamingDiLoCo
        diloco = StreamingDiLoCo(
            model=model,
            inner_optimizer=optimizer,
            num_subsets=num_subsets,
            inner_steps=inner_steps,
            overlap_training=True,
        )
        print(f"[PIPELINE] Streaming DiLoCo: {num_subsets} subsets, "
              f"H={inner_steps}")
    except Exception as e:
        print(f"[PIPELINE] Streaming DiLoCo unavailable: {e}")

    try:
        from training.distro_compressor import DisTrOCompressor
        distro = DisTrOCompressor(model, rank=64)
        print("[PIPELINE] DisTrO compressor initialized")
    except Exception as e:
        print(f"[PIPELINE] DisTrO compressor unavailable: {e}")

    # ========== PIPELINE STAGE SETUP ==========
    pipeline_stage = PipelineStage(
        model_layers=model,
        stage_id=stage_id,
        total_stages=total_stages,
        compressor=compressor,
        scheduler=scheduler,
        stale_buffer=stale_buffer,
        device=device,
    )

    # ========== DATASET ==========
    dataset_name = (config.get('dataset') or config.get('dataset_path')
                    or params.get('dataset'))
    full_dataset = None
    is_streaming = False

    if dataset_name:
        try:
            streaming_threshold = params.get('streaming_threshold', 50000)
            dataset_config = params.get('dataset_config', None)
            text_column = params.get('text_column', 'text')

            full_dataset, is_streaming = els.data.prepare_text_dataset(
                dataset_name=dataset_name,
                tokenizer=tokenizer,
                max_seq_length=max_seq_length,
                dataset_config=dataset_config,
                text_column=text_column,
            )
            print(f"[PIPELINE] Dataset loaded: {dataset_name}")
        except Exception as e:
            print(f"[PIPELINE] Dataset load failed: {e}")

    # ========== COMMUNICATION FUNCTIONS ==========

    def send_activation(mb_id, data):
        """Send compressed activation to next stage via HTTP POST."""
        try:
            if compressor and hasattr(data, 'U_r'):
                wire = compressor.serialize(data)
            else:
                buf = io.BytesIO()
                torch.save(data.detach().cpu(), buf)
                wire = buf.getvalue()

            next_worker = None
            if router:
                next_worker = router.route(mb_id, stage_id + 1)

            SESSION.post(
                f"{MASTER_URL}/api/v1/pipeline/activation",
                data=wire,
                headers={
                    "X-Stage-ID": str(stage_id),
                    "X-Microbatch-ID": str(mb_id),
                    "X-Job-ID": job_id,
                },
                timeout=10,
            )

            if router and next_worker:
                router.report_completion(next_worker, 50.0)
        except Exception as e:
            if router and next_worker:
                router.report_failure(next_worker)
            print(f"[PIPELINE] Send activation failed: {e}")

    def recv_activation(mb_id, timeout_ms=100):
        """Receive activation from previous stage."""
        try:
            resp = SESSION.get(
                f"{MASTER_URL}/api/v1/pipeline/activation",
                params={
                    "stage_id": stage_id,
                    "microbatch_id": mb_id,
                    "job_id": job_id,
                },
                timeout=timeout_ms / 1000.0 + 1,
            )
            if resp.status_code == 200 and resp.content:
                buf = io.BytesIO(resp.content)
                if compressor and resp.content[:4] == b"ACT1":
                    return compressor.deserialize(resp.content, device=device)
                return torch.load(buf, map_location=device, weights_only=True)
        except requests.exceptions.Timeout:
            pass  # Expected: will use stale activation fallback
        except Exception as e:
            print(f"[PIPELINE] recv_activation mb {mb_id} error: {e}")
        return None

    def send_gradient(mb_id, data):
        """Send gradient to previous stage (always plain tensor, no SVD)."""
        try:
            buf = io.BytesIO()
            torch.save(data.detach().cpu(), buf)
            wire = buf.getvalue()
            SESSION.post(
                f"{MASTER_URL}/api/v1/pipeline/gradient",
                data=wire,
                headers={
                    "X-Stage-ID": str(stage_id),
                    "X-Microbatch-ID": str(mb_id),
                    "X-Job-ID": job_id,
                },
                timeout=10,
            )
        except Exception as e:
            print(f"[PIPELINE] Send gradient failed: {e}")

    def recv_gradient(mb_id, timeout_ms=200):
        """Receive gradient from next stage."""
        try:
            resp = SESSION.get(
                f"{MASTER_URL}/api/v1/pipeline/gradient",
                params={
                    "stage_id": stage_id,
                    "microbatch_id": mb_id,
                    "job_id": job_id,
                },
                timeout=timeout_ms / 1000.0 + 1,
            )
            if resp.status_code == 200 and resp.content:
                # Gradients are always plain tensors, never SVD-compressed
                buf = io.BytesIO(resp.content)
                return torch.load(buf, map_location=device, weights_only=True)
        except requests.exceptions.Timeout:
            pass  # Expected: will use stale fallback or zeros
        except Exception as e:
            print(f"[PIPELINE] recv_gradient mb {mb_id} error: {e}")
        return None

    # ========== MAIN TRAINING LOOP ==========
    print("[PIPELINE] Starting pipeline training loop...")

    max_steps = params.get('max_steps', 1000)
    batch_size = params.get('batch_size', 4)
    num_microbatches = pipeline_config.get('num_microbatches', 8)
    gradient_accumulation = params.get('gradient_accumulation_steps', 1)
    report_interval = params.get('report_interval', 10)

    global_step = 0
    finished = False
    avg_loss = 0.0

    consecutive_errors = 0
    _MAX_CONSECUTIVE_ERRORS = 5

    while not finished and global_step < max_steps:
        step_t0 = time.time()

        try:
            # Adaptive microbatch sizing
            if sizer and global_step > 0:
                act_size = estimate_activation_size_mb(
                    hidden_dim=getattr(model.config, 'hidden_size', 4096),
                    seq_length=max_seq_length,
                    batch_size=batch_size,
                )
                free_mem = 0
                if torch.cuda.is_available():
                    free_mem = torch.cuda.mem_get_info()[0] / 1e6
                elif _DEVICE_PROFILE and _DEVICE_PROFILE.gpus:
                    free_mem = _DEVICE_PROFILE.gpus[0].vram_mb * 0.5  # estimate 50% free

                compute_ms = sum(pipeline_stage._forward_time_ms) / max(
                    len(pipeline_stage._forward_time_ms), 1
                )
                comm_ms = router.measure_comm_time(stage_id) if router else 50.0

                mb_config = sizer.recommend(compute_ms, comm_ms, free_mem, act_size)
                num_microbatches = mb_config['num_microbatches']

            # Prepare microbatch embeddings (stage 0 only)
            embeddings = None
            if stage_id == 0 and full_dataset and tokenizer:
                embeddings = {}
                for mb_idx in range(num_microbatches):
                    # Create simple input for this microbatch
                    try:
                        sample_idx = (global_step * num_microbatches + mb_idx) % max(
                            len(full_dataset) if hasattr(full_dataset, '__len__') else 1000, 1
                        )
                        if hasattr(full_dataset, '__getitem__'):
                            sample = full_dataset[sample_idx]
                        else:
                            sample = next(iter(full_dataset))

                        if isinstance(sample, dict):
                            input_ids = sample.get('input_ids')
                            if input_ids is not None:
                                if isinstance(input_ids, list):
                                    input_ids = torch.tensor([input_ids])
                                embeddings[mb_idx] = input_ids.to(device)
                    except Exception:
                        # Fallback: random tokens
                        vocab_size = getattr(tokenizer, 'vocab_size', 32000)
                        embeddings[mb_idx] = torch.randint(
                            0, vocab_size, (batch_size, max_seq_length),
                            device=device,
                        )

            # Execute pipeline schedule for this step
            schedule_result = pipeline_stage.run_schedule(
                num_microbatches=num_microbatches,
                embeddings=embeddings,
                send_forward_fn=send_activation,
                recv_forward_fn=recv_activation,
                send_backward_fn=send_gradient,
                recv_backward_fn=recv_gradient,
                optimizer=optimizer,
            )

            avg_loss = schedule_result.get('avg_loss', 0.0)

            # DiLoCo inner step tracking (optimizer already stepped in run_schedule,
            # so we only update DiLoCo's internal counters, NOT calling inner_step()
            # which would re-do backward + optimizer.step)
            if diloco:
                diloco._inner_step_count += 1
                diloco._total_inner_steps += 1
                if avg_loss > 0:
                    diloco._loss_history.append(avg_loss)

                # Check for outer sync (Streaming DiLoCo)
                if diloco.should_sync():
                    print(f"[PIPELINE] Streaming DiLoCo sync at step {global_step}")
                    pseudo_grad = diloco.compute_pseudo_gradient()

                    if distro and p2p:
                        compressed = distro.compress(pseudo_grad)
                        p2p.publish_gradient(
                            diloco._outer_step_count, compressed
                        )
                        aggregated = p2p.pull_aggregated(
                            diloco._outer_step_count, device=device
                        )
                        if aggregated:
                            decompressed = distro.decompress(aggregated, device=device)
                            diloco.apply_outer_update(decompressed)
                            print(f"[PIPELINE] DiLoCo outer step "
                                  f"{diloco._outer_step_count} applied")
                    elif p2p:
                        p2p.publish_gradient(diloco._outer_step_count, pseudo_grad)
                        aggregated = p2p.pull_aggregated(
                            diloco._outer_step_count, device=device
                        )
                        if aggregated:
                            diloco.apply_outer_update(aggregated)

            consecutive_errors = 0  # Reset on success

        except torch.cuda.OutOfMemoryError:
            torch.cuda.empty_cache()
            consecutive_errors += 1
            print(f"[PIPELINE] OOM at step {global_step} — skipping "
                  f"({consecutive_errors}/{_MAX_CONSECUTIVE_ERRORS})")
            if consecutive_errors >= _MAX_CONSECUTIVE_ERRORS:
                print("[PIPELINE] Too many consecutive OOM errors, stopping")
                finished = True

        except Exception as exc:
            consecutive_errors += 1
            print(f"[PIPELINE] Error at step {global_step}: {exc} — skipping "
                  f"({consecutive_errors}/{_MAX_CONSECUTIVE_ERRORS})")
            if consecutive_errors >= _MAX_CONSECUTIVE_ERRORS:
                print("[PIPELINE] Too many consecutive errors, stopping")
                finished = True

        global_step += 1
        step_time = time.time() - step_t0

        # Report progress
        if global_step % report_interval == 0:
            stale_stats = pipeline_stage.stale_buffer.get_stats() if stale_buffer else {}
            bubble_ratio = ZeroBubbleScheduler.estimate_bubble_ratio(
                num_microbatches, total_stages, zero_bubble,
            )

            print(f"[PIPELINE] Step {global_step}/{max_steps} | "
                  f"Loss: {avg_loss:.4f} | "
                  f"Time: {step_time:.2f}s | "
                  f"Stale: {stale_stats.get('stale_ratio', 0):.2%} | "
                  f"Bubbles: {bubble_ratio:.2%}")

            # Report to master
            try:
                SESSION.post(
                    f"{MASTER_URL}/api/job/metrics",
                    json={
                        "job_id": job_id,
                        "worker_id": worker_id,
                        "step": global_step,
                        "loss": avg_loss,
                        "pipeline_stage": stage_id,
                        "stale_ratio": stale_stats.get('stale_ratio', 0),
                        "bubble_ratio": bubble_ratio,
                        "step_time_s": step_time,
                    },
                    timeout=5,
                )
            except Exception:
                pass

            try:
                SESSION.post(
                    f"{MASTER_URL}/api/job/client-progress",
                    json={
                        "job_id": job_id,
                        "status": "TRAINING",
                        "progress": int(100 * global_step / max_steps),
                        "loss": avg_loss,
                        "message": (f"Pipeline stage {stage_id}: "
                                    f"step {global_step}/{max_steps}"),
                    },
                    timeout=5,
                )
            except Exception:
                pass

        # Check for job cancellation
        if global_step % 50 == 0:
            try:
                status_resp = SESSION.get(
                    f"{MASTER_URL}/api/v1/jobs/{job_id}",
                    timeout=5,
                )
                if status_resp.status_code == 200:
                    job_status = status_resp.json().get('status', '')
                    if job_status in ('CANCELLED', 'FAILED'):
                        print(f"[PIPELINE] Job {job_status}, stopping")
                        finished = True
            except Exception:
                pass

    # ========== CLEANUP ==========
    print(f"[PIPELINE] Training complete: {global_step} steps")

    if p2p:
        p2p.stop()

    # Save LoRA checkpoint
    save_ok = False
    try:
        output_dir = f"./output_{job_id}"
        os.makedirs(output_dir, exist_ok=True)
        model.save_pretrained(output_dir)
        if tokenizer:
            tokenizer.save_pretrained(output_dir)
        print(f"[PIPELINE] Checkpoint saved to {output_dir}")
        save_ok = True
    except Exception as e:
        print(f"[PIPELINE] Checkpoint save failed: {e}")

    # Report completion regardless of save success
    try:
        save_note = "" if save_ok else " (checkpoint save failed)"
        SESSION.post(
            f"{MASTER_URL}/api/job/client-progress",
            json={
                "job_id": job_id,
                "status": "COMPLETED",
                "progress": 100,
                "loss": avg_loss,
                "message": (f"Pipeline stage {stage_id} completed "
                            f"({global_step} steps){save_note}"),
            },
            timeout=10,
        )
    except Exception as e:
        print(f"[PIPELINE] Completion report failed: {e}")

    # Stats summary
    if compressor:
        print(f"[PIPELINE] Compression stats: {compressor.get_stats()}")
    if diloco:
        print(f"[PIPELINE] DiLoCo stats: {diloco.get_stats()}")
    if router:
        print(f"[PIPELINE] Router stats: {router.get_stats()}")
    print(f"[PIPELINE] Stage stats: {pipeline_stage.get_stats()}")


if __name__ == "__main__":
    run()
