"""
ELS Model Registry and Configuration
Provides automatic model detection and customizable configurations.
"""

from typing import Dict, List, Optional, Any
from dataclasses import dataclass, field


@dataclass
class ModelConfig:
    """Configuration for a specific model architecture"""
    family: str  # causal_lm, seq2seq, masked_lm, vision_lm
    target_modules: List[str]
    optimal_lora_r: int = 16
    optimal_lora_alpha: int = 32
    supports_4bit: bool = True
    supports_8bit: bool = True
    recommended_dtype: str = 'float16'
    max_seq_length: int = 2048
    special_tokens: Dict[str, str] = field(default_factory=dict)
    custom_config: Dict[str, Any] = field(default_factory=dict)


# ==================== MODEL REGISTRY ====================

MODEL_REGISTRY: Dict[str, ModelConfig] = {
    # LLAMA Family
    'llama': ModelConfig(
        family='causal_lm',
        target_modules=['q_proj', 'k_proj', 'v_proj', 'o_proj', 'gate_proj', 'up_proj', 'down_proj'],
        optimal_lora_r=16,
        optimal_lora_alpha=32,
        max_seq_length=4096,
    ),
    
    # Mistral Family
    'mistral': ModelConfig(
        family='causal_lm',
        target_modules=['q_proj', 'k_proj', 'v_proj', 'o_proj', 'gate_proj', 'up_proj', 'down_proj'],
        optimal_lora_r=16,
        optimal_lora_alpha=32,
        max_seq_length=8192,
    ),
    
    # Phi Family
    'phi': ModelConfig(
        family='causal_lm',
        target_modules=['q_proj', 'k_proj', 'v_proj', 'dense'],
        optimal_lora_r=8,
        optimal_lora_alpha=16,
        max_seq_length=2048,
    ),
    
    # GPT Family
    'gpt': ModelConfig(
        family='causal_lm',
        target_modules=['c_attn', 'c_proj', 'c_fc'],
        optimal_lora_r=8,
        optimal_lora_alpha=16,
        max_seq_length=2048,
    ),
    
    # BERT Family
    'bert': ModelConfig(
        family='masked_lm',
        target_modules=['query', 'key', 'value'],
        optimal_lora_r=8,
        optimal_lora_alpha=16,
        supports_4bit=False,
        max_seq_length=512,
    ),
    
    # RoBERTa
    'roberta': ModelConfig(
        family='masked_lm',
        target_modules=['query', 'key', 'value'],
        optimal_lora_r=8,
        optimal_lora_alpha=16,
        supports_4bit=False,
        max_seq_length=512,
    ),
    
    # T5 Family
    't5': ModelConfig(
        family='seq2seq',
        target_modules=['q', 'v', 'k', 'o', 'wi_0', 'wi_1', 'wo'],
        optimal_lora_r=16,
        optimal_lora_alpha=32,
        max_seq_length=512,
    ),
    
    # Gemma
    'gemma': ModelConfig(
        family='causal_lm',
        target_modules=['q_proj', 'k_proj', 'v_proj', 'o_proj', 'gate_proj', 'up_proj', 'down_proj'],
        optimal_lora_r=16,
        optimal_lora_alpha=32,
        max_seq_length=8192,
    ),
    
    # Qwen
    'qwen': ModelConfig(
        family='causal_lm',
        target_modules=['c_attn', 'c_proj', 'w1', 'w2'],
        optimal_lora_r=16,
        optimal_lora_alpha=32,
        max_seq_length=8192,
    ),
    
    # Vision-Language Models
    'llava': ModelConfig(
        family='vision_lm',
        target_modules=['q_proj', 'k_proj', 'v_proj', 'o_proj', 'gate_proj', 'up_proj', 'down_proj'],
        optimal_lora_r=16,
        optimal_lora_alpha=32,
        max_seq_length=4096,
        custom_config={'vision_tower': True}
    ),
    
    'clip': ModelConfig(
        family='vision_lm',
        target_modules=['q_proj', 'k_proj', 'v_proj', 'out_proj'],
        optimal_lora_r=8,
        optimal_lora_alpha=16,
        supports_4bit=False,
        max_seq_length=77,
    ),
    
    # Code Models
    'codellama': ModelConfig(
        family='causal_lm',
        target_modules=['q_proj', 'k_proj', 'v_proj', 'o_proj', 'gate_proj', 'up_proj', 'down_proj'],
        optimal_lora_r=16,
        optimal_lora_alpha=32,
        max_seq_length=16384,
    ),
    
    'starcoder': ModelConfig(
        family='causal_lm',
        target_modules=['c_attn', 'c_proj', 'c_fc'],
        optimal_lora_r=16,
        optimal_lora_alpha=32,
        max_seq_length=8192,
    ),
}


