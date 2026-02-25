# Els Vision Module - Vision-Language Model Fine-Tuning with LoRA
"""
Functions for loading, configuring, and training Vision-Language Models (VLMs).
Supports LLaVA, Qwen-VL, and similar multimodal architectures.
"""

import logging
import torch
from typing import Optional, List, Dict, Any, Tuple, Union
from pathlib import Path
from .config import VISION_TARGET_MODULES, DEFAULT_TRAINING_ARGS

logger = logging.getLogger("els.vision")


def load_model(
    model_name: str,
    load_in_4bit: bool = True,
    device_map: str = "auto",
    trust_remote_code: bool = True,
    dtype: Optional[torch.dtype] = None,
) -> Tuple[Any, Any]:
    """
    Load a Vision-Language Model and its processor.
    
    Args:
        model_name: HuggingFace model ID (e.g., "llava-hf/llava-v1.6-mistral-7b-hf")
        load_in_4bit: Whether to load in 4-bit quantization
        device_map: Device mapping strategy
        trust_remote_code: Allow remote code execution
        dtype: Data type (auto-detected if None)
        
    Returns:
        Tuple of (model, processor)
        
    Example:
        >>> model, processor = els.vision.load_model("llava-hf/llava-v1.6-mistral-7b-hf")
    """
    from transformers import (
        AutoModelForVision2Seq,
        AutoProcessor,
        BitsAndBytesConfig,
        LlavaForConditionalGeneration,
    )
    
    bnb_config = None
    if load_in_4bit:
        bnb_config = BitsAndBytesConfig(
            load_in_4bit=True,
            bnb_4bit_compute_dtype=torch.float16,
            bnb_4bit_quant_type="nf4",
            bnb_4bit_use_double_quant=True,
        )
    
    # Try LLaVA-specific loader first
    model_lower = model_name.lower()
    
    try:
        if "llava" in model_lower:
            model = LlavaForConditionalGeneration.from_pretrained(
                model_name,
                quantization_config=bnb_config,
                device_map=device_map,
                trust_remote_code=trust_remote_code,
                dtype=dtype or torch.float16,
                low_cpu_mem_usage=True,
            )
        else:
            # Generic Vision2Seq loader
            model = AutoModelForVision2Seq.from_pretrained(
                model_name,
                quantization_config=bnb_config,
                device_map=device_map,
                trust_remote_code=trust_remote_code,
                dtype=dtype or torch.float16,
                low_cpu_mem_usage=True,
            )
    except Exception as e:
        print(f"[ELS] ⚠️ Vision2Seq failed, trying AutoModel: {e}")
        from transformers import AutoModel
        model = AutoModel.from_pretrained(
            model_name,
            quantization_config=bnb_config,
            device_map=device_map,
            trust_remote_code=trust_remote_code,
            dtype=dtype or torch.float16,
            low_cpu_mem_usage=True,
        )
    
    processor = AutoProcessor.from_pretrained(
        model_name,
        trust_remote_code=trust_remote_code,
    )
    
    print(f"[ELS] ✅ Loaded VLM: {model_name}")
    return model, processor


def add_lora_adapters(
    model: Any,
    r: int = 16,
    alpha: int = 32,
    target_modules: Optional[List[str]] = None,
    dropout: float = 0.0,
    bias: str = "none",
    use_gradient_checkpointing: bool = True,
) -> Any:
    """
    Add LoRA adapters to a VLM, targeting both language and vision projection layers.
    
    Args:
        model: The VLM to add adapters to
        r: LoRA rank
        alpha: LoRA alpha scaling
        target_modules: Modules to target. Auto-detected for known architectures.
        dropout: Dropout probability
        bias: Bias training mode
        use_gradient_checkpointing: Enable gradient checkpointing
        
    Returns:
        Model with LoRA adapters
        
    Example:
        >>> model = els.vision.add_lora_adapters(model, r=16, alpha=32)
    """
    from peft import LoraConfig, get_peft_model, prepare_model_for_kbit_training
    
    # Prepare for k-bit training
    model = prepare_model_for_kbit_training(model)
    
    if use_gradient_checkpointing:
        model.gradient_checkpointing_enable()
    
    # Auto-detect target modules for VLMs
    if target_modules is None:
        model_type = model.config.model_type.lower() if hasattr(model.config, "model_type") else "default"
        
        # Try to get VLM-specific modules
        if "llava" in model_type:
            target_modules = VISION_TARGET_MODULES.get("llava", VISION_TARGET_MODULES["default"])
        elif "qwen" in model_type:
            target_modules = VISION_TARGET_MODULES.get("qwen_vl", VISION_TARGET_MODULES["default"])
        else:
            # Find all linear/attention layers dynamically
            target_modules = _find_vision_target_modules(model)
    
    lora_config = LoraConfig(
        r=r,
        lora_alpha=alpha,
        lora_dropout=dropout,
        target_modules=target_modules,
        bias=bias,
        task_type="CAUSAL_LM",  # Most VLMs are causal
    )
    
    model = get_peft_model(model, lora_config)
    
    trainable, total = model.get_nb_trainable_parameters()
    print(f"[ELS] ✅ VLM LoRA adapters added (r={r}, alpha={alpha})")
    print(f"[ELS] 📊 Trainable: {trainable:,} / {total:,} ({100 * trainable / total:.2f}%)")
    
    return model


