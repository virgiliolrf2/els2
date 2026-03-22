# Els LLM Module - Text Model Fine-Tuning with LoRA
"""
Functions for loading, configuring, and training Large Language Models.
Supports 4-bit quantization via unsloth or bitsandbytes.
Now with full customization support via models.py registry.
"""

import logging
import torch
from typing import Optional, List, Dict, Any, Tuple, Union, Callable
from .config import DEFAULT_LORA_CONFIG, TARGET_MODULES, DEFAULT_TRAINING_ARGS, QUANTIZATION_4BIT

logger = logging.getLogger("els.llm")

try:
    from .models import get_model_config, detect_model_family, find_all_linear_layers
    HAS_MODELS = True
except ImportError:
    HAS_MODELS = False


# Module-level collator so it's picklable by Windows multiprocessing (spawn)
try:
    from transformers import DataCollatorForLanguageModeling as _DCFLM

    class SmartLMCollator(_DCFLM):
        """DataCollator that warns when >50% of a batch is padding tokens."""
        def __call__(self, features, return_tensors=None):
            batch = super().__call__(features, return_tensors=return_tensors)
            if 'labels' in batch:
                labels = batch['labels']
                total_tokens = labels.numel()
                masked_tokens = (labels == -100).sum().item()
                if total_tokens > 0 and masked_tokens / total_tokens > 0.5:
                    logger.warning(
                        f"Batch has {masked_tokens/total_tokens*100:.0f}% masked tokens "
                        f"({masked_tokens}/{total_tokens}). Consider using shorter max_seq_length "
                        f"or filtering short samples to avoid loss=0 steps."
                    )
            return batch
except ImportError:
    SmartLMCollator = None