# ==================== AUTO-DETECTION ====================

def detect_model_family(model_name: str) -> str:
    """
    Automatically detect model family from model name.
    
    Args:
        model_name: HuggingFace model identifier
    
    Returns:
        Model family key
    
    Example:
        >>> detect_model_family("meta-llama/Llama-2-7b-hf")
        'llama'
    """
    model_name_lower = model_name.lower()
    
    # Check each registered model
    for key in MODEL_REGISTRY.keys():
        if key in model_name_lower:
            return key
    
    # Default fallback
    return 'llama'


def get_model_config(model_name: str, custom_config: Optional[Dict] = None) -> ModelConfig:
    """
    Get model configuration with optional customization.
    
    Args:
        model_name: HuggingFace model identifier or family key
        custom_config: Custom configuration overrides
    
    Returns:
        ModelConfig instance
    
    Example:
        >>> config = get_model_config("mistral-7b", custom_config={'optimal_lora_r': 32})
        >>> print(config.target_modules)
        ['q_proj', 'k_proj', 'v_proj', 'o_proj', ...]
    """
    # Detect model family
    family_key = detect_model_family(model_name)
    
    # Get base config
    if family_key in MODEL_REGISTRY:
        config = MODEL_REGISTRY[family_key]
    else:
        # Use default config
        config = MODEL_REGISTRY['llama']
    
    # Apply custom overrides
    if custom_config:
        # Create a copy to avoid modifying registry
        import copy
        config = copy.deepcopy(config)
        
        for key, value in custom_config.items():
            if hasattr(config, key):
                setattr(config, key, value)
    
    return config


def register_custom_model(
    model_key: str,
    family: str,
    target_modules: List[str],
    **kwargs
):
    """
    Register a custom model configuration.
    
    Args:
        model_key: Unique identifier for the model
        family: Model family (causal_lm, seq2seq, etc.)
        target_modules: List of module names to apply LoRA
        **kwargs: Additional configuration parameters
    
    Example:
        >>> register_custom_model(
        ...     'my_custom_model',
        ...     family='causal_lm',
        ...     target_modules=['attention.q', 'attention.k'],
        ...     optimal_lora_r=32
        ... )
    """
    config = ModelConfig(
        family=family,
        target_modules=target_modules,
        **kwargs
    )
    
    MODEL_REGISTRY[model_key] = config


# ==================== TARGET MODULE HELPERS ====================

def find_all_linear_layers(model, exclude_keywords=None):
    """
    Automatically find all linear layers in a model.
    Useful for applying LoRA to all possible layers.
    
    Args:
        model: PyTorch model
        exclude_keywords: List of keywords to exclude
    
    Returns:
        List of module names
    
    Example:
        >>> model = AutoModel.from_pretrained("mistral-7b")
        >>> layers = find_all_linear_layers(model, exclude_keywords=['lm_head'])
        >>> print(layers)
        ['q_proj', 'k_proj', 'v_proj', ...]
    """
    import torch.nn as nn
    
    if exclude_keywords is None:
        exclude_keywords = ['lm_head', 'embed']
    
    linear_layers = set()
    
    for name, module in model.named_modules():
        if isinstance(module, nn.Linear):
            # Extract just the layer type name
            layer_name = name.split('.')[-1]
            
            # Check exclusions
            excluded = any(keyword in name for keyword in exclude_keywords)
            
            if not excluded:
                linear_layers.add(layer_name)
    
    return list(linear_layers)


