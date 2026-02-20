# Els Configuration Defaults

# Default LoRA Configuration
DEFAULT_LORA_CONFIG = {
    "r": 16,
    "lora_alpha": 32,
    "lora_dropout": 0.0,
    "bias": "none",
    "task_type": "CAUSAL_LM",
}

# Default Target Modules for Common Architectures
TARGET_MODULES = {
    "llama": ["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"],
    "mistral": ["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"],
    "qwen": ["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"],
    "phi": ["q_proj", "k_proj", "v_proj", "dense", "fc1", "fc2"],
    "gemma": ["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"],
    "default": ["q_proj", "k_proj", "v_proj", "o_proj"],
}

# Vision Model Specific Targets (includes projector layers)
VISION_TARGET_MODULES = {
    "llava": ["q_proj", "k_proj", "v_proj", "o_proj", "multi_modal_projector.linear_1", "multi_modal_projector.linear_2"],
    "qwen_vl": ["q_proj", "k_proj", "v_proj", "o_proj", "visual.proj"],
    "default": ["q_proj", "k_proj", "v_proj", "o_proj"],
}

# Training Defaults
DEFAULT_TRAINING_ARGS = {
    "per_device_train_batch_size": 2,
    "gradient_accumulation_steps": 4,
    "warmup_steps": 10,
    "max_steps": 100,
    "learning_rate": 2e-4,
    "fp16": False,  # Will be set based on GPU capability
    "bf16": False,
    "logging_steps": 1,
    "optim": "adamw_8bit",
    "weight_decay": 0.01,
    "lr_scheduler_type": "cosine",
    "seed": 42,
}

# Quantization Config
QUANTIZATION_4BIT = {
    "load_in_4bit": True,
    "bnb_4bit_compute_dtype": "float16",
    "bnb_4bit_quant_type": "nf4",
    "bnb_4bit_use_double_quant": True,
}

# Learning Rate Defaults per Module
# Each module uses different LR because of different model architectures:
# - LLM (2e-4): LoRA fine-tuning on large causal LMs needs higher LR for adapter convergence
# - Vision (2e-5): VLMs need lower LR to avoid destabilizing pretrained vision encoder
# - Audio/Whisper (1e-5): Seq2Seq models with pretrained encoder-decoder are sensitive to LR
# - Classification (2e-5): BERT-style models converge well with standard fine-tuning LR
LEARNING_RATE_DEFAULTS = {
    "llm": 2e-4,
    "vision": 2e-5,
    "audio": 1e-5,
    "classification": 2e-5,
}


def validate_training_args(**kwargs):
    """
    Validate training arguments before creating TrainingArguments.
    Raises ValueError for invalid values.
    """
    lr = kwargs.get("learning_rate")
    if lr is not None:
        if not (1e-7 <= lr <= 1e-1):
            raise ValueError(
                f"learning_rate={lr} is outside valid range [1e-7, 1e-1]. "
                f"Typical values: LLM=2e-4, Vision=2e-5, Audio=1e-5"
            )

    max_steps = kwargs.get("max_steps")
    if max_steps is not None and max_steps <= 0:
        raise ValueError(f"max_steps must be > 0, got {max_steps}")

    max_seq = kwargs.get("max_seq_length")
    if max_seq is not None:
        if not (64 <= max_seq <= 131072):
            raise ValueError(
                f"max_seq_length={max_seq} is outside valid range [64, 131072]"
            )
