# ELS - Elysium Learning SDK

> **Train ANY AI Model with One Library** - LLMs, Vision, Audio, Reinforcement Learning, Classification

![Python](https://img.shields.io/badge/Python-3.8+-blue)
![PyTorch](https://img.shields.io/badge/PyTorch-2.0+-orange)
![License](https://img.shields.io/badge/License-MIT-green)

---

## 🚀 Overview

**ELS** (Elysium Learning SDK) is a universal AI training library that provides a simple, consistent API for fine-tuning **any type of AI model**. Think of it as an open-source alternative to AWS SageMaker, but focused on fine-tuning.

### Supported Model Types

| Type | Module | Examples |
|------|--------|----------|
| 🤖 **LLMs** | `els.llm` | Llama, Mistral, GPT, Phi, Qwen, Gemma |
| 👁️ **Vision-Language** | `els.vision` | LLaVA, CLIP, Qwen-VL |
| 🎵 **Audio** | `els.audio` | Whisper (ASR), SpeechT5 (TTS), Wav2Vec2 |
| 🎯 **Classification** | `els.classification` | BERT, RoBERTa, NER models |
| 🎮 **Reinforcement Learning** | `els.rl` | DPO, PPO, ORPO, RLHF |

---

## 📦 Installation

```bash
# Core dependencies
pip install torch transformers datasets accelerate

# For LoRA/PEFT training
pip install peft trl bitsandbytes

# For audio models
pip install librosa soundfile

# For reinforcement learning
pip install trl

# Optional: Optimized training
pip install unsloth
```

---

## 🎯 Quick Start Guides

### 1️⃣ Fine-tune an LLM (5 lines of code)

```python
import els

# Load model with auto-detection
model, tokenizer = els.llm.load_model_custom("mistralai/Mistral-7B-Instruct-v0.2")

# Add LoRA adapters (auto-detects optimal config)
model = els.llm.add_lora_custom(model, model_name="mistralai/Mistral-7B-Instruct-v0.2")

# Load YOUR dataset
dataset = els.data.prepare_text_dataset("./my_data.json", format="alpaca")

# Train!
trainer = els.llm.setup_trainer(model, tokenizer, dataset, max_steps=500)
els.llm.run_training(trainer)
```

### 2️⃣ Fine-tune Whisper for Speech Recognition

```python
import els

# Load Whisper
model, processor, fe = els.audio.load_whisper("openai/whisper-small", language="pt")

# Prepare ASR dataset
dataset = els.audio.prepare_asr_dataset(
    "./my_audio_folder",
    audio_column="audio",
    text_column="transcription",
    processor=processor
)

# Train!
trainer = els.audio.setup_whisper_trainer(model, processor, dataset)
els.audio.run_audio_training(trainer)

# Transcribe new audio
text = els.audio.transcribe(model, processor, "audio.mp3")
print(text)
```

### 3️⃣ Train a Text Classifier

```python
import els

# Load classifier
model, tokenizer = els.classification.load_classifier(
    "bert-base-uncased",
    num_labels=3,
    id2label={0: "negative", 1: "neutral", 2: "positive"}
)

# Prepare dataset
dataset = els.classification.prepare_classification_dataset(
    "./reviews.csv",
    text_column="review",
    label_column="sentiment",
    tokenizer=tokenizer
)

# Train!
trainer = els.classification.setup_classification_trainer(model, tokenizer, dataset)
els.classification.run_classification_training(trainer)

# Predict
predictions = els.classification.predict(model, tokenizer, ["Great product!", "Terrible service"])
print(predictions)  # ['positive', 'negative']
```

### 4️⃣ RLHF with DPO (Align with Human Preferences)

```python
import els

# Load base model
model, tokenizer = els.llm.load_model_custom("mistralai/Mistral-7B-v0.1")
model = els.llm.add_lora_custom(model, model_name="mistralai/Mistral-7B-v0.1")

# Reference model (frozen copy)
ref_model, _ = els.llm.load_model_custom("mistralai/Mistral-7B-v0.1")

# Load preference data (chosen vs rejected responses)
dataset = els.rl.prepare_preference_dataset("Anthropic/hh-rlhf")

# Setup DPO trainer
trainer = els.rl.setup_dpo_trainer(
    model=model,
    ref_model=ref_model,
    tokenizer=tokenizer,
    dataset=dataset,
    config=els.rl.RLConfig(beta=0.1, max_steps=500)
)

# Train!
els.rl.run_rl_training(trainer)
```

### 5️⃣ Fine-tune a Vision-Language Model

```python
import els

# Load VLM
model, processor = els.vision.load_model("llava-hf/llava-v1.6-mistral-7b-hf")

# Add LoRA
model = els.vision.add_lora_adapters(model, r=16, alpha=32)

# Prepare dataset
dataset = els.data.prepare_vision_dataset("./images/", "./metadata.json")

# Train!
trainer = els.vision.setup_trainer(model, processor, dataset, max_steps=100)
els.vision.run_training(trainer)
```

---

## 📁 Dataset Formats

### LLM Training (Instruction Following)

**Alpaca Format** (`format="alpaca"`):
```json
[
  {
    "instruction": "Translate to English",
    "input": "Olá, como vai?",
    "output": "Hello, how are you?"
  }
]
```

**ShareGPT Format** (`format="sharegpt"`):
```json
[
  {
    "conversations": [
      {"from": "human", "value": "What is Python?"},
      {"from": "gpt", "value": "Python is a programming language..."}
    ]
  }
]
```

**Raw Text** (`format="raw"`):
```json
[
  {"text": "Your training text here..."},
  {"text": "Another training sample..."}
]
```

### Classification Training

**CSV Format**:
```csv
text,label
"Great product!",positive
"Terrible service",negative
```

**JSON Format**:
```json
[
  {"text": "Great product!", "label": "positive"},
  {"text": "Terrible service", "label": "negative"}
]
```

### NER Training

```json
[
  {
    "tokens": ["John", "works", "at", "Google"],
    "ner_tags": ["B-PER", "O", "O", "B-ORG"]
  }
]
```

### Audio Training (ASR)

**Folder Structure**:
```
my_audio_folder/
├── audio_001.wav
├── audio_002.wav
└── metadata.csv  # columns: file_name, transcription
```

### Preference/RLHF Training

```json
[
  {
    "prompt": "How do I cook pasta?",
    "chosen": "Boil water, add pasta, cook for 10 minutes...",
    "rejected": "I don't know, figure it out yourself."
  }
]
```

---

## ⚙️ Advanced Features

### Auto-Detection of Model Config

```python
# ELS automatically detects model family and applies optimal config
model, tokenizer = els.llm.load_model_custom("meta-llama/Llama-2-7b-hf")
# [ELS] 🔍 Auto-detected model family: llama

# Uses optimal LoRA settings for Llama
model = els.llm.add_lora_custom(model, model_name="meta-llama/Llama-2-7b-hf")
# r=16, alpha=32, target_modules=[q,k,v,o,gate,up,down]
```

### Auto-Tune Hyperparameters

```python
# Get recommended config based on your hardware
params = els.llm.auto_tune_hyperparameters(
    model_name="mistralai/Mistral-7B-v0.1",
    dataset_size=10000,
    available_vram_gb=12.0,  # Your GPU VRAM
    task_type="instruction_following"
)

print(params)
# {
#     'batch_size': 2,
#     'gradient_accumulation_steps': 8,
#     'lora_r': 16,
#     'lora_alpha': 32,
#     'learning_rate': 2e-4,
#     'load_in_4bit': True  # Recommended for 12GB VRAM
# }

# Use the recommended params
model = els.llm.add_lora_custom(model, **params)
```

### Custom Training Loop

```python
def my_batch_callback(batch_idx, loss):
    if batch_idx % 10 == 0:
        print(f"Batch {batch_idx}: loss = {loss:.4f}")
        # Save checkpoint, log to wandb, etc.

stats = els.llm.run_custom_training_loop(
    model=model,
    tokenizer=tokenizer,
    dataset=dataset,
    num_epochs=3,
    batch_size=4,
    callback_on_batch=my_batch_callback
)

print(stats['epoch_losses'])  # [2.1, 1.5, 1.2]
```

### Custom Callbacks

```python
# Create callback with helper
callback = els.llm.create_custom_callback(
    on_epoch_end=lambda args, state, control, **kwargs: print(f"Epoch {state.epoch} done!"),
    on_train_end=lambda args, state, control, **kwargs: model.save_pretrained("./final_model")
)

trainer = els.llm.setup_custom_trainer(
    model, tokenizer, dataset,
    custom_callbacks=[callback]
)
```

### Register Custom Models

```python
from els.models import register_custom_model

# Register your proprietary model architecture
register_custom_model(
    model_key='my_company_llm',
    family='causal_lm',
    target_modules=['custom_q', 'custom_k', 'custom_v'],
    optimal_lora_r=24,
    optimal_lora_alpha=48,
    max_seq_length=8192
)

# Now auto-detection works with your model
model, tokenizer = els.llm.load_model_custom("path/to/my_company_llm")
```

---

## 🔧 Distributed Training (Elysium Platform)

ELS integrates seamlessly with the Elysium distributed compute platform:

```python
import elysium_sdk as elysium

# Submit training job to distributed workers
elysium.launch(
    model_id="mistralai/Mistral-7B-v0.1",
    dataset="tatsu-lab/alpaca",
    hyperparameters={
        "max_steps": 1000,
        "learning_rate": 2e-4,
        "mode": "work_stealing"  # Dynamic task distribution
    },
    compute="gpu"  # Request GPU workers
)
```

---

## 📊 Supported Model Registry

### LLMs (`els.llm`)

| Model Family | Target Modules | LoRA R | Max Seq |
|--------------|---------------|--------|---------|
| Llama | q,k,v,o,gate,up,down | 16 | 4096 |
| Mistral | q,k,v,o,gate,up,down | 16 | 8192 |
| Phi | q,k,v,dense | 8 | 2048 |
| GPT | c_attn,c_proj,c_fc | 8 | 2048 |
| Gemma | q,k,v,o,gate,up,down | 16 | 8192 |
| Qwen | c_attn,c_proj,w1,w2 | 16 | 8192 |
| CodeLlama | q,k,v,o,gate,up,down | 16 | 16384 |
| StarCoder | c_attn,c_proj,c_fc | 16 | 8192 |

### VLMs (`els.vision`)

| Model | Supported | Notes |
|-------|-----------|-------|
| LLaVA | ✅ | Full support with vision projector |
| CLIP | ✅ | Image-text matching |
| Qwen-VL | ✅ | Multimodal |

### Audio (`els.audio`)

| Model | Task | Supported |
|-------|------|-----------|
| Whisper | ASR (Speech-to-Text) | ✅ |
| SpeechT5 | TTS (Text-to-Speech) | ✅ |
| Wav2Vec2 | Audio Classification | ✅ |

### RL (`els.rl`)

| Algorithm | Description | Supported |
|-----------|-------------|-----------|
| DPO | Direct Preference Optimization | ✅ |
| PPO | Proximal Policy Optimization | ✅ |
| ORPO | Odds Ratio Preference Optimization | ✅ |
| KTO | Kahneman-Tversky Optimization | 🔜 |

---

## 📈 VRAM Requirements

```python
# Estimate VRAM before training
from els.utils import estimate_vram

vram = estimate_vram(
    model_name="mistralai/Mistral-7B-v0.1",
    batch_size=2,
    sequence_length=2048,
    load_in_4bit=True
)

print(f"Estimated VRAM: {vram['total_gb']:.1f} GB")
# Estimated VRAM: 8.5 GB
```

| Model Size | Full Precision | 8-bit | 4-bit |
|------------|---------------|-------|-------|
| 7B | 28 GB | 14 GB | 8 GB |
| 13B | 52 GB | 26 GB | 14 GB |
| 70B | 280 GB | 140 GB | 48 GB |

---

## 🔒 Saving & Exporting Models

```python
from els.utils import save_inference_ready

# Save merged model (LoRA + base)
save_inference_ready(
    model=model,
    output_path="./my_trained_model",
    tokenizer=tokenizer,
    push_to_hub=True,  # Optional: upload to HuggingFace
    hub_model_id="username/my-model"
)
```

---

## 🤝 Contributing

```bash
git clone https://github.com/elysium-network/els
cd els
pip install -e ".[dev]"
pytest tests/
```

---

## 📄 License

MIT License - See [LICENSE](LICENSE) for details.

---

## 🙋 FAQ

**Q: Can I use my own dataset?**  
A: Yes! ELS supports JSON, JSONL, CSV, Parquet, and HuggingFace datasets.

**Q: Do I need a GPU?**  
A: Recommended, but CPU training is possible for smaller models.

**Q: Can I train on multiple GPUs?**  
A: Yes, use `accelerate launch` or the Elysium distributed platform.

**Q: What's the difference from SageMaker?**  
A: ELS is open-source, focused on fine-tuning, and works on any hardware.

---

## 📞 Support

- **Documentation**: [docs.elysium-network.io](https://docs.elysium-network.io)
- **Discord**: [discord.gg/elysium](https://discord.gg/elysium)
- **Issues**: [GitHub Issues](https://github.com/elysium-network/els/issues)

---

Made with ❤️ by the Elysium Team
