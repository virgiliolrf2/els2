# Els Utils Module - Saving, Merging, and Utilities
"""
Utility functions for saving models, merging LoRA adapters, inference preparation,
and shared training helpers (dtype detection, GPU optimization).
"""

import os
import logging
import torch
from pathlib import Path
from typing import Optional, Any, Tuple

logger = logging.getLogger("els.utils")


def detect_training_dtype() -> Tuple[bool, bool]:
    """
    Detect optimal training dtype based on GPU capabilities.

    Returns:
        Tuple of (fp16, bf16) booleans for TrainingArguments.
    """
    if not torch.cuda.is_available():
        return False, False
    bf16 = torch.cuda.is_bf16_supported()
    fp16 = not bf16
    logger.info(f"Detected training dtype: fp16={fp16}, bf16={bf16}")
    return fp16, bf16


def setup_gpu_optimizations():
    """
    Enable GPU performance flags (cudnn benchmark, TF32) if CUDA is available.
    Call once before training.
    """
    if not torch.cuda.is_available():
        return
    torch.backends.cudnn.benchmark = True
    torch.backends.cuda.matmul.allow_tf32 = True
    torch.backends.cudnn.allow_tf32 = True
    logger.info("GPU optimizations enabled (cudnn.benchmark, TF32)")


def save_inference_ready(
    model: Any,
    output_path: str,
    tokenizer: Optional[Any] = None,
    merge_lora: bool = True,
    safe_serialization: bool = True,
    push_to_hub: bool = False,
    hub_repo: Optional[str] = None,
    hub_token: Optional[str] = None,
) -> str:
    """
    Save a model ready for inference by merging LoRA adapters.
    
    Args:
        model: Trained model with LoRA adapters
        output_path: Directory to save the model
        tokenizer: Tokenizer to save alongside model
        merge_lora: Whether to merge LoRA weights into base model
        safe_serialization: Use safetensors format
        push_to_hub: Push to HuggingFace Hub
        hub_repo: Hub repository name
        hub_token: Hub authentication token
        
    Returns:
        Path to saved model
        
    Example:
        >>> els.utils.save_inference_ready(model, "./model_final", tokenizer=tokenizer)
    """
    output_path = Path(output_path)
    output_path.mkdir(parents=True, exist_ok=True)
    
    logger.info(f"Saving model to: {output_path}")
    
    # Try unsloth method first
    try:
        from unsloth import FastLanguageModel
        
        if merge_lora:
            FastLanguageModel.save_pretrained_merged(
                model,
                str(output_path),
                tokenizer,
                save_method="merged_16bit" if safe_serialization else "merged",
            )
            logger.info("Model saved (Unsloth merged)")
            return str(output_path)
            
    except (ImportError, AttributeError):
        pass
    
    # PEFT method
    if merge_lora and hasattr(model, 'merge_and_unload'):
        logger.info("Merging LoRA adapters...")
        model = model.merge_and_unload()
    
    # Save model
    model.save_pretrained(
        str(output_path),
        safe_serialization=safe_serialization,
    )
    
    # Save tokenizer
    if tokenizer:
        tokenizer.save_pretrained(str(output_path))
    
    logger.info(f"Model saved to: {output_path}")
    
    # Push to Hub
    if push_to_hub and hub_repo:
        logger.info(f"Pushing to Hub: {hub_repo}")
        model.push_to_hub(hub_repo, token=hub_token)
        if tokenizer:
            tokenizer.push_to_hub(hub_repo, token=hub_token)
        logger.info("Pushed to HuggingFace Hub")
    
    return str(output_path)


def save_lora_only(
    model: Any,
    output_path: str,
    tokenizer: Optional[Any] = None,
) -> str:
    """
    Save only the LoRA adapter weights (not merged).
    
    Useful for smaller file sizes and keeping base model separate.
    
    Args:
        model: Model with LoRA adapters
        output_path: Directory to save adapters
        tokenizer: Tokenizer to save
        
    Returns:
        Path to saved adapters
        
    Example:
        >>> els.utils.save_lora_only(model, "./lora_adapters")
    """
    output_path = Path(output_path)
    output_path.mkdir(parents=True, exist_ok=True)
    
    logger.info(f"Saving LoRA adapters to: {output_path}")
    
    model.save_pretrained(str(output_path))
    
    if tokenizer:
        tokenizer.save_pretrained(str(output_path))
    
    logger.info("LoRA adapters saved")
    return str(output_path)


