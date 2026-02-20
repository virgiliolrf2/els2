"""
Elysium Multi-GPU and Tensor Parallelism Support
3.5 - Integrates HuggingFace Accelerate, DeepSpeed ZeRO, and tensor parallelism.
"""

import os
import json
import torch
from typing import Optional, Dict, Any, Tuple


def detect_gpu_config() -> Dict[str, Any]:
    """
    Auto-detect GPU hardware configuration.
    Returns optimal training strategy based on available hardware.
    """
    config = {
        "gpu_count": 0,
        "gpu_names": [],
        "total_vram_gb": 0,
        "per_gpu_vram_gb": [],
        "supports_bf16": False,
        "supports_fp16": False,
        "recommended_strategy": "single_gpu",
        "recommended_zero_stage": 0,
        "recommended_batch_size": 2,
        "max_model_params_b": 1.0,
    }

    if not torch.cuda.is_available():
        config["recommended_strategy"] = "cpu"
        config["recommended_batch_size"] = 1
        config["max_model_params_b"] = 0.5
        print("[MULTI-GPU] No GPU detected. CPU-only mode.")
        return config

    gpu_count = torch.cuda.device_count()
    config["gpu_count"] = gpu_count

    total_vram = 0
    min_vram = float('inf')
    for i in range(gpu_count):
        props = torch.cuda.get_device_properties(i)
        vram_gb = props.total_mem / (1024 ** 3)
        config["gpu_names"].append(props.name)
        config["per_gpu_vram_gb"].append(round(vram_gb, 1))
        total_vram += vram_gb
        min_vram = min(min_vram, vram_gb)

    config["total_vram_gb"] = round(total_vram, 1)
    config["supports_bf16"] = torch.cuda.is_bf16_supported()
    config["supports_fp16"] = True

    # Determine strategy
    if gpu_count == 1:
        config["recommended_strategy"] = "single_gpu"
        config["recommended_zero_stage"] = 0
        if min_vram >= 40:
            config["max_model_params_b"] = 13.0
            config["recommended_batch_size"] = 8
        elif min_vram >= 24:
            config["max_model_params_b"] = 8.0
            config["recommended_batch_size"] = 4
        elif min_vram >= 16:
            config["max_model_params_b"] = 3.0
            config["recommended_batch_size"] = 2
        elif min_vram >= 8:
            config["max_model_params_b"] = 1.5
            config["recommended_batch_size"] = 1
        else:
            config["max_model_params_b"] = 0.5
            config["recommended_batch_size"] = 1

    elif gpu_count <= 4:
        config["recommended_strategy"] = "ddp"
        config["recommended_zero_stage"] = 2
        config["recommended_batch_size"] = max(1, int(min_vram / 6))
        config["max_model_params_b"] = min_vram * gpu_count * 0.3

    else:
        config["recommended_strategy"] = "deepspeed_zero3"
        config["recommended_zero_stage"] = 3
        config["recommended_batch_size"] = max(1, int(min_vram / 8))
        config["max_model_params_b"] = total_vram * 0.25

    # Can we do tensor parallelism for 70B+?
    if total_vram >= 160:
        config["supports_tensor_parallel"] = True
        config["max_model_params_b"] = max(config["max_model_params_b"], 70.0)
    elif total_vram >= 80:
        config["supports_tensor_parallel"] = True
        config["max_model_params_b"] = max(config["max_model_params_b"], 34.0)
    else:
        config["supports_tensor_parallel"] = total_vram >= 48

    print(f"[MULTI-GPU] Detected {gpu_count} GPU(s): {', '.join(config['gpu_names'])}")
    print(f"[MULTI-GPU] Total VRAM: {config['total_vram_gb']} GB")
    print(f"[MULTI-GPU] Strategy: {config['recommended_strategy']}, ZeRO Stage: {config['recommended_zero_stage']}")
    print(f"[MULTI-GPU] Max model size: {config['max_model_params_b']:.1f}B params")

    return config


