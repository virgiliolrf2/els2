"""
ELS Classification Module
Fine-tuning models for text classification, NER, and sequence labeling.
"""

import logging
import torch
from typing import Optional, List, Dict, Any, Tuple, Union
from dataclasses import dataclass

logger = logging.getLogger("els.classification")


@dataclass
class ClassificationConfig:
    """Configuration for classification training"""
    task: str = "text_classification"  # text_classification, token_classification, ner
    num_labels: int = 2
    problem_type: str = "single_label_classification"  # single_label, multi_label, regression
    learning_rate: float = 2e-5
    batch_size: int = 16
    max_length: int = 512
    num_epochs: int = 3
    warmup_ratio: float = 0.1


def load_classifier(
    model_name: str,
    num_labels: int,
    problem_type: str = "single_label_classification",
    id2label: Optional[Dict[int, str]] = None,
    label2id: Optional[Dict[str, int]] = None,
    device_map: str = "auto"
) -> Tuple[Any, Any]:
    """
    Load a model for text classification.
    
    Args:
        model_name: Base model (BERT, RoBERTa, etc.)
        num_labels: Number of classification labels
        problem_type: Type of classification
        id2label: ID to label mapping
        label2id: Label to ID mapping
        device_map: Device mapping
    
    Returns:
        Tuple of (model, tokenizer)
    
    Example:
        >>> model, tokenizer = els.classification.load_classifier(
        ...     "bert-base-uncased",
        ...     num_labels=3,
        ...     id2label={0: "negative", 1: "neutral", 2: "positive"}
        ... )
    """
    from transformers import AutoModelForSequenceClassification, AutoTokenizer
    
    model = AutoModelForSequenceClassification.from_pretrained(
        model_name,
        num_labels=num_labels,
        problem_type=problem_type,
        id2label=id2label,
        label2id=label2id,
        device_map=device_map
    )
    
    tokenizer = AutoTokenizer.from_pretrained(model_name)
    
    logger.info(f"Classifier loaded: {model_name} ({num_labels} labels)")
    return model, tokenizer


def load_ner_model(
    model_name: str,
    label_list: List[str],
    device_map: str = "auto"
) -> Tuple[Any, Any]:
    """
    Load a model for Named Entity Recognition (NER).
    
    Args:
        model_name: Base model
        label_list: List of NER labels (e.g., ["O", "B-PER", "I-PER", ...])
        device_map: Device mapping
    
    Returns:
        Tuple of (model, tokenizer)
    
    Example:
        >>> labels = ["O", "B-PER", "I-PER", "B-ORG", "I-ORG", "B-LOC", "I-LOC"]
        >>> model, tokenizer = els.classification.load_ner_model("bert-base-cased", labels)
    """
    from transformers import AutoModelForTokenClassification, AutoTokenizer
    
    id2label = {i: label for i, label in enumerate(label_list)}
    label2id = {label: i for i, label in enumerate(label_list)}
    
    model = AutoModelForTokenClassification.from_pretrained(
        model_name,
        num_labels=len(label_list),
        id2label=id2label,
        label2id=label2id,
        device_map=device_map
    )
    
    tokenizer = AutoTokenizer.from_pretrained(model_name)
    
    logger.info(f"NER model loaded: {model_name} ({len(label_list)} labels)")
    return model, tokenizer


def load_multi_label_classifier(
    model_name: str,
    label_list: List[str],
    device_map: str = "auto"
) -> Tuple[Any, Any]:
    """
    Load model for multi-label classification (multiple labels per sample).
    
    Args:
        model_name: Base model
        label_list: List of possible labels
        device_map: Device mapping
    
    Returns:
        Tuple of (model, tokenizer)
    
    Example:
        >>> labels = ["tech", "sports", "politics", "entertainment"]
        >>> model, tokenizer = els.classification.load_multi_label_classifier("bert-base-uncased", labels)
    """
    from transformers import AutoModelForSequenceClassification, AutoTokenizer
    
    model = AutoModelForSequenceClassification.from_pretrained(
        model_name,
        num_labels=len(label_list),
        problem_type="multi_label_classification",
        device_map=device_map
    )
    
    tokenizer = AutoTokenizer.from_pretrained(model_name)
    model.config.label_names = label_list
    
    logger.info(f"Multi-label classifier loaded: {model_name} ({len(label_list)} labels)")
    return model, tokenizer


