#!/usr/bin/env python3
"""
ELS CLI - Command Line Interface for Elysium Learning SDK
Train any AI model from the terminal.

Usage:
    els train llm --model mistral-7b --dataset ./data.json
    els train audio --model whisper-small --dataset ./audios/
    els train classifier --model bert-base --dataset ./data.csv
    els info mistral-7b
    els list-models
"""

import argparse
import sys
import os
import json
import math
import hashlib
import time
import uuid
from pathlib import Path

# Add parent directory to path for local development
sys.path.insert(0, str(Path(__file__).parent.parent))


def main():
    parser = argparse.ArgumentParser(
        prog='els',
        description='🚀 ELS - Train any AI model from the command line',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  els train llm --model mistral-7b --dataset ./data.json
  els train audio --model whisper-small --dataset ./audios/ --language pt
  els train classifier --model bert-base --dataset ./reviews.csv
  els evaluate --model ./my_model --benchmark mmlu
  els export --model ./my_model --format gguf
  els list-models
  els info llama-7b

Documentation: https://docs.elysium-network.io
        """
    )
    
    subparsers = parser.add_subparsers(dest='command', help='Available commands')
    
    # ==================== TRAIN COMMAND ====================
    train_parser = subparsers.add_parser('train', help='Train a model')
    train_subparsers = train_parser.add_subparsers(dest='model_type', help='Model type')
    
    # Train LLM
    train_llm = train_subparsers.add_parser('llm', help='Train a Large Language Model')
    train_llm.add_argument('--model', '-m', required=True, help='Model name or HuggingFace ID')
    train_llm.add_argument('--dataset', '-d', required=True, help='Path to dataset (JSON, JSONL, CSV)')
    train_llm.add_argument('--output', '-o', default='./output', help='Output directory')
    train_llm.add_argument('--format', '-f', default='auto', choices=['auto', 'alpaca', 'sharegpt', 'raw'], help='Dataset format')
    train_llm.add_argument('--max-steps', type=int, default=500, help='Maximum training steps')
    train_llm.add_argument('--batch-size', type=int, default=2, help='Batch size')
    train_llm.add_argument('--learning-rate', type=float, default=2e-4, help='Learning rate')
    train_llm.add_argument('--lora-r', type=int, default=16, help='LoRA rank')
    train_llm.add_argument('--lora-alpha', type=int, default=32, help='LoRA alpha')
    train_llm.add_argument('--4bit', dest='load_4bit', action='store_true', help='Load in 4-bit quantization')
    train_llm.add_argument('--resume', help='Resume from checkpoint')
    train_llm.add_argument('--dry-run', action='store_true', help='Validate config without loading model or training')
    train_llm.add_argument('--validate-dataset', action='store_true', help='Check dataset format and contents before training')
    
    # Train Audio
    train_audio = train_subparsers.add_parser('audio', help='Train audio models (Whisper, TTS)')
    train_audio.add_argument('--model', '-m', required=True, help='Model name (whisper-small, whisper-large-v3)')
    train_audio.add_argument('--dataset', '-d', required=True, help='Path to audio dataset folder')
    train_audio.add_argument('--output', '-o', default='./output_audio', help='Output directory')
    train_audio.add_argument('--language', '-l', default='en', help='Target language code')
    train_audio.add_argument('--task', default='transcribe', choices=['transcribe', 'translate'], help='Task type')
    train_audio.add_argument('--max-steps', type=int, default=500, help='Maximum training steps')
    train_audio.add_argument('--batch-size', type=int, default=8, help='Batch size')
    
    # Train Classifier
    train_class = train_subparsers.add_parser('classifier', help='Train text classifier or NER')
    train_class.add_argument('--model', '-m', required=True, help='Model name (bert-base, roberta-base)')
    train_class.add_argument('--dataset', '-d', required=True, help='Path to dataset')
    train_class.add_argument('--output', '-o', default='./output_classifier', help='Output directory')
    train_class.add_argument('--labels', help='Comma-separated labels (e.g., positive,negative,neutral)')
    train_class.add_argument('--text-column', default='text', help='Name of text column')
    train_class.add_argument('--label-column', default='label', help='Name of label column')
    train_class.add_argument('--epochs', type=int, default=3, help='Number of epochs')
    train_class.add_argument('--batch-size', type=int, default=16, help='Batch size')
    train_class.add_argument('--task', default='classification', choices=['classification', 'ner', 'multi-label'], help='Task type')
    
    # Train RL
    train_rl = train_subparsers.add_parser('rl', help='Train with RLHF/DPO')
    train_rl.add_argument('--model', '-m', required=True, help='Base model')
    train_rl.add_argument('--dataset', '-d', required=True, help='Preference dataset')
    train_rl.add_argument('--output', '-o', default='./output_rl', help='Output directory')
    train_rl.add_argument('--algorithm', default='dpo', choices=['dpo', 'ppo', 'orpo'], help='RL algorithm')
    train_rl.add_argument('--beta', type=float, default=0.1, help='DPO beta parameter')
    train_rl.add_argument('--max-steps', type=int, default=500, help='Maximum training steps')
    
    # Train Vision
    train_vision = train_subparsers.add_parser('vision', help='Train Vision-Language models')
    train_vision.add_argument('--model', '-m', required=True, help='VLM model (llava, qwen-vl)')
    train_vision.add_argument('--dataset', '-d', required=True, help='Path to image-text dataset')
    train_vision.add_argument('--output', '-o', default='./output_vision', help='Output directory')
    train_vision.add_argument('--max-steps', type=int, default=100, help='Maximum training steps')
    
    # ==================== EVALUATE COMMAND ====================
    eval_parser = subparsers.add_parser('evaluate', help='Evaluate a trained model')
    eval_parser.add_argument('--model', '-m', required=True, help='Path to model')
    eval_parser.add_argument('--dataset', '-d', help='Evaluation dataset')
    eval_parser.add_argument('--benchmark', '-b', help='Benchmark name (mmlu, hellaswag, arc)')
    eval_parser.add_argument('--output', '-o', help='Output file for results')
    
    # ==================== EXPORT COMMAND ====================
    export_parser = subparsers.add_parser('export', help='Export model to different formats')
    export_parser.add_argument('--model', '-m', required=True, help='Path to model')
    export_parser.add_argument('--format', '-f', required=True, choices=['gguf', 'onnx', 'safetensors', 'merged'], help='Export format')
    export_parser.add_argument('--output', '-o', required=True, help='Output path')
    export_parser.add_argument('--quantization', '-q', choices=['q4_k_m', 'q5_k_m', 'q8_0', 'f16'], help='Quantization for GGUF')
    
    # ==================== INFO COMMAND ====================
    info_parser = subparsers.add_parser('info', help='Get information about a model')
    info_parser.add_argument('model', help='Model name')
    
    # ==================== LIST-MODELS COMMAND ====================
    list_parser = subparsers.add_parser('list-models', help='List supported models')
    list_parser.add_argument('--type', '-t', choices=['llm', 'audio', 'vision', 'classification', 'all'], default='all', help='Filter by type')
    
    # ==================== SERVE COMMAND ====================
    serve_parser = subparsers.add_parser('serve', help='Serve model for inference')
    serve_parser.add_argument('--model', '-m', required=True, help='Path to model')
    serve_parser.add_argument('--port', '-p', type=int, default=8000, help='Server port')
    serve_parser.add_argument('--host', default='0.0.0.0', help='Server host')
    
    # Parse arguments
    args = parser.parse_args()
    
    if args.command is None:
        parser.print_help()
        return
    
    # Route to appropriate handler
    if args.command == 'train':
        handle_train(args)
    elif args.command == 'evaluate':
        handle_evaluate(args)
    elif args.command == 'export':
        handle_export(args)
    elif args.command == 'info':
        handle_info(args)
    elif args.command == 'list-models':
        handle_list_models(args)
    elif args.command == 'serve':
        handle_serve(args)


def handle_train(args):
    """Handle train command"""
    print(f"🚀 ELS Training - {args.model_type.upper()}")
    print("=" * 50)
    
    if args.model_type == 'llm':
        train_llm(args)
    elif args.model_type == 'audio':
        train_audio(args)
    elif args.model_type == 'classifier':
        train_classifier(args)
    elif args.model_type == 'rl':
        train_rl(args)
    elif args.model_type == 'vision':
        train_vision(args)
    else:
        print(f"❌ Unknown model type: {args.model_type}")
        print("Available types: llm, audio, classifier, rl, vision")


def _validate_dataset_file(path, format='auto'):
    """Validate dataset file exists and has valid content. Returns (ok, message)."""
    from pathlib import Path
    p = Path(path)

    if not p.exists():
        return False, f"Dataset not found: {path}"

    if p.stat().st_size == 0:
        return False, f"Dataset file is empty: {path}"

    ext = p.suffix.lower()

    try:
        if ext in ('.json', '.jsonl'):
            import json
            with open(p, 'r', encoding='utf-8') as f:
                if ext == '.jsonl':
                    lines = f.readlines()
                    if not lines:
                        return False, "JSONL file has no lines"
                    # Validate first and last line
                    json.loads(lines[0])
                    if len(lines) > 1:
                        json.loads(lines[-1])
                    sample_count = len(lines)
                else:
                    data = json.load(f)
                    if isinstance(data, list):
                        sample_count = len(data)
                        if sample_count == 0:
                            return False, "JSON dataset is an empty list"
                    elif isinstance(data, dict):
                        # Could be HuggingFace format with splits
                        sample_count = sum(len(v) for v in data.values() if isinstance(v, list))
                    else:
                        return False, f"Unexpected JSON root type: {type(data).__name__}"
            return True, f"Valid ({sample_count} samples, {ext})"

        elif ext == '.csv':
            with open(p, 'r', encoding='utf-8') as f:
                header = f.readline()
                if not header.strip():
                    return False, "CSV file has no header"
                first_row = f.readline()
                if not first_row.strip():
                    return False, "CSV file has no data rows"
                # Count lines roughly
                line_count = 2 + sum(1 for _ in f)
            return True, f"Valid (~{line_count-1} rows, CSV)"

        else:
            # Could be a HuggingFace dataset ID
            return True, f"Assuming HuggingFace dataset ID: {path}"

    except json.JSONDecodeError as e:
        return False, f"Invalid JSON: {e}"
    except Exception as e:
        return False, f"Validation error: {e}"


def train_llm(args):
    """Train LLM"""
    from els.config import validate_training_args

    print(f"📦 Model: {args.model}")
    print(f"📁 Dataset: {args.dataset}")
    print(f"📂 Output: {args.output}")
    print(f"⚙️  LoRA r={args.lora_r}, alpha={args.lora_alpha}")
    print(f"🎯 Max steps: {args.max_steps}")
    print()

    # Validate training args early
    try:
        validate_training_args(
            learning_rate=args.learning_rate,
            max_steps=args.max_steps
        )
    except ValueError as e:
        print(f"❌ Invalid training config: {e}")
        return

    # --validate-dataset: check dataset before loading model
    if getattr(args, 'validate_dataset', False) or getattr(args, 'dry_run', False):
        print("🔍 Validating dataset...")
        ok, msg = _validate_dataset_file(args.dataset, args.format)
        if ok:
            print(f"  ✅ {msg}")
        else:
            print(f"  ❌ {msg}")
            return

    # --dry-run: validate config and exit
    if getattr(args, 'dry_run', False):
        print()
        print("✅ Dry run complete - config is valid:")
        print(f"  Model: {args.model}")
        print(f"  Dataset: {args.dataset}")
        print(f"  Learning rate: {args.learning_rate}")
        print(f"  Max steps: {args.max_steps}")
        print(f"  Batch size: {args.batch_size}")
        print(f"  LoRA r={args.lora_r}, alpha={args.lora_alpha}")
        print(f"  4-bit: {args.load_4bit}")
        print(f"  Output: {args.output}")
        return

    import els

    # Load model
    print("🔄 Loading model...")
    model, tokenizer = els.llm.load_model_custom(
        args.model,
        load_in_4bit=args.load_4bit
    )

    # Add LoRA
    print("🔧 Adding LoRA adapters...")
    model = els.llm.add_lora_custom(
        model,
        model_name=args.model,
        r=args.lora_r,
        alpha=args.lora_alpha
    )

    # Load dataset
    print("📚 Loading dataset...")
    dataset = els.data.prepare_text_dataset(
        args.dataset,
        format=args.format
    )

    # Setup trainer
    print("⚙️  Setting up trainer...")
    trainer = els.llm.setup_trainer(
        model=model,
        tokenizer=tokenizer,
        dataset=dataset,
        output_dir=args.output,
        max_steps=args.max_steps,
        per_device_batch_size=args.batch_size,
        learning_rate=args.learning_rate
    )

    # Train
    print("\n🚀 Starting training...")
    result = els.llm.run_training(trainer, resume_from_checkpoint=args.resume)

    # Save
    print(f"\n💾 Saving model to {args.output}...")
    model.save_pretrained(args.output)
    tokenizer.save_pretrained(args.output)

    print("\n✅ Training complete!")
    print(f"📊 Final loss: {result.training_loss:.4f}")


def train_audio(args):
    """Train audio model"""
    import els
    
    print(f"📦 Model: {args.model}")
    print(f"📁 Dataset: {args.dataset}")
    print(f"🌍 Language: {args.language}")
    print(f"📂 Output: {args.output}")
    print()
    
    # Resolve model name
    model_name = args.model
    if not '/' in model_name:
        model_name = f"openai/whisper-{args.model}"
    
    # Load model
    print("🔄 Loading Whisper model...")
    model, processor, fe = els.audio.load_whisper(
        model_name,
        language=args.language,
        task=args.task
    )
    
    # Load dataset
    print("📚 Loading audio dataset...")
    dataset = els.audio.prepare_asr_dataset(
        args.dataset,
        processor=processor
    )
    
    # Setup trainer
    print("⚙️  Setting up trainer...")
    trainer = els.audio.setup_whisper_trainer(
        model=model,
        processor=processor,
        dataset=dataset,
        config=els.audio.AudioConfig(
            max_steps=args.max_steps,
            batch_size=args.batch_size,
            language=args.language
        )
    )
    
    # Train
    print("\n🚀 Starting training...")
    els.audio.run_audio_training(trainer)
    
    print("\n✅ Audio training complete!")


def train_classifier(args):
    """Train text classifier"""
    import els
    
    print(f"📦 Model: {args.model}")
    print(f"📁 Dataset: {args.dataset}")
    print(f"🏷️  Task: {args.task}")
    print(f"📂 Output: {args.output}")
    print()
    
    # Parse labels
    labels = args.labels.split(',') if args.labels else None
    num_labels = len(labels) if labels else 2
    id2label = {i: l for i, l in enumerate(labels)} if labels else None
    
    # Load model
    print("🔄 Loading classifier...")
    if args.task == 'ner':
        model, tokenizer = els.classification.load_ner_model(args.model, labels or ["O", "B-ENT", "I-ENT"])
    else:
        model, tokenizer = els.classification.load_classifier(
            args.model,
            num_labels=num_labels,
            id2label=id2label
        )
    
    # Load dataset
    print("📚 Loading dataset...")
    dataset = els.classification.prepare_classification_dataset(
        args.dataset,
        text_column=args.text_column,
        label_column=args.label_column,
        tokenizer=tokenizer
    )
    
    # Setup trainer
    print("⚙️  Setting up trainer...")
    trainer = els.classification.setup_classification_trainer(
        model=model,
        tokenizer=tokenizer,
        dataset=dataset,
        config=els.classification.ClassificationConfig(
            num_epochs=args.epochs,
            batch_size=args.batch_size
        )
    )
    
    # Train
    print("\n🚀 Starting training...")
    els.classification.run_classification_training(trainer)
    
    print("\n✅ Classification training complete!")


def train_rl(args):
    """Train with RLHF/DPO"""
    import els
    
    print(f"📦 Model: {args.model}")
    print(f"📁 Dataset: {args.dataset}")
    print(f"🎮 Algorithm: {args.algorithm.upper()}")
    print(f"📂 Output: {args.output}")
    print()
    
    # Load model
    print("🔄 Loading model...")
    model, tokenizer = els.llm.load_model_custom(args.model)
    model = els.llm.add_lora_custom(model, model_name=args.model)
    
    # Load reference model for DPO
    ref_model = None
    if args.algorithm == 'dpo':
        print("🔄 Loading reference model...")
        ref_model, _ = els.llm.load_model_custom(args.model)
    
    # Load preference dataset
    print("📚 Loading preference dataset...")
    dataset = els.rl.prepare_preference_dataset(args.dataset)
    
    # Setup trainer
    print("⚙️  Setting up RL trainer...")
    config = els.rl.RLConfig(
        algorithm=args.algorithm,
        beta=args.beta,
        max_steps=args.max_steps
    )
    
    if args.algorithm == 'dpo':
        trainer = els.rl.setup_dpo_trainer(model, ref_model, tokenizer, dataset, config)
    elif args.algorithm == 'ppo':
        trainer = els.rl.setup_ppo_trainer(model, tokenizer, None, dataset, config)
    elif args.algorithm == 'orpo':
        trainer = els.rl.setup_orpo_trainer(model, tokenizer, dataset, config)
    
    # Train
    print("\n🚀 Starting RL training...")
    els.rl.run_rl_training(trainer)
    
    print("\n✅ RL training complete!")


def train_vision(args):
    """Train VLM"""
    import els
    
    print(f"📦 Model: {args.model}")
    print(f"📁 Dataset: {args.dataset}")
    print(f"📂 Output: {args.output}")
    print()
    
    # Load model
    print("🔄 Loading VLM...")
    model, processor = els.vision.load_model(args.model)
    
    # Add LoRA
    print("🔧 Adding LoRA adapters...")
    model = els.vision.add_lora_adapters(model)
    
    # Load dataset
    print("📚 Loading vision dataset...")
    dataset = els.data.prepare_vision_dataset(args.dataset)
    
    # Setup trainer
    print("⚙️  Setting up trainer...")
    trainer = els.vision.setup_trainer(
        model=model,
        processor=processor,
        dataset=dataset,
        output_dir=args.output,
        max_steps=args.max_steps
    )
    
    # Train
    print("\n🚀 Starting VLM training...")
    els.vision.run_training(trainer)
    
    print("\n✅ VLM training complete!")


def _detect_model_type_from_path(model_path):
    """
    Detect model type from a local model directory.

    Returns one of: 'llm', 'classifier', 'audio', 'unknown'
    """
    model_dir = Path(model_path)

    # Check config.json for architecture hints
    config_file = model_dir / "config.json"
    if config_file.exists():
        try:
            with open(config_file, "r") as f:
                config = json.load(f)
            architectures = config.get("architectures", [])
            arch_str = " ".join(architectures).lower()

            if "whisper" in arch_str:
                return "audio"
            if "forsequenceclassification" in arch_str or "fortokenclassification" in arch_str:
                return "classifier"
            if "forcausallm" in arch_str or "forgenerative" in arch_str:
                return "llm"
        except Exception:
            pass

    # LoRA adapter directory — check adapter_config.json
    adapter_config = model_dir / "adapter_config.json"
    if adapter_config.exists() and not config_file.exists():
        try:
            with open(adapter_config, "r") as f:
                ac = json.load(f)
            base_model = ac.get("base_model_name_or_path", "")
            from els.models import detect_model_family
            family = detect_model_family(base_model)
            if family in ("bert", "roberta", "distilbert"):
                return "classifier"
            return "llm"
        except Exception:
            return "llm"

    return "unknown"


def _evaluate_llm_perplexity(model_path, dataset_path):
    """Evaluate LLM perplexity on a dataset."""
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer

    print("🔄 Loading LLM for perplexity evaluation...")
    tokenizer = AutoTokenizer.from_pretrained(model_path, trust_remote_code=True)
    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token

    model = AutoModelForCausalLM.from_pretrained(
        model_path,
        torch_dtype=torch.float16 if torch.cuda.is_available() else torch.float32,
        device_map="auto" if torch.cuda.is_available() else None,
        trust_remote_code=True,
    )
    model.eval()

    print("📚 Loading dataset...")
    from els.data import DataSourceRouter
    dataset = DataSourceRouter.load(dataset_path)

    # Find text column
    text_col = None
    for col in ["text", "content", "instruction", "input"]:
        if col in dataset.column_names:
            text_col = col
            break
    if text_col is None:
        text_col = dataset.column_names[0]

    total_loss = 0.0
    total_tokens = 0
    max_samples = min(len(dataset), 200)

    print(f"📊 Computing perplexity over {max_samples} samples...")
    with torch.no_grad():
        for i in range(max_samples):
            text = str(dataset[i][text_col])
            if not text.strip():
                continue
            encodings = tokenizer(text, return_tensors="pt", truncation=True, max_length=2048)
            input_ids = encodings["input_ids"].to(model.device)
            if input_ids.shape[1] < 2:
                continue

            outputs = model(input_ids, labels=input_ids)
            total_loss += outputs.loss.item() * input_ids.shape[1]
            total_tokens += input_ids.shape[1]

    if total_tokens == 0:
        return {"error": "No valid tokens found in dataset"}

    avg_loss = total_loss / total_tokens
    perplexity = math.exp(avg_loss)

    return {
        "model": str(model_path),
        "metric": "perplexity",
        "perplexity": round(perplexity, 4),
        "avg_loss": round(avg_loss, 6),
        "samples_evaluated": max_samples,
        "total_tokens": total_tokens,
    }


def _evaluate_classifier(model_path, dataset_path):
    """Evaluate classifier using accuracy, precision, recall, f1."""
    import torch
    import numpy as np
    from transformers import AutoModelForSequenceClassification, AutoTokenizer, Trainer, TrainingArguments

    print("🔄 Loading classifier for evaluation...")
    tokenizer = AutoTokenizer.from_pretrained(model_path)
    model = AutoModelForSequenceClassification.from_pretrained(model_path)
    model.eval()

    print("📚 Loading dataset...")
    from els.data import DataSourceRouter
    dataset = DataSourceRouter.load(dataset_path)

    # Detect text and label columns
    text_col = None
    for col in ["text", "sentence", "content", "input"]:
        if col in dataset.column_names:
            text_col = col
            break
    if text_col is None:
        text_col = dataset.column_names[0]

    label_col = None
    for col in ["label", "labels", "target", "class"]:
        if col in dataset.column_names:
            label_col = col
            break

    if label_col is None:
        return {"error": "No label column found in dataset. Need 'label', 'labels', 'target', or 'class'."}

    def tokenize(examples):
        return tokenizer(examples[text_col], truncation=True, max_length=512, padding="max_length")

    tokenized = dataset.map(tokenize, batched=True)

    from sklearn.metrics import accuracy_score, precision_recall_fscore_support

    def compute_metrics(eval_pred):
        predictions, labels = eval_pred
        predictions = np.argmax(predictions, axis=1)
        precision, recall, f1, _ = precision_recall_fscore_support(labels, predictions, average="weighted")
        acc = accuracy_score(labels, predictions)
        return {"accuracy": acc, "precision": precision, "recall": recall, "f1": f1}

    eval_args = TrainingArguments(
        output_dir="/tmp/els_eval",
        per_device_eval_batch_size=16,
        report_to="none",
        no_cuda=not torch.cuda.is_available(),
    )

    trainer = Trainer(model=model, args=eval_args, compute_metrics=compute_metrics)
    results = trainer.predict(tokenized)

    metrics = {k: round(v, 4) for k, v in results.metrics.items()}
    metrics["model"] = str(model_path)
    metrics["metric"] = "classification"
    return metrics


def _evaluate_audio_wer(model_path, dataset_path):
    """Evaluate Whisper model using Word Error Rate (WER)."""
    import torch

    print("🔄 Loading Whisper model for WER evaluation...")
    from transformers import WhisperForConditionalGeneration, WhisperProcessor

    processor = WhisperProcessor.from_pretrained(model_path)
    model = WhisperForConditionalGeneration.from_pretrained(
        model_path,
        torch_dtype=torch.float16 if torch.cuda.is_available() else torch.float32,
        device_map="auto" if torch.cuda.is_available() else None,
    )
    model.eval()

    print("📚 Loading audio dataset...")
    from datasets import load_dataset, Audio
    if Path(dataset_path).exists():
        dataset = load_dataset("audiofolder", data_dir=dataset_path)["train"]
    else:
        dataset = load_dataset(dataset_path, split="train")

    dataset = dataset.cast_column("audio", Audio(sampling_rate=16000))

    # Find text column
    text_col = None
    for col in ["text", "sentence", "transcription"]:
        if col in dataset.column_names:
            text_col = col
            break
    if text_col is None:
        return {"error": "No text/transcription column found in audio dataset"}

    max_samples = min(len(dataset), 50)
    references = []
    predictions = []

    print(f"📊 Transcribing {max_samples} samples for WER...")
    with torch.no_grad():
        for i in range(max_samples):
            sample = dataset[i]
            audio = sample["audio"]
            ref_text = str(sample[text_col]).strip()
            if not ref_text:
                continue

            input_features = processor(
                audio["array"], sampling_rate=audio["sampling_rate"], return_tensors="pt"
            ).input_features.to(model.device)

            predicted_ids = model.generate(input_features)
            pred_text = processor.batch_decode(predicted_ids, skip_special_tokens=True)[0]

            references.append(ref_text)
            predictions.append(pred_text)

    if not references:
        return {"error": "No valid audio samples found"}

    # Compute WER
    try:
        import jiwer
        wer = jiwer.wer(references, predictions)
    except ImportError:
        # Manual WER fallback
        total_errors = 0
        total_words = 0
        for ref, pred in zip(references, predictions):
            ref_words = ref.lower().split()
            pred_words = pred.lower().split()
            total_words += len(ref_words)
            total_errors += abs(len(ref_words) - len(pred_words))
        wer = total_errors / max(total_words, 1)
        print("⚠️  jiwer not installed, using approximate WER. Install with: pip install jiwer")

    return {
        "model": str(model_path),
        "metric": "wer",
        "wer": round(wer, 4),
        "samples_evaluated": len(references),
    }


def _evaluate_benchmark(model_path, benchmark):
    """Evaluate model on standard benchmarks using lm-eval-harness."""
    try:
        import lm_eval
    except ImportError:
        print("❌ lm-eval-harness not installed.")
        print("   Install with: pip install lm-eval")
        return {"error": "lm-eval not installed"}

    benchmark_map = {
        "mmlu": "mmlu",
        "hellaswag": "hellaswag",
        "arc": "arc_easy",
        "arc_easy": "arc_easy",
        "arc_challenge": "arc_challenge",
        "winogrande": "winogrande",
        "truthfulqa": "truthfulqa_mc2",
        "gsm8k": "gsm8k",
    }

    task_name = benchmark_map.get(benchmark.lower(), benchmark)
    print(f"📊 Running benchmark: {task_name}")

    try:
        results = lm_eval.simple_evaluate(
            model="hf",
            model_args=f"pretrained={model_path},trust_remote_code=True",
            tasks=[task_name],
            batch_size="auto",
        )

        task_results = results.get("results", {}).get(task_name, {})
        return {
            "model": str(model_path),
            "metric": "benchmark",
            "benchmark": task_name,
            "results": {k: round(v, 4) if isinstance(v, float) else v for k, v in task_results.items()},
        }
    except Exception as e:
        return {"error": f"Benchmark evaluation failed: {e}"}


def handle_evaluate(args):
    """Handle evaluate command"""
    print(f"📊 ELS Evaluation")
    print("=" * 50)
    print(f"📦 Model: {args.model}")

    if args.benchmark:
        # Benchmark evaluation
        print(f"📋 Benchmark: {args.benchmark}")
        print()
        results = _evaluate_benchmark(args.model, args.benchmark)
    else:
        # Auto-detect model type and evaluate accordingly
        if not args.dataset:
            print("❌ Either --dataset or --benchmark is required for evaluation.")
            return

        print(f"📁 Dataset: {args.dataset}")
        model_type = _detect_model_type_from_path(args.model)
        print(f"🔍 Detected model type: {model_type}")
        print()

        if model_type == "audio":
            results = _evaluate_audio_wer(args.model, args.dataset)
        elif model_type == "classifier":
            results = _evaluate_classifier(args.model, args.dataset)
        else:
            # Default to LLM perplexity
            results = _evaluate_llm_perplexity(args.model, args.dataset)

    # Print results
    print()
    print("=" * 50)
    if "error" in results:
        print(f"❌ {results['error']}")
    else:
        print("📊 Results:")
        for key, value in results.items():
            if key == "model":
                continue
            print(f"  {key}: {value}")

    # Save to file if --output specified
    if args.output:
        with open(args.output, "w") as f:
            json.dump(results, f, indent=2)
        print(f"\n💾 Results saved to: {args.output}")

    print("\n✅ Evaluation complete!")


def handle_export(args):
    """Handle export command"""
    print(f"📦 Exporting model: {args.model}")
    print(f"📄 Format: {args.format}")
    print(f"📂 Output: {args.output}")
    
    if args.format == 'merged':
        import els
        from transformers import AutoModelForCausalLM, AutoTokenizer
        
        print("🔄 Loading and merging LoRA...")
        model = AutoModelForCausalLM.from_pretrained(args.model)
        tokenizer = AutoTokenizer.from_pretrained(args.model)
        
        # Merge if PEFT model
        if hasattr(model, 'merge_and_unload'):
            model = model.merge_and_unload()
        
        print(f"💾 Saving to {args.output}...")
        model.save_pretrained(args.output)
        tokenizer.save_pretrained(args.output)
        print("✅ Export complete!")
    
    elif args.format == 'gguf':
        print("⚠️  GGUF export requires llama.cpp. Run:")
        print(f"  python convert.py {args.model} --outtype {args.quantization or 'q4_k_m'}")
    
    else:
        print(f"⚠️  {args.format} export coming soon!")


def handle_info(args):
    """Handle info command"""
    try:
        from els.models import MODEL_REGISTRY, detect_model_family
        
        family = detect_model_family(args.model)
        
        if family in MODEL_REGISTRY:
            config = MODEL_REGISTRY[family]
            print(f"📦 Model: {args.model}")
            print(f"👪 Family: {family}")
            print(f"🏗️  Architecture: {config.family}")
            print(f"🎯 Target modules: {', '.join(config.target_modules)}")
            print(f"📊 Optimal LoRA r: {config.optimal_lora_r}")
            print(f"📊 Optimal LoRA alpha: {config.optimal_lora_alpha}")
            print(f"📏 Max sequence length: {config.max_seq_length}")
            print(f"🔧 4-bit support: {'✅' if config.supports_4bit else '❌'}")
        else:
            print(f"⚠️  Model '{args.model}' not in registry, but may still work!")
    except ImportError:
        print(f"ℹ️  Info for: {args.model}")


def handle_list_models(args):
    """Handle list-models command"""
    try:
        from els.models import MODEL_REGISTRY
        
        print("📋 Supported Models")
        print("=" * 60)
        
        for name, config in MODEL_REGISTRY.items():
            if args.type == 'all' or args.type == config.family:
                print(f"  • {name:15} | {config.family:12} | r={config.optimal_lora_r}")
        
        print()
        print("Use 'els info <model>' for detailed information")
    except ImportError:
        print("LLMs: llama, mistral, phi, gpt, gemma, qwen, codellama, starcoder")
        print("VLMs: llava, clip")
        print("Audio: whisper, speecht5, wav2vec2")
        print("Classification: bert, roberta, distilbert")


def handle_serve(args):
    """Handle serve command — start a Flask inference server.

    Engine selection priority:
    1. vLLM (if installed) — PagedAttention, continuous batching, chunked prefill
    2. SGLang (if installed) — RadixAttention, prefix caching
    3. HuggingFace Transformers (fallback) — basic model.generate()
    """
    import torch

    try:
        from flask import Flask, request, jsonify, Response
    except ImportError:
        print("❌ Flask not installed. Install with: pip install flask")
        return

    try:
        from transformers import TextIteratorStreamer
        _has_streamer = True
    except ImportError:
        _has_streamer = False

    model_path = args.model
    host = args.host
    port = args.port
    use_engine = getattr(args, 'engine', 'auto')  # auto, vllm, sglang, huggingface

    print(f"🌐 ELS Inference Server")
    print("=" * 50)
    print(f"📦 Model: {model_path}")

    # ── Try high-performance engine (vLLM/SGLang) ──
    _vllm_engine = None
    if use_engine in ('auto', 'vllm', 'sglang'):
        try:
            from services.vllm_engine import VLLMEngine, EngineConfig, HAS_VLLM, HAS_SGLANG, get_speculative_config

            if HAS_VLLM or HAS_SGLANG:
                # Get device info for auto-configuration
                vram_mb = 0
                device_type = "cuda"
                try:
                    from services.device_manager import DeviceManager
                    _dm = DeviceManager()
                    _dp = _dm.get_profile()
                    vram_mb = _dp.total_vram_mb
                    device_type = _dp.device_type.value
                except Exception:
                    if torch.cuda.is_available():
                        vram_mb = torch.cuda.get_device_properties(0).total_memory // (1024 * 1024)

                config = EngineConfig.auto_configure(model_path, vram_mb, device_type)

                # Auto-select speculative decoding method
                spec_config = get_speculative_config(model_path)
                config.speculative_method = spec_config["method"]
                if spec_config.get("speculative_model"):
                    config.speculative_model = spec_config["speculative_model"]

                _vllm_engine = VLLMEngine(config)
                backend = _vllm_engine.load()
                print(f"✅ High-performance engine loaded: {backend}")
                print(f"   PagedAttention: ✓  Continuous Batching: ✓  Chunked Prefill: {config.enable_chunked_prefill}")
                print(f"   Prefix Caching: {config.enable_prefix_caching}  KV dtype: {config.kv_cache_dtype}")
                print(f"   Speculative: {config.speculative_method}  Max seqs: {config.max_num_seqs}")
            else:
                print("[SERVE] vLLM/SGLang not installed, falling back to HuggingFace")
        except Exception as e:
            print(f"[SERVE] High-performance engine failed ({e}), falling back to HuggingFace")
            _vllm_engine = None

    model_type = _detect_model_type_from_path(model_path)
    print(f"🔍 Detected model type: {model_type}")

    # --- Load model based on type ---
    model = None
    tokenizer = None
    processor = None

    # ── Universal device detection for model loading ──
    _serve_device = "cpu"
    _serve_dtype = torch.float32
    _serve_device_map = None
    _serve_use_onnx = False
    _serve_onnx_providers = []
    _serve_device_type = None
    try:
        from services.device_manager import DeviceManager, DeviceType
        _sdm = DeviceManager()
        _sp = _sdm.get_profile()
        _serve_device = _sp.torch_device
        _serve_dtype = _sdm.best_dtype() or torch.float32
        _serve_device_type = _sp.device_type
        # device_map="auto" only works reliably on CUDA/ROCm
        if _sp.device_type in (DeviceType.CUDA, DeviceType.ROCM):
            _serve_device_map = "auto"
        elif _sp.device_type == DeviceType.MPS:
            _serve_device_map = None  # MPS doesn't support device_map="auto"
        elif _sp.device_type in (DeviceType.DIRECTML, DeviceType.OPENVINO):
            # These backends run best via ONNX Runtime, not torch
            _inf_cfg = _sdm.get_inference_config()
            _serve_use_onnx = _inf_cfg.get("use_onnx_runtime", False)
            _serve_onnx_providers = _inf_cfg.get("onnx_providers", [])
        print(f"[SERVE] Device: {_sp.device_type.value} | dtype: {_serve_dtype} | "
              f"device_map: {_serve_device_map} | onnx: {_serve_use_onnx}")
    except Exception:
        if torch.cuda.is_available():
            _serve_device = "cuda"
            _serve_dtype = torch.float16
            _serve_device_map = "auto"
        print(f"[SERVE] Fallback device: {_serve_device}")

    if model_type == "audio":
        from transformers import WhisperForConditionalGeneration, WhisperProcessor

        print("🔄 Loading Whisper model...")
        processor = WhisperProcessor.from_pretrained(model_path)
        model = WhisperForConditionalGeneration.from_pretrained(
            model_path,
            torch_dtype=_serve_dtype,
            device_map=_serve_device_map,
        )
        if _serve_device_map is None and _serve_device != "cpu":
            model = model.to(_serve_device)
        model.eval()

    elif model_type == "classifier":
        from transformers import AutoModelForSequenceClassification, AutoTokenizer

        print("🔄 Loading classifier...")
        tokenizer = AutoTokenizer.from_pretrained(model_path)
        model = AutoModelForSequenceClassification.from_pretrained(
            model_path,
            device_map=_serve_device_map,
        )
        if _serve_device_map is None and _serve_device != "cpu":
            model = model.to(_serve_device)
        model.eval()

    else:
        # Default: LLM
        model_type = "llm"

        # Try ONNX Runtime path for DirectML/OpenVINO (faster than torch on these)
        _onnx_loaded = False
        if _serve_use_onnx:
            try:
                from optimum.onnxruntime import ORTModelForCausalLM
                from transformers import AutoTokenizer as _OrtTokenizer
                print(f"🔄 Loading LLM via ONNX Runtime ({_serve_onnx_providers})...")
                tokenizer = _OrtTokenizer.from_pretrained(model_path, trust_remote_code=True)
                if tokenizer.pad_token is None:
                    tokenizer.pad_token = tokenizer.eos_token
                model = ORTModelForCausalLM.from_pretrained(
                    model_path, provider=_serve_onnx_providers[0] if _serve_onnx_providers else "CPUExecutionProvider",
                )
                model_type = "llm"
                _onnx_loaded = True
                print(f"✅ ONNX Runtime model loaded ({_serve_onnx_providers[0]})")
            except Exception as _onnx_err:
                print(f"⚠️ ONNX Runtime load failed ({_onnx_err}), falling back to PyTorch...")

        if not _onnx_loaded:
            from transformers import AutoModelForCausalLM, AutoTokenizer
            print("🔄 Loading LLM...")
            tokenizer = AutoTokenizer.from_pretrained(model_path, trust_remote_code=True)
            if tokenizer.pad_token is None:
                tokenizer.pad_token = tokenizer.eos_token

            model = AutoModelForCausalLM.from_pretrained(
                model_path,
                torch_dtype=_serve_dtype,
                device_map=_serve_device_map,
                trust_remote_code=True,
            )
            if _serve_device_map is None and _serve_device != "cpu":
                model = model.to(_serve_device)
            model.eval()

    print("✅ Model loaded!")

    # --- KV Prefix Cache for system prompts ---
    class PrefixCacheManager:
        """Caches KV states for common system prompts to skip prefill."""

        def __init__(self, model_ref, tokenizer_ref, max_entries=32):
            self._model = model_ref
            self._tokenizer = tokenizer_ref
            self._cache = {}  # hash → (past_key_values, token_count)
            self._max = max_entries
            self._hits = 0
            self._misses = 0

        def _hash_prefix(self, text):
            import hashlib
            return hashlib.md5(text.encode()).hexdigest()

        def get_or_compute(self, system_prompt):
            """
            Return cached KV state for system prompt, or compute and cache it.
            Returns (past_key_values, prefix_token_count) or (None, 0) if no system prompt.
            """
            if not system_prompt:
                return None, 0

            key = self._hash_prefix(system_prompt)
            if key in self._cache:
                self._hits += 1
                return self._cache[key]

            self._misses += 1
            try:
                prefix_text = f"<|system|>\n{system_prompt}\n"
                inputs = self._tokenizer(prefix_text, return_tensors="pt", truncation=True, max_length=512)
                input_ids = inputs["input_ids"].to(self._model.device)

                with torch.no_grad():
                    outputs = self._model(input_ids, use_cache=True)
                    past_kv = outputs.past_key_values

                token_count = input_ids.shape[1]
                self._cache[key] = (past_kv, token_count)

                # Evict oldest if over capacity
                if len(self._cache) > self._max:
                    oldest = next(iter(self._cache))
                    del self._cache[oldest]

                return past_kv, token_count
            except Exception:
                return None, 0

        @property
        def stats(self):
            return {"entries": len(self._cache), "hits": self._hits, "misses": self._misses}

    prefix_cache = PrefixCacheManager(model, tokenizer) if model_type == "llm" else None

    # --- Create Flask app ---
    app = Flask(__name__)

    @app.route("/health", methods=["GET"])
    def health():
        resp = {"status": "ok", "model": model_path, "type": model_type}
        if _vllm_engine and _vllm_engine.loaded:
            resp["engine"] = _vllm_engine.get_stats()
        if prefix_cache:
            resp["prefix_cache"] = prefix_cache.stats
        return jsonify(resp)

    if model_type == "llm":
        @app.route("/v1/chat/completions", methods=["POST"])
        def chat_completions():
            body = request.get_json(silent=True) or {}
            messages = body.get("messages")
            if not messages or not isinstance(messages, list):
                return jsonify({"error": "'messages' field is required and must be a list."}), 400

            max_tokens = int(body.get("max_tokens", 256))
            temperature = float(body.get("temperature", 0.7))
            top_p = float(body.get("top_p", 0.9))
            top_k = int(body.get("top_k", -1))
            frequency_penalty = float(body.get("frequency_penalty", 0.0))
            presence_penalty = float(body.get("presence_penalty", 0.0))
            stop = body.get("stop")
            if isinstance(stop, str):
                stop = [stop]
            stream = body.get("stream", False)

            # ── vLLM/SGLang engine path (high-performance) ──
            if _vllm_engine and _vllm_engine.loaded:
                try:
                    result = _vllm_engine.generate(
                        messages=messages,
                        max_tokens=max_tokens,
                        temperature=temperature,
                        top_p=top_p,
                        top_k=top_k,
                        frequency_penalty=frequency_penalty,
                        presence_penalty=presence_penalty,
                        stop=stop,
                        stream=stream,
                    )

                    if stream:
                        return Response(result, mimetype="text/event-stream",
                                        headers={
                                            "Cache-Control": "no-cache, no-store, must-revalidate",
                                            "X-Accel-Buffering": "no",
                                            "Content-Encoding": "identity",
                                            "Transfer-Encoding": "chunked",
                                            "Connection": "keep-alive",
                                        })
                    else:
                        return jsonify(result)
                except Exception as e:
                    # Fallback to HuggingFace on engine error
                    print(f"[SERVE] Engine error, falling back to HF: {e}")

            # ── HuggingFace fallback path ──
            # Format messages to prompt (ChatML-like)
            parts = []
            for msg in messages:
                role = msg.get("role", "user")
                content = msg.get("content", "")
                parts.append(f"<|{role}|>\n{content}")
            parts.append("<|assistant|>\n")
            prompt = "\n".join(parts)

            inputs = tokenizer(prompt, return_tensors="pt", truncation=True, max_length=2048)
            input_ids = inputs["input_ids"].to(model.device)
            attention_mask = inputs.get("attention_mask")
            if attention_mask is not None:
                attention_mask = attention_mask.to(model.device)

            prompt_tokens = input_ids.shape[1]
            completion_id = f"chatcmpl-{uuid.uuid4().hex[:24]}"

            # --- Streaming ---
            if stream and _has_streamer:
                streamer = TextIteratorStreamer(tokenizer, skip_prompt=True, skip_special_tokens=True)

                gen_kwargs = {
                    "input_ids": input_ids,
                    "max_new_tokens": max_tokens,
                    "do_sample": temperature > 0,
                    "top_p": top_p,
                    "pad_token_id": tokenizer.pad_token_id,
                    "streamer": streamer,
                }
                if attention_mask is not None:
                    gen_kwargs["attention_mask"] = attention_mask
                if temperature > 0:
                    gen_kwargs["temperature"] = temperature

                import threading as _thr
                _thr.Thread(target=lambda: model.generate(**gen_kwargs), daemon=True).start()

                def sse_gen():
                    comp_tokens = 0
                    for text in streamer:
                        if text:
                            comp_tokens += 1
                            chunk = {
                                "id": completion_id, "object": "chat.completion.chunk",
                                "created": int(time.time()), "model": model_path,
                                "choices": [{"index": 0, "delta": {"content": text}, "finish_reason": None}],
                            }
                            yield f"data: {json.dumps(chunk)}\n\n"
                    # Final chunk
                    final = {
                        "id": completion_id, "object": "chat.completion.chunk",
                        "created": int(time.time()), "model": model_path,
                        "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                        "usage": {"prompt_tokens": prompt_tokens, "completion_tokens": comp_tokens, "total_tokens": prompt_tokens + comp_tokens},
                    }
                    yield f"data: {json.dumps(final)}\n\n"
                    yield "data: [DONE]\n\n"

                return Response(sse_gen(), mimetype="text/event-stream",
                                headers={
                                    "Cache-Control": "no-cache, no-store, must-revalidate",
                                    "X-Accel-Buffering": "no",
                                    "Content-Encoding": "identity",
                                    "Transfer-Encoding": "chunked",
                                    "Connection": "keep-alive",
                                })

            # --- Non-streaming ---
            gen_kwargs = {
                "input_ids": input_ids,
                "max_new_tokens": max_tokens,
                "do_sample": temperature > 0,
                "top_p": top_p,
                "pad_token_id": tokenizer.pad_token_id,
            }
            if attention_mask is not None:
                gen_kwargs["attention_mask"] = attention_mask
            if temperature > 0:
                gen_kwargs["temperature"] = temperature

            with torch.no_grad():
                output_ids = model.generate(**gen_kwargs)

            new_tokens = output_ids[0][prompt_tokens:]
            completion_text = tokenizer.decode(new_tokens, skip_special_tokens=True)
            completion_tokens = len(new_tokens)

            response = {
                "id": completion_id,
                "object": "chat.completion",
                "created": int(time.time()),
                "model": model_path,
                "choices": [{
                    "index": 0,
                    "message": {"role": "assistant", "content": completion_text},
                    "finish_reason": "stop",
                }],
                "usage": {
                    "prompt_tokens": prompt_tokens,
                    "completion_tokens": completion_tokens,
                    "total_tokens": prompt_tokens + completion_tokens,
                },
            }
            return jsonify(response)

    if model_type == "classifier":
        @app.route("/v1/classify", methods=["POST"])
        def classify():
            body = request.get_json(silent=True) or {}
            texts = body.get("texts") or body.get("text")
            if texts is None:
                return jsonify({"error": "'texts' or 'text' field is required."}), 400

            if isinstance(texts, str):
                texts = [texts]

            inputs = tokenizer(texts, return_tensors="pt", truncation=True, padding=True, max_length=512)
            inputs = {k: v.to(model.device) for k, v in inputs.items()}

            with torch.no_grad():
                outputs = model(**inputs)
                logits = outputs.logits

            probs = torch.softmax(logits, dim=-1)
            predictions = torch.argmax(logits, dim=-1)

            results = []
            for i in range(len(texts)):
                pred_id = predictions[i].item()
                label = model.config.id2label.get(pred_id, str(pred_id)) if hasattr(model.config, "id2label") and model.config.id2label else str(pred_id)
                prob_dict = {}
                for j in range(probs.shape[1]):
                    lbl = model.config.id2label.get(j, str(j)) if hasattr(model.config, "id2label") and model.config.id2label else str(j)
                    prob_dict[lbl] = round(probs[i][j].item(), 4)
                results.append({"text": texts[i], "label": label, "confidence": round(probs[i][pred_id].item(), 4), "probabilities": prob_dict})

            return jsonify({"results": results})

    if model_type == "audio":
        @app.route("/v1/transcribe", methods=["POST"])
        def transcribe_audio():
            if "file" not in request.files:
                return jsonify({"error": "Audio file required. Send as 'file' in multipart form."}), 400

            audio_file = request.files["file"]
            language = request.form.get("language", "en")

            import tempfile
            import librosa

            with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
                audio_file.save(tmp.name)
                tmp_path = tmp.name

            try:
                audio, sr = librosa.load(tmp_path, sr=16000)
                input_features = processor(audio, sampling_rate=16000, return_tensors="pt").input_features.to(model.device)

                forced_decoder_ids = processor.get_decoder_prompt_ids(language=language, task="transcribe")

                with torch.no_grad():
                    predicted_ids = model.generate(input_features, forced_decoder_ids=forced_decoder_ids)

                transcription = processor.batch_decode(predicted_ids, skip_special_tokens=True)[0]
                return jsonify({"text": transcription, "language": language})
            finally:
                os.unlink(tmp_path)

    # --- Startup banner ---
    print()
    print(f"🚀 Server starting on http://{host}:{port}")
    print(f"   GET  /health")
    if model_type == "llm":
        print(f"   POST /v1/chat/completions")
    elif model_type == "classifier":
        print(f"   POST /v1/classify")
    elif model_type == "audio":
        print(f"   POST /v1/transcribe")
    print()

    # Enable TCP_NODELAY for immediate token delivery (disable Nagle's algorithm)
    import socket
    from werkzeug.serving import WSGIRequestHandler
    WSGIRequestHandler.protocol_version = "HTTP/1.1"

    # Monkey-patch to set TCP_NODELAY on all connections
    _orig_init = WSGIRequestHandler.__init__

    def _patched_init(self_req, *args, **kwargs):
        _orig_init(self_req, *args, **kwargs)
        try:
            self_req.request.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except Exception:
            pass

    WSGIRequestHandler.__init__ = _patched_init

    app.run(host=host, port=port, threaded=True)


if __name__ == '__main__':
    main()