def load_model(
    model_name: str,
    max_seq_length: int = 2048,
    load_in_4bit: bool = True,
    dtype: Optional[torch.dtype] = None,
    device_map: str = "auto",
    trust_remote_code: bool = True,
    bitnet: bool = False,
    bitnet_config: Optional[Dict[str, Any]] = None,
    cpu_only: bool = False,
) -> Tuple[Any, Any]:
    """
    Load a language model and tokenizer with optional quantization.

    Tries to use unsloth for optimized loading, falls back to transformers + bitsandbytes.
    Supports BitNet 1.58-bit conversion for extreme VRAM reduction.

    Args:
        model_name: HuggingFace model ID or local path
        max_seq_length: Maximum sequence length for tokenizer
        load_in_4bit: Whether to load in 4-bit quantization
        dtype: Data type (auto-detected if None)
        device_map: Device mapping strategy
        trust_remote_code: Allow remote code execution
        bitnet: If True, convert model to BitNet 1.58-bit after loading
        bitnet_config: Configuration dict for BitNet conversion
        cpu_only: If True, force CPU-only mode with optimizations

    Returns:
        Tuple of (model, tokenizer)

    Example:
        >>> model, tokenizer = els.llm.load_model("unsloth/llama-3-8b-bnb-4bit")
        >>> model, tokenizer = els.llm.load_model("meta-llama/Llama-3-8B", bitnet=True)
    """
    
    # Try unsloth first (optimized for LoRA training)
    try:
        from unsloth import FastLanguageModel
        
        model, tokenizer = FastLanguageModel.from_pretrained(
            model_name=model_name,
            max_seq_length=max_seq_length,
            dtype=dtype,
            load_in_4bit=load_in_4bit,
            trust_remote_code=trust_remote_code,
        )
        logger.info(f"Loaded model via Unsloth: {model_name}")
        return model, tokenizer
        
    except ImportError:
        logger.warning("Unsloth not found. Using transformers + bitsandbytes.")
    except Exception as e:
        logger.warning(f"Unsloth failed: {e}. Falling back to transformers.")
    
    # Fallback to transformers + bitsandbytes
    from transformers import AutoModelForCausalLM, AutoTokenizer
    
    bnb_config = None
    if load_in_4bit:
        try:
            from transformers import BitsAndBytesConfig
            import bitsandbytes  # Check if installed
            
            bnb_config = BitsAndBytesConfig(
                load_in_4bit=True,
                bnb_4bit_compute_dtype=torch.float16,
                bnb_4bit_quant_type="nf4",
                bnb_4bit_use_double_quant=True,
            )
        except ImportError:
            logger.warning("bitsandbytes not found. Loading in full precision (more VRAM required). Install: pip install bitsandbytes")
            load_in_4bit = False
    
    import os as _os, tempfile as _tmpmod
    _offload_dir = _os.path.join(_tmpmod.gettempdir(), "elysium_offload")
    _os.makedirs(_offload_dir, exist_ok=True)

    _load_kwargs = dict(
        quantization_config=bnb_config,
        device_map=device_map,
        trust_remote_code=trust_remote_code,
        torch_dtype=dtype or torch.float16,
        low_cpu_mem_usage=True,
        offload_folder=_offload_dir,
        offload_state_dict=True,
    )

    # On Windows, safetensors.safe_open() uses mmap which can exhaust
    # virtual address space (OS error 1455) even with adequate page file.
    # Patch safe_open with a streaming reader that parses the header from
    # disk and reads individual tensors via seek+read into pre-allocated
    # torch tensors (zero-copy via ctypes).
    import sys as _sys
    _patched = False
    _original_safe_open = None
    if _sys.platform == "win32":
        try:
            import safetensors as _sf_mod
            _original_safe_open = _sf_mod.safe_open

            _TORCH_DTYPES = {
                "F64": torch.float64, "F32": torch.float32, "F16": torch.float16,
                "BF16": torch.bfloat16, "I64": torch.int64, "I32": torch.int32,
                "I16": torch.int16, "I8": torch.int8, "U8": torch.uint8,
                "BOOL": torch.bool,
            }

            class _TensorSlice:
                """Lazy tensor slice that reads directly into pre-allocated memory."""
                __slots__ = ('_dtype_str', '_shape', '_filename', '_abs_offset', '_nbytes')

                def __init__(self, dtype_str, shape, filename, abs_offset, nbytes):
                    self._dtype_str = dtype_str
                    self._shape = list(shape)
                    self._filename = filename
                    self._abs_offset = abs_offset
                    self._nbytes = nbytes

                def get_dtype(self):
                    return self._dtype_str

                def get_shape(self):
                    return self._shape

                def __getitem__(self, idx):
                    """Read tensor from disk directly into pre-allocated torch memory."""
                    import ctypes
                    td = _TORCH_DTYPES.get(self._dtype_str, torch.float32)
                    # Pre-allocate the tensor (CPU RAM only, no copies)
                    t = torch.empty(self._shape, dtype=td)
                    nbytes = t.nelement() * t.element_size()
                    # Create a ctypes buffer pointing to the tensor's data
                    c_buf = (ctypes.c_char * nbytes).from_address(t.data_ptr())
                    # Read from disk directly into tensor memory (zero-copy)
                    with open(self._filename, "rb") as fh:
                        fh.seek(self._abs_offset)
                        fh.readinto(c_buf)
                    return t

            class _StreamingSafeOpen:
                """Drop-in replacement for safetensors.safe_open without mmap."""
                __slots__ = ('_filename', '_device', '_header', '_meta', '_data_offset')

                def __init__(self, filename, framework="pt", device="cpu"):
                    import struct, json as _json
                    self._filename = str(filename)
                    self._device = str(device)
                    with open(self._filename, "rb") as fh:
                        header_size = struct.unpack("<Q", fh.read(8))[0]
                        header_bytes = fh.read(header_size)
                    self._header = _json.loads(header_bytes)
                    self._meta = self._header.pop("__metadata__", {})
                    self._data_offset = 8 + header_size

                def keys(self):
                    return list(self._header.keys())

                def metadata(self):
                    return self._meta

                def get_slice(self, name):
                    info = self._header[name]
                    begin, end = info["data_offsets"]
                    return _TensorSlice(
                        info["dtype"], info["shape"],
                        self._filename, self._data_offset + begin, end - begin,
                    )

                def get_tensor(self, name):
                    s = self.get_slice(name)
                    t = s[...]
                    if self._device not in ("cpu", "meta"):
                        t = t.to(self._device)
                    return t

                def __enter__(self):
                    return self

                def __exit__(self, *args):
                    pass

            _sf_mod.safe_open = _StreamingSafeOpen
            try:
                import transformers.modeling_utils as _tmu
                if hasattr(_tmu, 'safe_open'):
                    _tmu.safe_open = _StreamingSafeOpen
            except Exception:
                pass
            _patched = True
            logger.info("Patched safetensors.safe_open for Windows (avoids mmap OS error 1455)")
        except ImportError:
            pass

    try:
        model = AutoModelForCausalLM.from_pretrained(model_name, **_load_kwargs)
    except (OSError, MemoryError) as e:
        err_msg = str(e).lower()
        is_mmap_error = (
            "1455" in str(e) or "paginação" in err_msg
            or "page" in err_msg or isinstance(e, MemoryError)
        )
        if not is_mmap_error:
            raise
        logger.warning(f"Primary load failed ({type(e).__name__}). Retrying on CPU...")
        _cpu_kwargs = {k: v for k, v in _load_kwargs.items()
                      if k not in ("device_map", "quantization_config")}
        model = AutoModelForCausalLM.from_pretrained(
            model_name, device_map="cpu",
            offload_folder=_offload_dir,
            offload_state_dict=True,
            **_cpu_kwargs)
        # Move to best available GPU (not just CUDA)
        try:
            from services.device_manager import DeviceManager
            _dm_fallback = DeviceManager()
            _best = _dm_fallback.best_device()
            if _best != "cpu":
                model = model.to(_best)
        except Exception:
            if torch.cuda.is_available():
                model = model.to("cuda")
    finally:
        if _patched and _original_safe_open is not None:
            _sf_mod.safe_open = _original_safe_open
            try:
                _tmu.safe_open = _original_safe_open
            except Exception:
                pass
    
    model._elysium_offload_dir = _offload_dir

    tokenizer = AutoTokenizer.from_pretrained(
        model_name,
        trust_remote_code=trust_remote_code,
    )

    # Set padding token if missing
    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token
    
    tokenizer.model_max_length = max_seq_length

    logger.info(f"Loaded model via Transformers: {model_name}")

    # Apply BitNet 1.58-bit conversion if requested
    if bitnet:
        from .bitnet import convert_to_bitnet, BitNetConfig, estimate_bitnet_savings
        bc = BitNetConfig(**(bitnet_config or {}))
        model = convert_to_bitnet(model, bc)
        savings = estimate_bitnet_savings(model)
        logger.info(
            f"[BitNet] Compression: {savings['compression_ratio']:.1f}x, "
            f"savings: {savings['savings_pct']:.0f}%"
        )

    # Apply CPU optimizations if requested
    if cpu_only:
        from .cpu_training import optimize_for_cpu, CPUTrainingConfig
        model = optimize_for_cpu(model, CPUTrainingConfig())

    return model, tokenizer


