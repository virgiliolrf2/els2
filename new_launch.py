"""
ELS Distributed Training Job Submission
Submits a fine-tuning job to the Elysium Master for distributed execution by Workers.
"""

from elysium_sdk import launch

print("🚀 Submitting ELS Fine-Tuning Job to Elysium Master...")

# Submit to Master - Workers will execute using the els library
launch(
    # Model Configuration
    model_id="TinyLlama/TinyLlama-1.1B-Chat-v1.0",  # or "unsloth/llama-3-8b-bnb-4bit"
    
    # Dataset (HuggingFace Hub)
    dataset="wikitext",
    
    # Training Hyperparameters
    hyperparameters={
        "dataset_config": "wikitext-2-raw-v1",  # Dataset config passed here
        "epochs": 1,
        "batch_size": 2,
        "max_steps": 50,
        "learning_rate": 2e-4,
        "lora_r": 16,
        "lora_alpha": 32,
        "mode": "work_stealing",
        "region": "GLOBAL",
    },
    
    # Compute Target
    compute="gpu",  # Prefer GPU workers
    
    # Execution
    wait=True  # Wait for completion
)

print("✅ Job submitted to Master. Workers will process the training.")