def _find_vision_target_modules(model: Any) -> List[str]:
    """
    Dynamically find suitable target modules for LoRA in a VLM.
    """
    targets = set()
    
    for name, module in model.named_modules():
        module_name = name.split(".")[-1]
        
        # Standard attention projections
        if module_name in ["q_proj", "k_proj", "v_proj", "o_proj"]:
            targets.add(module_name)
        
        # Multimodal projector layers
        if "projector" in name.lower() or "multi_modal" in name.lower():
            if hasattr(module, "weight"):
                targets.add(name)
    
    if not targets:
        targets = {"q_proj", "k_proj", "v_proj", "o_proj"}
    
    return list(targets)


class VisionDataProcessor:
    """
    Utility class for processing image-text pairs for VLM training.
    
    Example:
        >>> processor = els.vision.VisionDataProcessor(hf_processor)
        >>> batch = processor.process_sample(image, instruction, response)
    """
    
    def __init__(self, processor: Any, max_length: int = 2048):
        self.processor = processor
        self.max_length = max_length
    
    def process_sample(
        self,
        image: Any,
        instruction: str,
        response: str,
    ) -> Dict[str, Any]:
        """
        Process a single image-text sample.
        
        Args:
            image: PIL Image or path to image
            instruction: User instruction/prompt
            response: Expected response
            
        Returns:
            Dictionary with input_ids, attention_mask, pixel_values, labels
        """
        from PIL import Image
        
        # Load image if path
        if isinstance(image, (str, Path)):
            image = Image.open(image).convert("RGB")
        
        # Format conversation
        conversation = f"USER: <image>\n{instruction}\nASSISTANT: {response}"
        
        # Process
        inputs = self.processor(
            text=conversation,
            images=image,
            return_tensors="pt",
            padding="max_length",
            max_length=self.max_length,
            truncation=True,
        )
        
        # Set labels (for next token prediction)
        inputs["labels"] = inputs["input_ids"].clone()
        
        return inputs
    
    def process_batch(self, samples: List[Dict]) -> Dict[str, Any]:
        """
        Process a batch of samples.
        
        Args:
            samples: List of dicts with 'image', 'instruction', 'response' keys
            
        Returns:
            Batched tensors
        """
        from PIL import Image
        
        images = []
        texts = []
        
        for s in samples:
            img = s["image"]
            if isinstance(img, (str, Path)):
                img = Image.open(img).convert("RGB")
            images.append(img)
            
            text = f"USER: <image>\n{s['instruction']}\nASSISTANT: {s['response']}"
            texts.append(text)
        
        inputs = self.processor(
            text=texts,
            images=images,
            return_tensors="pt",
            padding=True,
            truncation=True,
            max_length=self.max_length,
        )
        
        inputs["labels"] = inputs["input_ids"].clone()
        
        return inputs


def setup_trainer(
    model: Any,
    processor: Any,
    dataset: Any,
    output_dir: str = "./outputs_vision",
    learning_rate: float = 2e-5,
    max_steps: int = 100,
    per_device_batch_size: int = 1,
    gradient_accumulation_steps: int = 4,
    **kwargs,
) -> Any:
    """
    Configure a Trainer for VLM fine-tuning.
    
    Args:
        model: VLM with LoRA adapters
        processor: VLM processor
        dataset: Training dataset (should yield dicts with 'pixel_values', 'input_ids', etc.)
        output_dir: Output directory
        learning_rate: Learning rate
        max_steps: Maximum training steps
        per_device_batch_size: Batch size
        gradient_accumulation_steps: Gradient accumulation
        **kwargs: Additional TrainingArguments
        
    Returns:
        Configured Trainer
    """
    from transformers import Trainer, TrainingArguments
    
    from .utils import detect_training_dtype, setup_gpu_optimizations
    fp16, bf16 = detect_training_dtype()
    setup_gpu_optimizations()

    training_args = TrainingArguments(
        output_dir=output_dir,
        per_device_train_batch_size=per_device_batch_size,
        gradient_accumulation_steps=gradient_accumulation_steps,
        max_steps=max_steps,
        learning_rate=learning_rate,
        fp16=fp16,
        bf16=bf16,
        logging_steps=1,
        save_steps=50,
        optim="adamw_8bit",
        remove_unused_columns=False,  # Important for VLM datasets
        report_to="none",
        dataloader_pin_memory=torch.cuda.is_available(),
        dataloader_num_workers=4 if torch.cuda.is_available() else 0,
        **kwargs,
    )
    
    trainer = Trainer(
        model=model,
        args=training_args,
        train_dataset=dataset,
    )
    
    print(f"[ELS] ✅ VLM Trainer configured (max_steps={max_steps})")
    return trainer


def run_training(trainer: Any, resume_from_checkpoint: Optional[str] = None) -> Any:
    """
    Execute VLM training.
    
    Args:
        trainer: Configured Trainer
        resume_from_checkpoint: Path to checkpoint to resume from
        
    Returns:
        Training result
    """
    print("[ELS] 🚀 Starting VLM Training...")
    
    result = trainer.train(resume_from_checkpoint=resume_from_checkpoint)
    
    print("[ELS] ✅ VLM Training Complete!")
    
    return result