def add_lora_adapters(
    model: Any,
    r: int = 16,
    alpha: int = 32,
    target_modules: Optional[List[str]] = None,
    dropout: float = 0.0,
    bias: str = "none",
    use_gradient_checkpointing: bool = True,
    random_state: int = 42,
) -> Any:
    """
    Add LoRA adapters to a model for parameter-efficient fine-tuning.
    
    Args:
        model: The base model to add adapters to
        r: LoRA rank (lower = fewer parameters)
        alpha: LoRA alpha (scaling factor)
        target_modules: List of modules to apply LoRA to. Auto-detected if None.
        dropout: Dropout probability
        bias: Bias training mode ("none", "all", "lora_only")
        use_gradient_checkpointing: Enable gradient checkpointing for memory efficiency
        random_state: Random seed
        
    Returns:
        Model with LoRA adapters
        
    Example:
        >>> model = els.llm.add_lora_adapters(model, r=16, alpha=32)
    """
    
    # Try unsloth method first
    try:
        from unsloth import FastLanguageModel
        
        if target_modules is None:
            target_modules = TARGET_MODULES["default"]
        
        model = FastLanguageModel.get_peft_model(
            model,
            r=r,
            lora_alpha=alpha,
            lora_dropout=dropout,
            target_modules=target_modules,
            bias=bias,
            use_gradient_checkpointing=use_gradient_checkpointing,
            random_state=random_state,
        )
        logger.info(f"LoRA adapters added via Unsloth (r={r}, alpha={alpha})")
        return model
        
    except (ImportError, AttributeError):
        pass
    
    # Fallback to peft
    from peft import LoraConfig, get_peft_model, prepare_model_for_kbit_training
    
    # Prepare for k-bit training
    model = prepare_model_for_kbit_training(model)
    
    if use_gradient_checkpointing:
        model.gradient_checkpointing_enable()
    
    # Auto-detect target modules based on model architecture
    if target_modules is None:
        model_type = getattr(model.config, "model_type", "default").lower()
        target_modules = TARGET_MODULES.get(model_type, TARGET_MODULES["default"])
    
    lora_config = LoraConfig(
        r=r,
        lora_alpha=alpha,
        lora_dropout=dropout,
        target_modules=target_modules,
        bias=bias,
        task_type="CAUSAL_LM",
    )
    
    model = get_peft_model(model, lora_config)
    
    # Print trainable parameters
    trainable, total = model.get_nb_trainable_parameters()
    logger.info(f"LoRA adapters added via PEFT (r={r}, alpha={alpha})")
    logger.info(f"Trainable: {trainable:,} / {total:,} ({100 * trainable / total:.2f}%)")
    
    return model


def load_model_layers(
    model_name: str,
    layer_start: int = 0,
    layer_end: Optional[int] = None,
    load_in_4bit: bool = True,
    max_seq_length: int = 2048,
    dtype: Optional[torch.dtype] = None,
    trust_remote_code: bool = True,
) -> Tuple[Any, Any]:
    """
    Load only a slice of transformer layers for pipeline-parallel stages.

    Instead of loading the full model, this loads all weights then prunes
    layers outside the assigned range. Each pipeline stage holds only its
    assigned layers, allowing models larger than a single GPU.

    Args:
        model_name: HuggingFace model ID or local path.
        layer_start: First transformer block index (inclusive).
        layer_end: Last transformer block index (exclusive). None = all remaining.
        load_in_4bit: Enable 4-bit quantization (NF4).
        max_seq_length: Maximum sequence length.
        dtype: Torch dtype override.
        trust_remote_code: Trust remote code in model config.

    Returns:
        (model, tokenizer): The model with only the specified layers.
    """
    from transformers import AutoConfig

    logger.info(
        "Loading model layers [%d:%s] from %s",
        layer_start, layer_end, model_name,
    )

    # Step 1: Load config to determine architecture
    config = AutoConfig.from_pretrained(
        model_name, trust_remote_code=trust_remote_code,
    )

    # Detect total layer count
    num_layers = getattr(config, 'num_hidden_layers', None)
    if num_layers is None:
        num_layers = getattr(config, 'n_layer', 32)

    if layer_end is None:
        layer_end = num_layers
    layer_end = min(layer_end, num_layers)

    logger.info(
        "Model has %d layers, loading [%d:%d] (%d layers)",
        num_layers, layer_start, layer_end, layer_end - layer_start,
    )

    # Step 2: Load the full model then prune
    model, tokenizer = load_model(
        model_name=model_name,
        max_seq_length=max_seq_length,
        load_in_4bit=load_in_4bit,
        dtype=dtype,
        trust_remote_code=trust_remote_code,
    )

    # Step 3: Find and prune layers outside our range
    # Common layer attribute paths by architecture
    layer_attr_candidates = [
        ("model", "layers"),              # LLaMA, Mistral, Qwen2, Gemma
        ("model", "decoder", "layers"),   # OPT, BART
        ("transformer", "h"),             # GPT-2, GPT-J, GPT-NeoX
        ("gpt_neox", "layers"),           # GPT-NeoX standalone
    ]

    layers_parent = None
    layers_attr = None

    for path in layer_attr_candidates:
        obj = model
        parent = None
        attr = None
        try:
            for part in path:
                parent = obj
                attr = part
                obj = getattr(obj, part)
            if hasattr(obj, '__len__') and len(obj) > 0:
                layers_parent = parent
                layers_attr = attr
                layers_module = obj
                break
        except AttributeError:
            continue

    if layers_parent is None:
        logger.warning(
            "Could not find transformer layers in model. "
            "Returning full model."
        )
        return model, tokenizer

    total_found = len(layers_module)
    logger.info(
        "Found %d layers, pruning to [%d:%d]",
        total_found, layer_start, layer_end,
    )

    # Step 4: Replace layers with only the assigned slice
    end = min(layer_end, total_found)
    if isinstance(layers_module, torch.nn.ModuleList):
        pruned = torch.nn.ModuleList(
            [layers_module[i] for i in range(layer_start, end)]
        )
    else:
        pruned = torch.nn.ModuleList(
            [layers_module[i] for i in range(layer_start, end)]
        )
    setattr(layers_parent, layers_attr, pruned)

    # Step 5: Free memory from pruned layers
    import gc
    gc.collect()
    if torch.cuda.is_available():
        torch.cuda.empty_cache()

    remaining = sum(p.numel() for p in model.parameters())
    logger.info(
        "Model pruned: %d/%d layers, %d params remaining",
        end - layer_start, total_found, remaining,
    )

    return model, tokenizer