def get_attention_modules(model_config_dict):
    """
    Extract attention module names from model config.
    
    Args:
        model_config_dict: Model configuration dictionary
    
    Returns:
        List of attention module names
    """
    attention_modules = []
    
    # Common patterns
    patterns = ['q_proj', 'k_proj', 'v_proj', 'o_proj', 'qkv_proj', 
                'query', 'key', 'value', 'c_attn']
    
    for pattern in patterns:
        if pattern in str(model_config_dict):
            attention_modules.append(pattern)
    
    return attention_modules


# ==================== QUANTIZATION HELPERS ====================

def get_quantization_config(bits=4, device_map='auto'):
    """
    Get quantization configuration for BitsAndBytes.
    
    Args:
        bits: 4 or 8
        device_map: Device mapping strategy
    
    Returns:
        BitsAndBytesConfig
    """
    from transformers import BitsAndBytesConfig
    import torch
    
    if bits == 4:
        return BitsAndBytesConfig(
            load_in_4bit=True,
            bnb_4bit_compute_dtype=torch.float16,
            bnb_4bit_use_double_quant=True,
            bnb_4bit_quant_type='nf4'
        )
    elif bits == 8:
        return BitsAndBytesConfig(
            load_in_8bit=True,
            llm_int8_threshold=6.0
        )
    else:
        raise ValueError("bits must be 4 or 8")


# ==================== RECOMMENDED CONFIGS ====================

def get_recommended_config(
    model_name: str,
    task: str = 'instruction_following',
    vram_gb: Optional[float] = None
):
    """
    Get recommended configuration based on task and available VRAM.
    
    Args:
        model_name: HuggingFace model identifier
        task: Task type (instruction_following, chat, classification, etc.)
        vram_gb: Available VRAM in GB
    
    Returns:
        Dictionary with recommended settings
    
    Example:
        >>> config = get_recommended_config("llama-2-7b", task='chat', vram_gb=12)
        >>> print(config)
        {'lora_r': 16, 'load_in_4bit': True, 'batch_size': 4, ...}
    """
    base_config = get_model_config(model_name)
    
    recommendations = {
        'lora_r': base_config.optimal_lora_r,
        'lora_alpha': base_config.optimal_lora_alpha,
        'target_modules': base_config.target_modules,
        'max_seq_length': base_config.max_seq_length,
    }
    
    # Adjust based on VRAM
    if vram_gb is not None:
        if vram_gb < 8:
            recommendations['load_in_4bit'] = True
            recommendations['batch_size'] = 1
            recommendations['gradient_accumulation_steps'] = 8
        elif vram_gb < 16:
            recommendations['load_in_4bit'] = True
            recommendations['batch_size'] = 2
            recommendations['gradient_accumulation_steps'] = 4
        elif vram_gb < 24:
            recommendations['load_in_8bit'] = True
            recommendations['batch_size'] = 4
            recommendations['gradient_accumulation_steps'] = 2
        else:
            recommendations['load_in_4bit'] = False
            recommendations['batch_size'] = 8
            recommendations['gradient_accumulation_steps'] = 1
    
    # Task-specific adjustments
    if task == 'instruction_following':
        recommendations['learning_rate'] = 2e-4
        recommendations['warmup_steps'] = 100
    elif task == 'chat':
        recommendations['learning_rate'] = 1e-4
        recommendations['warmup_steps'] = 50
    elif task == 'classification':
        recommendations['learning_rate'] = 3e-4
        recommendations['lora_r'] = 8  # Less params needed
    
    return recommendations


# ==================== EXPORT ====================

__all__ = [
    'ModelConfig',
    'MODEL_REGISTRY',
    'detect_model_family',
    'get_model_config',
    'register_custom_model',
    'find_all_linear_layers',
    'get_attention_modules',
    'get_quantization_config',
    'get_recommended_config',
]