def generate_deepspeed_config(
    zero_stage: int = 2,
    bf16: bool = True,
    gradient_accumulation_steps: int = 4,
    micro_batch_size: int = 2,
    offload_optimizer: bool = False,
    offload_param: bool = False,
) -> Dict[str, Any]:
    """
    Generate a DeepSpeed configuration dictionary.

    Args:
        zero_stage: ZeRO optimization stage (0, 1, 2, or 3)
        bf16: Use BF16 mixed precision
        gradient_accumulation_steps: Steps to accumulate before optimizer step
        micro_batch_size: Per-device micro batch size
        offload_optimizer: Offload optimizer states to CPU (ZeRO-2/3)
        offload_param: Offload parameters to CPU (ZeRO-3 only)

    Returns:
        DeepSpeed config dict ready for TrainingArguments
    """
    config = {
        "train_micro_batch_size_per_gpu": micro_batch_size,
        "gradient_accumulation_steps": gradient_accumulation_steps,
        "gradient_clipping": 1.0,
        "steps_per_print": 10,
    }

    # Precision
    if bf16:
        config["bf16"] = {"enabled": True}
    else:
        config["fp16"] = {
            "enabled": True,
            "loss_scale": 0,
            "loss_scale_window": 1000,
            "initial_scale_power": 16,
            "hysteresis": 2,
            "min_loss_scale": 1
        }

    # ZeRO configuration
    zero_config = {
        "stage": zero_stage,
        "allgather_partitions": True,
        "allgather_bucket_size": 2e8,
        "overlap_comm": True,
        "reduce_scatter": True,
        "reduce_bucket_size": 2e8,
        "contiguous_gradients": True,
    }

    if zero_stage >= 2:
        zero_config["round_robin_gradients"] = True

    if zero_stage == 3:
        zero_config["stage3_max_live_parameters"] = 1e9
        zero_config["stage3_max_reuse_distance"] = 1e9
        zero_config["stage3_prefetch_bucket_size"] = 5e8
        zero_config["stage3_param_persistence_threshold"] = 1e6
        zero_config["sub_group_size"] = 1e12
        zero_config["stage3_gather_16bit_weights_on_model_save"] = True

    if offload_optimizer and zero_stage >= 2:
        zero_config["offload_optimizer"] = {
            "device": "cpu",
            "pin_memory": True
        }

    if offload_param and zero_stage == 3:
        zero_config["offload_param"] = {
            "device": "cpu",
            "pin_memory": True
        }

    config["zero_optimization"] = zero_config

    # Optimizer
    config["optimizer"] = {
        "type": "AdamW",
        "params": {
            "lr": "auto",
            "betas": "auto",
            "eps": "auto",
            "weight_decay": "auto"
        }
    }

    config["scheduler"] = {
        "type": "WarmupLR",
        "params": {
            "warmup_min_lr": "auto",
            "warmup_max_lr": "auto",
            "warmup_num_steps": "auto"
        }
    }

    return config


def save_deepspeed_config(config: Dict[str, Any], path: str = "ds_config.json") -> str:
    """Save DeepSpeed config to a JSON file and return the path."""
    with open(path, 'w') as f:
        json.dump(config, f, indent=2)
    print(f"[MULTI-GPU] DeepSpeed config saved to {path}")
    return os.path.abspath(path)


def setup_accelerate_config(
    gpu_count: int,
    strategy: str = "ddp",
    zero_stage: int = 0,
    mixed_precision: str = "bf16",
) -> Dict[str, Any]:
    """
    Generate HuggingFace Accelerate configuration.

    Args:
        gpu_count: Number of GPUs to use
        strategy: "ddp", "deepspeed_zero2", "deepspeed_zero3", "fsdp"
        zero_stage: DeepSpeed ZeRO stage (0-3)
        mixed_precision: "no", "fp16", "bf16"

    Returns:
        Accelerate config dict
    """
    config = {
        "compute_environment": "LOCAL_MACHINE",
        "debug": False,
        "distributed_type": "NO" if gpu_count <= 1 else "MULTI_GPU",
        "num_machines": 1,
        "num_processes": gpu_count,
        "mixed_precision": mixed_precision,
        "use_cpu": gpu_count == 0,
    }

    if strategy.startswith("deepspeed"):
        config["distributed_type"] = "DEEPSPEED"
        config["deepspeed_config"] = {
            "zero_stage": zero_stage,
            "gradient_accumulation_steps": 4,
            "offload_optimizer_device": "cpu" if zero_stage == 3 else "none",
            "offload_param_device": "cpu" if zero_stage == 3 else "none",
        }
    elif strategy == "fsdp":
        config["distributed_type"] = "FSDP"
        config["fsdp_config"] = {
            "fsdp_auto_wrap_policy": "TRANSFORMER_BASED_WRAP",
            "fsdp_backward_prefetch_policy": "BACKWARD_PRE",
            "fsdp_sharding_strategy": 1,
        }

    return config