def auto_batch_size(max_seq_length: int = 2048, bitnet: bool = False) -> int:
    """
    Detect free VRAM and suggest an optimal per-device batch size.

    Heuristic based on free VRAM after model is loaded:
      - <2 GB free  -> batch 1
      - 2-4 GB free -> batch 2
      - 4-8 GB free -> batch 4
      - 8-16 GB     -> batch 8
      - >16 GB      -> batch 16

    With BitNet enabled, forward pass uses ~10x less memory,
    allowing 3-5x larger batch sizes.

    Returns:
        Suggested batch size (int, minimum 1)
    """
    if not torch.cuda.is_available():
        return 4 if bitnet else 2  # CPU: BitNet enables larger batches

    try:
        free_mem = torch.cuda.mem_get_info()[0] / (1024 ** 3)  # free VRAM in GB
    except Exception:
        return 2

    # Sequence length scaling factor (baseline 2048)
    seq_factor = 2048 / max(max_seq_length, 512)

    if free_mem < 1.5:
        base = 2
    elif free_mem < 3:
        base = 2
    elif free_mem < 6:
        base = 4
    elif free_mem < 12:
        base = 8
    else:
        base = 16

    batch = max(2, int(base * seq_factor))

    # BitNet: forward pass uses ~10x less activation memory
    if bitnet:
        batch = min(batch * 4, 64)

    logger.info(f"Auto batch size: {batch} (free VRAM: {free_mem:.1f} GB, seq_len: {max_seq_length}, bitnet: {bitnet})")
    return batch