def prepare_classification_dataset(
    path: str,
    text_column: str = "text",
    label_column: str = "label",
    tokenizer: Any = None,
    max_length: int = 512,
    label_mapping: Optional[Dict[str, int]] = None
) -> Any:
    """
    Prepare dataset for text classification.
    
    Args:
        path: Dataset path (local or HuggingFace)
        text_column: Column containing text
        label_column: Column containing labels
        tokenizer: Tokenizer for preprocessing
        max_length: Maximum sequence length
        label_mapping: Optional label to ID mapping
    
    Returns:
        Processed dataset
    
    Example:
        >>> dataset = els.classification.prepare_classification_dataset(
        ...     "./my_data.json",
        ...     text_column="review",
        ...     label_column="sentiment",
        ...     tokenizer=tokenizer
        ... )
    """
    from datasets import load_dataset
    
    # Load dataset
    if path.endswith(('.json', '.jsonl')):
        dataset = load_dataset('json', data_files=path)['train']
    elif path.endswith('.csv'):
        dataset = load_dataset('csv', data_files=path)['train']
    else:
        dataset = load_dataset(path, split="train")
    
    # Convert string labels to IDs
    if label_mapping:
        def map_labels(example):
            example['label'] = label_mapping[example[label_column]]
            return example
        dataset = dataset.map(map_labels)
    
    # Tokenize
    if tokenizer:
        def tokenize(examples):
            return tokenizer(
                examples[text_column],
                truncation=True,
                max_length=max_length,
                padding='max_length'
            )
        
        dataset = dataset.map(tokenize, batched=True)
    
    logger.info(f"Classification dataset prepared: {len(dataset)} examples")
    return dataset


def prepare_ner_dataset(
    path: str,
    tokens_column: str = "tokens",
    tags_column: str = "ner_tags",
    tokenizer: Any = None,
    label_list: List[str] = None
) -> Any:
    """
    Prepare dataset for NER training.
    
    Args:
        path: Dataset path
        tokens_column: Column with tokenized words
        tags_column: Column with NER tags
        tokenizer: Tokenizer
        label_list: List of NER labels
    
    Returns:
        Processed dataset
    
    Example:
        >>> dataset = els.classification.prepare_ner_dataset(
        ...     "conll2003",
        ...     tokens_column="tokens",
        ...     tags_column="ner_tags"
        ... )
    """
    from datasets import load_dataset
    
    dataset = load_dataset(path, split="train")
    
    if tokenizer and label_list:
        label2id = {label: i for i, label in enumerate(label_list)}
        
        def tokenize_and_align(examples):
            tokenized = tokenizer(
                examples[tokens_column],
                truncation=True,
                is_split_into_words=True
            )
            
            labels = []
            for i, label in enumerate(examples[tags_column]):
                word_ids = tokenized.word_ids(batch_index=i)
                label_ids = []
                previous_word_idx = None
                
                for word_idx in word_ids:
                    if word_idx is None:
                        label_ids.append(-100)
                    elif word_idx != previous_word_idx:
                        label_ids.append(label[word_idx])
                    else:
                        label_ids.append(-100)
                    previous_word_idx = word_idx
                
                labels.append(label_ids)
            
            tokenized["labels"] = labels
            return tokenized
        
        dataset = dataset.map(tokenize_and_align, batched=True)
    
    logger.info(f"NER dataset prepared: {len(dataset)} examples")
    return dataset


