"""
ELS Reinforcement Learning Module
Fine-tuning LLMs with RLHF, DPO, PPO and reward models.
"""

import torch
from typing import Optional, List, Dict, Any, Tuple, Union, Callable
from dataclasses import dataclass


@dataclass
class RLConfig:
    """Configuration for reinforcement learning training"""
    algorithm: str = "dpo"  # dpo, ppo, orpo, kto
    beta: float = 0.1  # DPO beta parameter
    learning_rate: float = 5e-7
    batch_size: int = 4
    gradient_accumulation_steps: int = 4
    max_steps: int = 1000
    max_length: int = 512
    max_prompt_length: int = 256


def load_reward_model(
    model_name: str,
    load_in_4bit: bool = True,
    device_map: str = "auto"
) -> Tuple[Any, Any]:
    """
    Load a reward model for RLHF training.
    
    Args:
        model_name: HuggingFace model ID for reward model
        load_in_4bit: Use 4-bit quantization
        device_map: Device mapping
    
    Returns:
        Tuple of (reward_model, tokenizer)
    
    Example:
        >>> reward_model, tokenizer = els.rl.load_reward_model("OpenAssistant/reward-model-deberta-v3-large-v2")
    """
    from transformers import AutoModelForSequenceClassification, AutoTokenizer
    
    try:
        from transformers import BitsAndBytesConfig
        
        bnb_config = BitsAndBytesConfig(
            load_in_4bit=load_in_4bit,
            bnb_4bit_compute_dtype=torch.float16,
            bnb_4bit_quant_type="nf4"
        ) if load_in_4bit else None
    except ImportError:
        bnb_config = None
    
    model = AutoModelForSequenceClassification.from_pretrained(
        model_name,
        quantization_config=bnb_config,
        device_map=device_map,
        torch_dtype=torch.float16
    )
    
    tokenizer = AutoTokenizer.from_pretrained(model_name)
    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token
    
    print(f"[ELS-RL] ✅ Reward model loaded: {model_name}")
    return model, tokenizer


def prepare_preference_dataset(
    path: str,
    format: str = "auto"
) -> Any:
    """
    Prepare dataset for preference learning (DPO, RLHF).
    
    Args:
        path: Path to dataset (local file or HuggingFace)
        format: Dataset format (auto, dpo, rlhf, anthropic)
    
    Returns:
        Processed dataset
    
    Supported formats:
        - dpo: {"prompt": str, "chosen": str, "rejected": str}
        - anthropic: {"chosen": str, "rejected": str}
        - rlhf: {"query": str, "response_j": str, "response_k": str}
    
    Example:
        >>> dataset = els.rl.prepare_preference_dataset("Anthropic/hh-rlhf")
    """
    from datasets import load_dataset
    
    # Load dataset
    if path.endswith(('.json', '.jsonl')):
        dataset = load_dataset('json', data_files=path)['train']
    elif path.endswith('.parquet'):
        dataset = load_dataset('parquet', data_files=path)['train']
    else:
        dataset = load_dataset(path, split="train")
    
    # Auto-detect format
    columns = dataset.column_names
    
    if format == "auto":
        if "chosen" in columns and "rejected" in columns:
            format = "dpo"
        elif "response_j" in columns and "response_k" in columns:
            format = "rlhf"
    
    # Convert to DPO format if needed
    if format == "rlhf":
        def convert_rlhf(example):
            return {
                "prompt": example.get("query", ""),
                "chosen": example.get("response_j", ""),
                "rejected": example.get("response_k", "")
            }
        dataset = dataset.map(convert_rlhf)
    
    print(f"[ELS-RL] ✅ Preference dataset loaded: {len(dataset)} examples")
    return dataset


def setup_dpo_trainer(
    model: Any,
    ref_model: Any,
    tokenizer: Any,
    dataset: Any,
    config: Optional[RLConfig] = None,
    **kwargs
) -> Any:
    """
    Setup DPO (Direct Preference Optimization) trainer.
    
    Args:
        model: Model to train
        ref_model: Reference model (frozen)
        tokenizer: Tokenizer
        dataset: Preference dataset
        config: RL configuration
    
    Returns:
        DPOTrainer instance
    
    Example:
        >>> trainer = els.rl.setup_dpo_trainer(model, ref_model, tokenizer, dataset)
        >>> trainer.train()
    """
    from trl import DPOTrainer, DPOConfig
    
    if config is None:
        config = RLConfig()
    
    training_config = DPOConfig(
        output_dir="./dpo_output",
        beta=config.beta,
        learning_rate=config.learning_rate,
        per_device_train_batch_size=config.batch_size,
        gradient_accumulation_steps=config.gradient_accumulation_steps,
        max_steps=config.max_steps,
        max_length=config.max_length,
        max_prompt_length=config.max_prompt_length,
        remove_unused_columns=False,
        **kwargs
    )
    
    trainer = DPOTrainer(
        model=model,
        ref_model=ref_model,
        args=training_config,
        train_dataset=dataset,
        tokenizer=tokenizer
    )
    
    print(f"[ELS-RL] ✅ DPO Trainer configured (beta={config.beta})")
    return trainer