def setup_trainer(
    model: Any,
    tokenizer: Any,
    dataset: Any,
    output_dir: str = "./outputs",
    max_seq_length: int = 2048,
    learning_rate: float = 2e-4,
    max_steps: int = 100,
    per_device_batch_size: Optional[int] = None,
    gradient_accumulation_steps: int = 4,
    warmup_steps: int = 10,
    logging_steps: int = 1,
    save_steps: int = 50,
    dataset_text_field: str = "text",
    packing: bool = False,
    **kwargs,
) -> Any:
    """
    Configure an SFTTrainer for supervised fine-tuning.
    
    Args:
        model: Model with LoRA adapters
        tokenizer: Tokenizer
        dataset: Training dataset
        output_dir: Output directory for checkpoints
        max_seq_length: Max sequence length
        learning_rate: Learning rate
        max_steps: Maximum training steps
        per_device_batch_size: Batch size per GPU
        gradient_accumulation_steps: Gradient accumulation
        warmup_steps: Warmup steps
        logging_steps: Log every N steps
        save_steps: Save checkpoint every N steps
        dataset_text_field: Column containing text data
        packing: Enable sequence packing
        **kwargs: Additional TrainingArguments
        
    Returns:
        Configured SFTTrainer
        
    Example:
        >>> trainer = els.llm.setup_trainer(model, tokenizer, dataset, max_steps=100)
    """
    from transformers import TrainingArguments, Trainer, DataCollatorForLanguageModeling
    from .config import validate_training_args

    # Validate inputs before proceeding
    validate_training_args(
        learning_rate=learning_rate,
        max_steps=max_steps,
        max_seq_length=max_seq_length,
    )

    # Auto-detect batch size if not explicitly provided
    if per_device_batch_size is None:
        per_device_batch_size = auto_batch_size(max_seq_length)

    from .utils import detect_training_dtype, setup_gpu_optimizations

    # Determine dtype capabilities (overridable via kwargs)
    _fp16, _bf16 = detect_training_dtype()
    fp16 = kwargs.pop('fp16', _fp16)
    bf16 = kwargs.pop('bf16', _bf16)

    # Enable GPU performance flags
    setup_gpu_optimizations()

    # Check for GaLore optimizer request
    requested_optim = kwargs.pop('optim', None)
    use_galore = (requested_optim == 'galore')
    galore_rank = kwargs.pop('galore_rank', 128)
    galore_update_freq = kwargs.pop('galore_update_freq', 200)
    galore_scale = kwargs.pop('galore_scale', 1.0)

    if use_galore:
        # GaLore uses a custom optimizer passed to Trainer — set optim to
        # a placeholder that won't create a second optimizer.
        optim_str = "adamw_torch"
    else:
        optim_str = requested_optim or ("adamw_torch_fused" if torch.cuda.is_available() else "adamw_torch")

    training_args = TrainingArguments(
        output_dir=output_dir,
        per_device_train_batch_size=per_device_batch_size,
        gradient_accumulation_steps=gradient_accumulation_steps,
        warmup_steps=warmup_steps,
        max_steps=max_steps,
        learning_rate=learning_rate,
        fp16=fp16,
        bf16=bf16,
        logging_steps=logging_steps,
        save_steps=save_steps,
        optim=optim_str,
        weight_decay=kwargs.pop('weight_decay', 0.01),
        lr_scheduler_type=kwargs.pop('lr_scheduler_type', "cosine"),
        seed=kwargs.pop('seed', 42),
        max_grad_norm=kwargs.pop('max_grad_norm', 1.0),
        report_to="none",
        remove_unused_columns=False,
        dataloader_pin_memory=torch.cuda.is_available(),
        dataloader_num_workers=0,  # Windows spawn can't pickle complex collators
        torch_compile=kwargs.pop('torch_compile', False),
        **kwargs,
    )
    
    # Tokenize dataset if it has a text column
    def tokenize_function(examples):
        return tokenizer(
            examples[dataset_text_field],
            truncation=True,
            max_length=max_seq_length,
            padding=False,  # Let collator handle dynamic padding per batch
        )

    # Check if dataset needs tokenization
    if dataset_text_field in dataset.column_names:
        # Filter empty samples before tokenization
        dataset = dataset.filter(lambda x: x[dataset_text_field] and x[dataset_text_field].strip())
        tokenized_dataset = dataset.map(
            tokenize_function,
            batched=True,
            remove_columns=dataset.column_names,
        )
        # Filter out samples that produced no tokens
        tokenized_dataset = tokenized_dataset.filter(lambda x: len(x['input_ids']) > 1)
    else:
        tokenized_dataset = dataset

    # Use module-level SmartLMCollator (picklable on Windows)
    data_collator = SmartLMCollator(
        tokenizer=tokenizer,
        mlm=False,  # Causal LM, not masked
    )
    
    # Create metrics callback for Master reporting
    from transformers import TrainerCallback
    import os
    
    class MetricsReporterCallback(TrainerCallback):
        """Reports training metrics to Elysium Master with global step tracking."""

        def __init__(self, master_url="http://127.0.0.1:5000"):
            import time as _time
            self.master_url = master_url
            self.job_id = os.environ.get("ELYSIUM_JOB_ID", "unknown")
            self.worker_id = os.environ.get("ELYSIUM_WORKER_ID", "unknown")
            self._start_time = _time.time()
            self._batch_size = per_device_batch_size
            self._seq_length = max_seq_length

        def on_train_begin(self, args, state, control, **kwargs):
            import time as _time
            self._start_time = _time.time()

        def on_log(self, args, state, control, logs=None, **kwargs):
            if logs is None:
                return

            # Skip non-training log entries (runtime stats, summaries) that have no loss
            loss = logs.get("loss")
            if loss is None:
                return

            # Re-read step offset each call (changes between tasks in work-stealing loop)
            step_offset = int(os.environ.get("ELYSIUM_STEP_OFFSET", "0"))
            global_step = step_offset + state.global_step

            # Estimate throughput: tokens/sec
            import time as _time
            elapsed = _time.time() - self._start_time
            throughput = 0
            if elapsed > 0 and state.global_step > 0:
                throughput = round(
                    (state.global_step * self._batch_size * self._seq_length) / elapsed, 1
                )

            try:
                import requests
                requests.post(
                    f"{self.master_url}/api/job/metrics",
                    json={
                        "job_id": self.job_id,
                        "worker_id": self.worker_id,
                        "step": global_step,
                        "loss": loss,
                        "learning_rate": logs.get("learning_rate", 0.0),
                        "throughput": throughput
                    },
                    timeout=2
                )
            except Exception as e:
                logger.debug(f"Metrics reporting failed (non-fatal): {e}")
    
    class TrainingDiagnosticsCallback(TrainerCallback):
        """Monitors training health: detects loss=0, stagnation, and logs summary."""

        def __init__(self):
            self.losses = []
            self.zero_loss_steps = 0
            self.stagnation_count = 0
            self.best_loss = float('inf')
            self.start_time = None

        def on_train_begin(self, args, state, control, **kwargs):
            import time as _time
            self.start_time = _time.time()

        def on_log(self, args, state, control, logs=None, **kwargs):
            if logs is None:
                return
            loss = logs.get("loss")
            if loss is not None:
                self.losses.append(loss)
                if loss == 0.0:
                    self.zero_loss_steps += 1
                    logger.warning(
                        f"Step {state.global_step}: loss=0.0 detected! "
                        f"This usually means the entire batch was padding. "
                        f"Total zero-loss steps so far: {self.zero_loss_steps}"
                    )
                if loss < self.best_loss:
                    self.best_loss = loss
                    self.stagnation_count = 0
                else:
                    self.stagnation_count += 1
                    if self.stagnation_count >= 20:
                        logger.warning(
                            f"Loss has not improved for {self.stagnation_count} steps "
                            f"(best={self.best_loss:.4f}, current={loss:.4f})"
                        )

        def on_train_end(self, args, state, control, **kwargs):
            import time as _time
            elapsed = _time.time() - self.start_time if self.start_time else 0
            avg_loss = sum(self.losses) / len(self.losses) if self.losses else 0
            logger.info(
                f"Training Summary: {state.global_step} steps, "
                f"best_loss={self.best_loss:.4f}, avg_loss={avg_loss:.4f}, "
                f"zero_loss_steps={self.zero_loss_steps}, "
                f"time={elapsed:.1f}s"
            )

    callbacks = [MetricsReporterCallback(), TrainingDiagnosticsCallback()]

    # Build GaLore optimizer if requested
    galore_optimizer = None
    galore_scheduler = None
    if use_galore:
        try:
            from training.galore import make_galore_optimizer
            galore_optimizer = make_galore_optimizer(
                model,
                lr=learning_rate,
                rank=galore_rank,
                update_proj_freq=galore_update_freq,
                weight_decay=training_args.weight_decay,
                scale=galore_scale,
            )
            # Create a linear warmup + cosine scheduler
            from transformers import get_scheduler
            num_training_steps = max_steps if max_steps > 0 else 1000
            galore_scheduler = get_scheduler(
                "cosine",
                optimizer=galore_optimizer,
                num_warmup_steps=warmup_steps,
                num_training_steps=num_training_steps,
            )
            logger.info(
                f"GaLore optimizer enabled: rank={galore_rank}, "
                f"update_freq={galore_update_freq}, scale={galore_scale}"
            )
            savings = galore_optimizer.get_memory_savings()
            logger.info(
                f"GaLore memory savings: {savings['savings_percent']:.1f}% "
                f"({savings['galore_params']}/{savings['total_params']} params projected)"
            )
        except Exception as e:
            logger.warning(f"GaLore init failed, falling back to AdamW: {e}")
            galore_optimizer = None
            galore_scheduler = None

    trainer = Trainer(
        model=model,
        args=training_args,
        train_dataset=tokenized_dataset,
        data_collator=data_collator,
        callbacks=callbacks,
        optimizers=(galore_optimizer, galore_scheduler) if galore_optimizer else (None, None),
    )

    logger.info(f"Trainer configured (max_steps={max_steps}, lr={learning_rate})")
    if galore_optimizer:
        logger.info("GaLore memory-efficient training ACTIVE")
    logger.info("Metrics reporting enabled")
    return trainer