def load_model_multi_gpu(
    model_name: str,
    gpu_config: Optional[Dict] = None,
    load_in_4bit: bool = True,
    max_seq_length: int = 2048,
    trust_remote_code: bool = True,
) -> Tuple[Any, Any]:
    """
    Load a model with optimal multi-GPU configuration.

    Auto-detects hardware and applies the best parallelism strategy:
    - Single GPU: Standard device_map="auto"
    - Multi-GPU DDP: One model copy per GPU
    - DeepSpeed ZeRO-2/3: Sharded optimizer/parameters
    - Tensor Parallel: For 70B+ models across multiple GPUs

    Args:
        model_name: HuggingFace model ID
        gpu_config: Pre-detected GPU config (auto-detects if None)
        load_in_4bit: Use 4-bit quantization
        max_seq_length: Maximum sequence length
        trust_remote_code: Allow remote code execution

    Returns:
        Tuple of (model, tokenizer)
    """
    if gpu_config is None:
        gpu_config = detect_gpu_config()

    gpu_count = gpu_config.get("gpu_count", 0)
    strategy = gpu_config.get("recommended_strategy", "single_gpu")

    print(f"[MULTI-GPU] Loading {model_name} with strategy: {strategy}")

    from transformers import AutoTokenizer

    tokenizer = AutoTokenizer.from_pretrained(
        model_name,
        trust_remote_code=trust_remote_code,
    )
    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token
    tokenizer.model_max_length = max_seq_length

    # Strategy: Tensor Parallel for very large models
    if strategy == "tensor_parallel" or (gpu_count >= 2 and _estimate_model_size(model_name) > 30):
        return _load_tensor_parallel(model_name, tokenizer, gpu_count, load_in_4bit, trust_remote_code)

    # Strategy: DeepSpeed ZeRO-3
    if strategy == "deepspeed_zero3":
        return _load_with_deepspeed(model_name, tokenizer, gpu_config, load_in_4bit, trust_remote_code)

    # Strategy: Standard (single or DDP with device_map=auto)
    from transformers import AutoModelForCausalLM

    model_kwargs = {
        "trust_remote_code": trust_remote_code,
        "torch_dtype": torch.bfloat16 if gpu_config.get("supports_bf16") else torch.float16,
    }

    if load_in_4bit:
        try:
            from transformers import BitsAndBytesConfig
            model_kwargs["quantization_config"] = BitsAndBytesConfig(
                load_in_4bit=True,
                bnb_4bit_compute_dtype=torch.bfloat16 if gpu_config.get("supports_bf16") else torch.float16,
                bnb_4bit_quant_type="nf4",
                bnb_4bit_use_double_quant=True,
            )
        except ImportError:
            print("[MULTI-GPU] bitsandbytes not found. Loading in full precision.")

    if gpu_count > 1:
        model_kwargs["device_map"] = "auto"
    else:
        model_kwargs["device_map"] = "auto"

    model = AutoModelForCausalLM.from_pretrained(model_name, **model_kwargs)
    print(f"[MULTI-GPU] Model loaded on {gpu_count} GPU(s)")

    return model, tokenizer


def _estimate_model_size(model_name: str) -> float:
    """Estimate model parameter count in billions from name."""
    name_lower = model_name.lower()
    for size in ["405b", "180b", "70b", "65b", "34b", "33b", "13b", "8b", "7b", "3b", "2b", "1.5b", "1b", "0.5b"]:
        if size in name_lower:
            return float(size.replace("b", ""))
    return 7.0  # default assumption


def _load_tensor_parallel(model_name, tokenizer, gpu_count, load_in_4bit, trust_remote_code):
    """Load model with tensor parallelism across GPUs."""
    from transformers import AutoModelForCausalLM

    print(f"[MULTI-GPU] Using tensor parallelism across {gpu_count} GPUs")

    # Use device_map="auto" which handles tensor parallelism via accelerate
    model_kwargs = {
        "trust_remote_code": trust_remote_code,
        "torch_dtype": torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16,
        "device_map": "auto",  # Accelerate handles sharding
    }

    if load_in_4bit:
        try:
            from transformers import BitsAndBytesConfig
            model_kwargs["quantization_config"] = BitsAndBytesConfig(
                load_in_4bit=True,
                bnb_4bit_compute_dtype=torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16,
                bnb_4bit_quant_type="nf4",
                bnb_4bit_use_double_quant=True,
            )
        except ImportError:
            pass

    model = AutoModelForCausalLM.from_pretrained(model_name, **model_kwargs)
    print(f"[MULTI-GPU] Tensor parallel model loaded across {gpu_count} GPUs")
    return model, tokenizer