def setup_classification_trainer(
    model: Any,
    tokenizer: Any,
    dataset: Any,
    eval_dataset: Any = None,
    config: Optional[ClassificationConfig] = None,
    compute_metrics: Optional[callable] = None,
    **kwargs
) -> Any:
    """
    Setup trainer for classification tasks.
    
    Args:
        model: Classification model
        tokenizer: Tokenizer
        dataset: Training dataset
        eval_dataset: Evaluation dataset
        config: Classification configuration
        compute_metrics: Custom metrics function
    
    Returns:
        Configured Trainer
    
    Example:
        >>> trainer = els.classification.setup_classification_trainer(
        ...     model, tokenizer, train_dataset,
        ...     eval_dataset=test_dataset,
        ...     compute_metrics=compute_accuracy
        ... )
    """
    from transformers import Trainer, TrainingArguments, DataCollatorWithPadding
    
    if config is None:
        config = ClassificationConfig()
    
    # Default metrics
    if compute_metrics is None:
        import numpy as np
        
        def compute_metrics(eval_pred):
            predictions, labels = eval_pred
            predictions = np.argmax(predictions, axis=1)
            accuracy = (predictions == labels).mean()
            return {"accuracy": accuracy}
    
    training_args = TrainingArguments(
        output_dir="./classification_output",
        learning_rate=config.learning_rate,
        per_device_train_batch_size=config.batch_size,
        per_device_eval_batch_size=config.batch_size,
        num_train_epochs=config.num_epochs,
        warmup_ratio=config.warmup_ratio,
        fp16=torch.cuda.is_available(),
        logging_steps=10,
        eval_strategy="epoch" if eval_dataset else "no",
        save_strategy="epoch",
        load_best_model_at_end=eval_dataset is not None,
        report_to="none",
        **kwargs
    )
    
    data_collator = DataCollatorWithPadding(tokenizer=tokenizer)
    
    trainer = Trainer(
        model=model,
        args=training_args,
        train_dataset=dataset,
        eval_dataset=eval_dataset,
        data_collator=data_collator,
        tokenizer=tokenizer,
        compute_metrics=compute_metrics
    )
    
    logger.info("Classification trainer configured")
    return trainer


def run_classification_training(trainer: Any, resume_from_checkpoint: Optional[str] = None) -> Any:
    """Execute classification training."""
    logger.info("Starting Classification Training...")
    result = trainer.train(resume_from_checkpoint=resume_from_checkpoint)
    logger.info("Classification Training Complete!")
    return result


def predict(
    model: Any,
    tokenizer: Any,
    texts: Union[str, List[str]],
    return_probs: bool = False
) -> Union[List[int], List[Dict[str, float]]]:
    """
    Classify text using fine-tuned model.
    
    Args:
        model: Fine-tuned classifier
        tokenizer: Tokenizer
        texts: Text or list of texts to classify
        return_probs: Return probabilities instead of labels
    
    Returns:
        Predictions (labels or probabilities)
    
    Example:
        >>> predictions = els.classification.predict(model, tokenizer, ["Great product!", "Terrible service"])
        >>> print(predictions)  # [2, 0] (positive, negative)
    """
    if isinstance(texts, str):
        texts = [texts]
    
    inputs = tokenizer(texts, return_tensors="pt", truncation=True, padding=True)
    inputs = {k: v.to(model.device) for k, v in inputs.items()}
    
    with torch.no_grad():
        outputs = model(**inputs)
        logits = outputs.logits
    
    if return_probs:
        probs = torch.softmax(logits, dim=-1)
        return [
            {model.config.id2label[i]: p.item() for i, p in enumerate(prob)}
            for prob in probs
        ]
    else:
        predictions = torch.argmax(logits, dim=-1)
        return [model.config.id2label[p.item()] for p in predictions]


def predict_ner(
    model: Any,
    tokenizer: Any,
    text: str
) -> List[Dict[str, Any]]:
    """
    Perform NER on text.
    
    Args:
        model: Fine-tuned NER model
        tokenizer: Tokenizer
        text: Text to analyze
    
    Returns:
        List of entities with start, end, label, and text
    
    Example:
        >>> entities = els.classification.predict_ner(model, tokenizer, "John works at Google in NYC")
        >>> print(entities)
        [{"entity": "PER", "text": "John"}, {"entity": "ORG", "text": "Google"}, ...]
    """
    from transformers import pipeline
    
    ner_pipeline = pipeline(
        "ner",
        model=model,
        tokenizer=tokenizer,
        aggregation_strategy="simple"
    )
    
    results = ner_pipeline(text)
    
    entities = []
    for r in results:
        entities.append({
            "entity": r["entity_group"],
            "text": r["word"],
            "start": r["start"],
            "end": r["end"],
            "score": r["score"]
        })
    
    return entities


# Export
__all__ = [
    'ClassificationConfig',
    'load_classifier',
    'load_ner_model',
    'load_multi_label_classifier',
    'prepare_classification_dataset',
    'prepare_ner_dataset',
    'setup_classification_trainer',
    'run_classification_training',
    'predict',
    'predict_ner'
]