def run_training(trainer: Any, resume_from_checkpoint: Optional[str] = None) -> Any:
    """
    Execute training.
    
    Args:
        trainer: Configured SFTTrainer
        resume_from_checkpoint: Path to checkpoint to resume from
        
    Returns:
        Training result
        
    Example:
        >>> result = els.llm.run_training(trainer)
    """
    import time as _time
    import logging as _logging
    _run_logger = _logging.getLogger("els.llm")

    _run_logger.info("Starting Training...")
    start_time = _time.time()

    result = trainer.train(resume_from_checkpoint=resume_from_checkpoint)

    elapsed = _time.time() - start_time
    _run_logger.info("Training Complete!")
    _run_logger.info(
        f"Post-Training Summary: total_steps={result.global_step}, "
        f"final_loss={result.training_loss:.4f}, "
        f"time={elapsed:.1f}s ({elapsed/60:.1f}min)"
    )

    return result


# ==================== ADVANCED CUSTOMIZATION FUNCTIONS ====================

def load_model_custom(
    model_name: str,
    custom_config: Optional[Dict] = None,
    auto_detect: bool = True,
    **kwargs
) -> Tuple[Any, Any]:
    """
    Load model with automatic configuration detection and custom overrides.
    
    Args:
        model_name: HuggingFace model ID
        custom_config: Dictionary of custom config overrides
        auto_detect: Use automatic model family detection
        **kwargs: Additional arguments passed to load_model()
    
    Returns:
        Tuple of (model, tokenizer)
    
    Example:
        >>> # Auto-detect and override max_seq_length
        >>> model, tokenizer = load_model_custom(
        ...     "mistralai/Mistral-7B-v0.1",
        ...     custom_config={'max_seq_length': 8192}
        ... )
    """
    if HAS_MODELS and auto_detect:
        model_config = get_model_config(model_name, custom_config)
        
        # Merge detected config with kwargs
        if 'max_seq_length' not in kwargs:
            kwargs['max_seq_length'] = model_config.max_seq_length
        
        logger.info(f"Auto-detected model family: {detect_model_family(model_name)}")
    
    return load_model(model_name, **kwargs)