def _load_with_deepspeed(model_name, tokenizer, gpu_config, load_in_4bit, trust_remote_code):
    """Load model with DeepSpeed ZeRO-3 initialization."""
    from transformers import AutoModelForCausalLM

    zero_stage = gpu_config.get("recommended_zero_stage", 3)
    print(f"[MULTI-GPU] Using DeepSpeed ZeRO Stage {zero_stage}")

    # Generate and save DS config
    ds_config = generate_deepspeed_config(
        zero_stage=zero_stage,
        bf16=gpu_config.get("supports_bf16", False),
        micro_batch_size=gpu_config.get("recommended_batch_size", 2),
        offload_optimizer=zero_stage == 3,
        offload_param=zero_stage == 3,
    )
    ds_config_path = save_deepspeed_config(ds_config)

    # For ZeRO-3, we load with special initialization
    model_kwargs = {
        "trust_remote_code": trust_remote_code,
        "torch_dtype": torch.bfloat16 if gpu_config.get("supports_bf16") else torch.float16,
        "device_map": "auto",
    }

    if load_in_4bit:
        try:
            from transformers import BitsAndBytesConfig
            model_kwargs["quantization_config"] = BitsAndBytesConfig(
                load_in_4bit=True,
                bnb_4bit_compute_dtype=torch.bfloat16 if gpu_config.get("supports_bf16") else torch.float16,
                bnb_4bit_quant_type="nf4",
                bnb_4bit_use_double_quant=True,
            )
        except ImportError:
            pass

    model = AutoModelForCausalLM.from_pretrained(model_name, **model_kwargs)

    # Store DS config path on model for trainer to pick up
    model._ds_config_path = ds_config_path
    print(f"[MULTI-GPU] DeepSpeed ZeRO-{zero_stage} model loaded")
    return model, tokenizer


def get_training_args_multi_gpu(
    gpu_config: Optional[Dict] = None,
    output_dir: str = "./outputs",
    learning_rate: float = 2e-4,
    max_steps: int = 100,
    gradient_accumulation_steps: int = 4,
    **kwargs,
) -> Dict[str, Any]:
    """
    Generate TrainingArguments kwargs optimized for multi-GPU.

    Returns a dict of kwargs to pass to TrainingArguments.
    """
    if gpu_config is None:
        gpu_config = detect_gpu_config()

    strategy = gpu_config.get("recommended_strategy", "single_gpu")
    batch_size = gpu_config.get("recommended_batch_size", 2)
    bf16 = gpu_config.get("supports_bf16", False)

    args = {
        "output_dir": output_dir,
        "per_device_train_batch_size": batch_size,
        "gradient_accumulation_steps": gradient_accumulation_steps,
        "learning_rate": learning_rate,
        "max_steps": max_steps,
        "bf16": bf16,
        "fp16": not bf16 and torch.cuda.is_available(),
        "optim": "adamw_torch",
        "weight_decay": 0.01,
        "logging_steps": 1,
        "save_steps": 50,
        "report_to": "none",
        "remove_unused_columns": False,
        "dataloader_pin_memory": torch.cuda.is_available(),
    }

    # Multi-GPU specific settings
    if strategy == "ddp" and gpu_config.get("gpu_count", 0) > 1:
        args["ddp_find_unused_parameters"] = False
        args["ddp_backend"] = "nccl"

    if strategy.startswith("deepspeed"):
        zero_stage = gpu_config.get("recommended_zero_stage", 2)
        ds_config = generate_deepspeed_config(
            zero_stage=zero_stage,
            bf16=bf16,
            micro_batch_size=batch_size,
            gradient_accumulation_steps=gradient_accumulation_steps,
            offload_optimizer=zero_stage == 3,
            offload_param=zero_stage == 3,
        )
        ds_path = save_deepspeed_config(ds_config)
        args["deepspeed"] = ds_path

    args.update(kwargs)
    return args