def setup_ppo_trainer(
    model: Any,
    tokenizer: Any,
    reward_model: Any,
    dataset: Any,
    config: Optional[RLConfig] = None,
    **kwargs
) -> Any:
    """
    Setup PPO (Proximal Policy Optimization) trainer for RLHF.
    
    Args:
        model: Model to train (policy)
        tokenizer: Tokenizer
        reward_model: Reward model for scoring
        dataset: Query dataset
        config: RL configuration
    
    Returns:
        PPOTrainer instance
    
    Example:
        >>> trainer = els.rl.setup_ppo_trainer(model, tokenizer, reward_model, dataset)
    """
    from trl import PPOTrainer, PPOConfig
    
    if config is None:
        config = RLConfig(algorithm="ppo")
    
    ppo_config = PPOConfig(
        model_name="ppo_model",
        learning_rate=config.learning_rate,
        batch_size=config.batch_size,
        mini_batch_size=config.batch_size // 2,
        gradient_accumulation_steps=config.gradient_accumulation_steps,
        **kwargs
    )
    
    trainer = PPOTrainer(
        config=ppo_config,
        model=model,
        ref_model=None,  # Will be created automatically
        tokenizer=tokenizer,
        dataset=dataset
    )
    
    print(f"[ELS-RL] ✅ PPO Trainer configured")
    return trainer


def setup_orpo_trainer(
    model: Any,
    tokenizer: Any,
    dataset: Any,
    config: Optional[RLConfig] = None,
    **kwargs
) -> Any:
    """
    Setup ORPO (Odds Ratio Preference Optimization) trainer.
    ORPO doesn't require a reference model, making it more efficient.
    
    Args:
        model: Model to train
        tokenizer: Tokenizer
        dataset: Preference dataset
        config: RL configuration
    
    Returns:
        ORPOTrainer instance
    """
    from trl import ORPOTrainer, ORPOConfig
    
    if config is None:
        config = RLConfig(algorithm="orpo")
    
    orpo_config = ORPOConfig(
        output_dir="./orpo_output",
        learning_rate=config.learning_rate,
        per_device_train_batch_size=config.batch_size,
        gradient_accumulation_steps=config.gradient_accumulation_steps,
        max_steps=config.max_steps,
        **kwargs
    )
    
    trainer = ORPOTrainer(
        model=model,
        args=orpo_config,
        train_dataset=dataset,
        tokenizer=tokenizer
    )
    
    print(f"[ELS-RL] ✅ ORPO Trainer configured (no reference model needed)")
    return trainer


def setup_kto_trainer(
    model: Any,
    tokenizer: Any,
    dataset: Any,
    config: Optional[RLConfig] = None,
    **kwargs
) -> Any:
    """
    Setup KTO (Kahneman-Tversky Optimization) trainer.
    KTO uses binary (good/bad) labels instead of preference pairs,
    making it simpler than DPO — no reference model needed.

    Args:
        model: Model to train
        tokenizer: Tokenizer
        dataset: Binary feedback dataset with columns:
                 {"prompt": str, "completion": str, "label": bool}
                 where label=True means desirable
        config: RL configuration

    Returns:
        KTOTrainer instance

    Example:
        >>> trainer = els.rl.setup_kto_trainer(model, tokenizer, dataset)
        >>> trainer.train()
    """
    from trl import KTOTrainer, KTOConfig

    if config is None:
        config = RLConfig(algorithm="kto")

    kto_config = KTOConfig(
        output_dir="./kto_output",
        learning_rate=config.learning_rate,
        per_device_train_batch_size=config.batch_size,
        gradient_accumulation_steps=config.gradient_accumulation_steps,
        max_steps=config.max_steps,
        max_length=config.max_length,
        max_prompt_length=config.max_prompt_length,
        beta=config.beta,
        **kwargs
    )

    trainer = KTOTrainer(
        model=model,
        args=kto_config,
        train_dataset=dataset,
        tokenizer=tokenizer
    )

    print(f"[ELS-RL] ✅ KTO Trainer configured (beta={config.beta}, binary labels)")
    return trainer


def run_rl_training(trainer: Any, resume_from_checkpoint: Optional[str] = None) -> Any:
    """
    Execute RL training.
    
    Args:
        trainer: Configured RL trainer (DPO, PPO, ORPO)
        resume_from_checkpoint: Optional checkpoint path
    
    Returns:
        Training results
    """
    print("[ELS-RL] 🚀 Starting RL Training...")
    
    result = trainer.train(resume_from_checkpoint=resume_from_checkpoint)
    
    print("[ELS-RL] ✅ RL Training Complete!")
    return result


def create_reward_pipeline(
    reward_model: Any,
    tokenizer: Any
) -> Callable:
    """
    Create a reward scoring pipeline.
    
    Args:
        reward_model: Loaded reward model
        tokenizer: Tokenizer
    
    Returns:
        Function that scores text
    
    Example:
        >>> score_fn = els.rl.create_reward_pipeline(reward_model, tokenizer)
        >>> score = score_fn("This is a helpful response")
        >>> print(f"Reward score: {score}")
    """
    from transformers import pipeline
    
    reward_pipe = pipeline(
        "text-classification",
        model=reward_model,
        tokenizer=tokenizer,
        device_map="auto"
    )
    
    def score_text(text: str) -> float:
        result = reward_pipe(text)
        return result[0]['score']
    
    return score_text


# Export
__all__ = [
    'RLConfig',
    'load_reward_model',
    'prepare_preference_dataset',
    'setup_dpo_trainer',
    'setup_ppo_trainer',
    'setup_orpo_trainer',
    'setup_kto_trainer',
    'run_rl_training',
    'create_reward_pipeline'
]