def add_lora_custom(
    model: Any,
    model_name: Optional[str] = None,
    custom_target_modules: Optional[List[str]] = None,
    auto_detect_modules: bool = False,
    **kwargs
) -> Any:
    """
    Add LoRA with full customization and auto-detection support.
    
    Args:
        model: Base model
        model_name: Model name for auto-detection (optional)
        custom_target_modules: Custom list of modules to apply LoRA
        auto_detect_modules: Automatically find all linear layers
        **kwargs: Additional arguments for add_lora_adapters()
    
    Returns:
        Model with LoRA adapters
    
    Example:
        >>> # Auto-detect all linear layers
        >>> model = add_lora_custom(
        ...     model,
        ...     auto_detect_modules=True,
        ...     r=32,
        ...     alpha=64
        ... )
        
        >>> # Custom target modules
        >>> model = add_lora_custom(
        ...     model,
        ...     custom_target_modules=['attention.q', 'attention.k'],
        ...     r=16
        ... )
    """
    target_modules = custom_target_modules
    
    # Auto-detect from model name
    if model_name and HAS_MODELS and target_modules is None:
        model_config = get_model_config(model_name)
        target_modules = model_config.target_modules
        
        # Use recommended LoRA config
        if 'r' not in kwargs:
            kwargs['r'] = model_config.optimal_lora_r
        if 'alpha' not in kwargs:
            kwargs['alpha'] = model_config.optimal_lora_alpha
    
    # Auto-detect from model structure
    if auto_detect_modules and HAS_MODELS:
        target_modules = find_all_linear_layers(model)
        logger.info(f"Auto-detected {len(target_modules)} linear layers: {target_modules[:5]}...")
    
    return add_lora_adapters(
        model,
        target_modules=target_modules,
        **kwargs
    )


def setup_custom_trainer(
    model: Any,
    tokenizer: Any,
    dataset: Any,
    custom_collator: Optional[Callable] = None,
    custom_callbacks: Optional[List[Any]] = None,
    compute_metrics: Optional[Callable] = None,
    **kwargs
) -> Any:
    """
    Setup trainer with custom data collator, callbacks, and metrics.
    
    Args:
        model: Model with LoRA adapters
        tokenizer: Tokenizer
        dataset: Training dataset
        custom_collator: Custom data collator function
        custom_callbacks: List of custom callbacks
        compute_metrics: Custom metrics computation function
        **kwargs: Additional arguments for setup_trainer()
    
    Returns:
        Configured Trainer
    
    Example:
        >>> from transformers import TrainerCallback
        >>> class MyCallback(TrainerCallback):
        ...     def on_epoch_end(self, args, state, control, **kwargs):
        ...         print(f"Epoch {state.epoch} completed!")
        >>> 
        >>> trainer = setup_custom_trainer(
        ...     model, tokenizer, dataset,
        ...     custom_callbacks=[MyCallback()],
        ...     max_steps=100
        ... )
    """
    from transformers import Trainer, TrainingArguments, DataCollatorForLanguageModeling
    
    # Setup base trainer
    trainer = setup_trainer(model, tokenizer, dataset, **kwargs)
    
    # Replace data collator if custom provided
    if custom_collator:
        trainer.data_collator = custom_collator
    
    # Add custom callbacks
    if custom_callbacks:
        for callback in custom_callbacks:
            trainer.add_callback(callback)
    
    # Set compute_metrics if provided
    if compute_metrics:
        trainer.compute_metrics = compute_metrics
    
    return trainer


def run_custom_training_loop(
    model: Any,
    tokenizer: Any,
    dataset: Any,
    num_epochs: int = 1,
    batch_size: int = 4,
    learning_rate: float = 2e-4,
    device: str = 'cuda',
    callback_on_batch: Optional[Callable] = None,
    callback_on_epoch: Optional[Callable] = None,
) -> Dict[str, Any]:
    """
    Run a fully custom training loop with fine-grained control.
    
    Args:
        model: Model to train
        tokenizer: Tokenizer
        dataset: Training dataset
        num_epochs: Number of epochs
        batch_size: Batch size
        learning_rate: Learning rate
        device: Device to train on
        callback_on_batch: Function called after each batch (batch_idx, loss)
        callback_on_epoch: Function called after each epoch (epoch, avg_loss)
    
    Returns:
        Dictionary with training statistics
    
    Example:
        >>> def my_batch_callback(batch_idx, loss):
        ...     if batch_idx % 10 == 0:
        ...         print(f"Batch {batch_idx}: loss = {loss:.4f}")
        >>> 
        >>> stats = run_custom_training_loop(
        ...     model, tokenizer, dataset,
        ...     num_epochs=3,
        ...     callback_on_batch=my_batch_callback
        ... )
    """
    import torch
    from torch.utils.data import DataLoader
    from torch.optim import AdamW
    from transformers import get_linear_schedule_with_warmup
    
    # Move model to device
    model.to(device)
    model.train()
    
    # Create dataloader
    dataloader = DataLoader(
        dataset,
        batch_size=batch_size,
        shuffle=True,
        collate_fn=None  # Assumes dataset is already tokenized
    )
    
    # Setup optimizer
    optimizer = AdamW(model.parameters(), lr=learning_rate)
    
    # Setup learning rate scheduler
    num_training_steps = num_epochs * len(dataloader)
    scheduler = get_linear_schedule_with_warmup(
        optimizer,
        num_warmup_steps=num_training_steps // 10,
        num_training_steps=num_training_steps
    )
    
    # Training loop
    stats = {
        'epoch_losses': [],
        'batch_losses': [],
        'learning_rates': []
    }
    
    logger.info(f"Starting custom training loop ({num_epochs} epochs, {len(dataloader)} batches/epoch)")
    
    for epoch in range(num_epochs):
        epoch_loss = 0.0
        
        for batch_idx, batch in enumerate(dataloader):
            # Move batch to device
            batch = {k: v.to(device) if torch.is_tensor(v) else v for k, v in batch.items()}
            
            # Forward pass
            outputs = model(**batch)
            loss = outputs.loss
            
            # Backward pass
            loss.backward()
            optimizer.step()
            scheduler.step()
            optimizer.zero_grad()
            
            # Track stats
            batch_loss = loss.item()
            epoch_loss += batch_loss
            stats['batch_losses'].append(batch_loss)
            stats['learning_rates'].append(scheduler.get_last_lr()[0])
            
            # Callback
            if callback_on_batch:
                callback_on_batch(batch_idx, batch_loss)
        
        # Epoch stats
        avg_epoch_loss = epoch_loss / len(dataloader)
        stats['epoch_losses'].append(avg_epoch_loss)
        
        logger.info(f"Epoch {epoch + 1}/{num_epochs} - Avg Loss: {avg_epoch_loss:.4f}")
        
        # Callback
        if callback_on_epoch:
            callback_on_epoch(epoch, avg_epoch_loss)
    
    logger.info("Custom training loop completed!")
    return stats