def load_lora_for_inference(
    base_model_name: str,
    lora_path: str,
    load_in_4bit: bool = False,
    device_map: str = "auto",
) -> tuple:
    """
    Load a base model and apply saved LoRA adapters for inference.
    
    Args:
        base_model_name: HuggingFace ID of the base model
        lora_path: Path to saved LoRA adapters
        load_in_4bit: Load base model in 4-bit
        device_map: Device mapping
        
    Returns:
        Tuple of (model, tokenizer)
        
    Example:
        >>> model, tokenizer = els.utils.load_lora_for_inference(
        ...     "meta-llama/Llama-3-8B",
        ...     "./lora_adapters"
        ... )
    """
    from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig
    from peft import PeftModel
    
    logger.info(f"Loading base model: {base_model_name}")
    
    bnb_config = None
    if load_in_4bit:
        bnb_config = BitsAndBytesConfig(
            load_in_4bit=True,
            bnb_4bit_compute_dtype=torch.float16,
            bnb_4bit_quant_type="nf4",
        )
    
    model = AutoModelForCausalLM.from_pretrained(
        base_model_name,
        quantization_config=bnb_config,
        device_map=device_map,
        torch_dtype=torch.float16,
    )
    
    logger.info(f"Loading LoRA adapters from: {lora_path}")
    model = PeftModel.from_pretrained(model, lora_path)
    
    tokenizer = AutoTokenizer.from_pretrained(lora_path)
    
    logger.info("Model ready for inference")
    return model, tokenizer


def convert_to_gguf(
    model_path: str,
    output_path: str,
    quantization: str = "q4_k_m",
) -> str:
    """
    Convert a model to GGUF format for llama.cpp.
    
    Requires llama.cpp tools installed.
    
    Args:
        model_path: Path to saved HF model
        output_path: Output GGUF file path
        quantization: Quantization method (q4_k_m, q5_k_m, q8_0, f16)
        
    Returns:
        Path to GGUF file
        
    Example:
        >>> els.utils.convert_to_gguf("./model_final", "./model.gguf")
    """
    logger.info(f"Converting to GGUF: {quantization}")
    
    # Try unsloth method
    try:
        from unsloth import FastLanguageModel
        
        # Load model
        model, tokenizer = FastLanguageModel.from_pretrained(model_path)
        
        # Save as GGUF
        model.save_pretrained_gguf(
            output_path.replace(".gguf", ""),
            tokenizer,
            quantization_method=quantization,
        )
        logger.info(f"GGUF saved to: {output_path}")
        return output_path
        
    except ImportError:
        logger.warning("Unsloth not found. Manual llama.cpp conversion required.")
        logger.warning(f"Run: python convert.py {model_path} --outtype {quantization}")
        raise


def estimate_vram(
    model_name: str,
    max_seq_length: int = 2048,
    batch_size: int = 2,
    lora_r: int = 16,
) -> dict:
    """
    Estimate VRAM requirements for training.
    
    Args:
        model_name: Model identifier
        max_seq_length: Maximum sequence length
        batch_size: Training batch size
        lora_r: LoRA rank
        
    Returns:
        Dictionary with estimates
        
    Example:
        >>> els.utils.estimate_vram("meta-llama/Llama-3-8B")
        {'base_model_gb': 8.0, 'lora_gb': 0.2, 'training_gb': 12.0}
    """
    # Rough estimates based on model name/size
    param_count = 0
    
    model_lower = model_name.lower()
    if "70b" in model_lower:
        param_count = 70e9
    elif "33b" in model_lower or "34b" in model_lower:
        param_count = 34e9
    elif "13b" in model_lower:
        param_count = 13e9
    elif "8b" in model_lower:
        param_count = 8e9
    elif "7b" in model_lower:
        param_count = 7e9
    elif "3b" in model_lower:
        param_count = 3e9
    elif "1b" in model_lower:
        param_count = 1e9
    else:
        param_count = 7e9  # Default assumption
    
    # Estimates
    base_4bit_gb = (param_count * 0.5) / 1e9  # 4-bit = 0.5 bytes/param
    lora_gb = (param_count * 0.01 * lora_r / 16) / 1e9  # ~1% params, scaled by rank
    activation_gb = (batch_size * max_seq_length * 8192 * 2) / 1e9  # Rough activation estimate
    
    total_training_gb = base_4bit_gb + lora_gb + activation_gb + 2  # 2GB buffer
    
    logger.info(f"VRAM Estimate for {model_name}:")
    logger.info(f"  Base Model (4-bit): ~{base_4bit_gb:.1f} GB")
    logger.info(f"  LoRA Adapters: ~{lora_gb:.1f} GB")
    logger.info(f"  Training Total: ~{total_training_gb:.1f} GB")
    
    return {
        "base_model_gb": round(base_4bit_gb, 1),
        "lora_gb": round(lora_gb, 1),
        "training_gb": round(total_training_gb, 1),
    }


def print_gpu_info():
    """Print GPU information and availability."""
    if not torch.cuda.is_available():
        logger.warning("No GPU available. Training will be slow or impossible.")
        return
    
    logger.info(f"GPU: {torch.cuda.get_device_name(0)}")
    logger.info(f"VRAM: {torch.cuda.get_device_properties(0).total_memory / 1e9:.1f} GB")
    logger.info(f"Compute Capability: {torch.cuda.get_device_capability()}")
    logger.info(f"BF16 Support: {torch.cuda.is_bf16_supported()}")