def create_custom_callback(
    on_train_begin: Optional[Callable] = None,
    on_epoch_end: Optional[Callable] = None,
    on_step_end: Optional[Callable] = None,
    on_train_end: Optional[Callable] = None,
) -> Any:
    """
    Create a custom TrainerCallback with specified functions.
    
    Args:
        on_train_begin: Function called at training start
        on_epoch_end: Function called at epoch end
        on_step_end: Function called at step end
        on_train_end: Function called at training end
    
    Returns:
        TrainerCallback instance
    
    Example:
        >>> def epoch_callback(args, state, control, **kwargs):
        ...     print(f"Completed epoch {state.epoch}")
        >>> 
        >>> callback = create_custom_callback(on_epoch_end=epoch_callback)
        >>> trainer = setup_trainer(..., custom_callbacks=[callback])
    """
    from transformers import TrainerCallback
    
    class CustomCallback(TrainerCallback):
        def on_train_begin(self, args, state, control, **kwargs):
            if on_train_begin:
                on_train_begin(args, state, control, **kwargs)
        
        def on_epoch_end(self, args, state, control, **kwargs):
            if on_epoch_end:
                on_epoch_end(args, state, control, **kwargs)
        
        def on_step_end(self, args, state, control, **kwargs):
            if on_step_end:
                on_step_end(args, state, control, **kwargs)
        
        def on_train_end(self, args, state, control, **kwargs):
            if on_train_end:
                on_train_end(args, state, control, **kwargs)
    
    return CustomCallback()


def auto_tune_hyperparameters(
    model_name: str,
    dataset_size: int,
    available_vram_gb: float,
    task_type: str = 'instruction_following'
) -> Dict[str, Any]:
    """
    Automatically suggest optimal hyperparameters based on constraints.
    
    Args:
        model_name: HuggingFace model ID
        dataset_size: Number of training samples
        available_vram_gb: Available VRAM in GB
        task_type: Type of task
    
    Returns:
        Dictionary of recommended hyperparameters
    
    Example:
        >>> params = auto_tune_hyperparameters(
        ...     "mistralai/Mistral-7B-v0.1",
        ...     dataset_size=10000,
        ...     available_vram_gb=12
        ... )
        >>> print(params)
        {'batch_size': 2, 'lora_r': 16, 'max_steps': 5000, ...}
    """
    if HAS_MODELS:
        from .models import get_recommended_config
        return get_recommended_config(model_name, task_type, available_vram_gb)
    
    # Fallback to basic recommendations
    recommendations = {
        'batch_size': 2 if available_vram_gb < 12 else 4,
        'gradient_accumulation_steps': 8 if available_vram_gb < 12 else 4,
        'lora_r': 16,
        'lora_alpha': 32,
        'learning_rate': 2e-4,
        'max_steps': min(dataset_size // 2, 1000),
        'warmup_steps': 100,
        'load_in_4bit': available_vram_gb < 16
    }
    
    return recommendations


def enable_mixed_precision(model: Any, mode: str = 'fp16') -> Any:
    """
    Enable mixed precision training for faster and more memory-efficient training.
    
    Args:
        model: Model to configure
        mode: 'fp16' or 'bf16'
    
    Returns:
        Configured model
    
    Example:
        >>> model = enable_mixed_precision(model, mode='bf16')
    """
    if mode == 'fp16':
        model = model.half()
    elif mode == 'bf16':
        model = model.to(torch.bfloat16)
    
    logger.info(f"Mixed precision enabled: {mode}")
    return model


# Export all functions
__all__ = [
    'load_model',
    'add_lora_adapters',
    'setup_trainer',
    'run_training',
    'load_model_custom',
    'add_lora_custom',
    'setup_custom_trainer',
    'run_custom_training_loop',
    'create_custom_callback',
    'auto_tune_hyperparameters',
    'enable_mixed_precision',
]

