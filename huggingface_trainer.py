
import os
import torch
import numpy as np
from datasets import load_dataset
from transformers import (
    AutoTokenizer,
    AutoModelForSequenceClassification,
    TrainingArguments,
    Trainer,
    DataCollatorWithPadding,
)
from sklearn.metrics import accuracy_score, precision_recall_fscore_support

def compute_metrics(eval_pred):
    """
    Computes accuracy, precision, recall, and F1 score for the evaluation predictions.
    """
    predictions, labels = eval_pred
    predictions = np.argmax(predictions, axis=1)
    precision, recall, f1, _ = precision_recall_fscore_support(labels, predictions, average='binary')
    acc = accuracy_score(labels, predictions)
    return {
        'accuracy': acc,
        'f1': f1,
        'precision': precision,
        'recall': recall
    }

def main():
    # ------------------------------------------------------------------
    # Configuration
    # ------------------------------------------------------------------
    MODEL_CHECKPOINT = "distilbert-base-uncased" # Fast and effective for demos
    DATASET_NAME = "imdb" # Larger dataset (25k train, 25k test)
    OUTPUT_DIR = "./results_huggingface_trainer"
    BATCH_SIZE = 16
    NUM_EPOCHS = 1
    LEARNING_RATE = 2e-5
    
    print(f"Loading dataset: {DATASET_NAME}...")
    # Load dataset
    print(f"Loading dataset: {DATASET_NAME}...")
    # Load dataset
    if os.path.exists("data.json"):
        print("📦 Found local data shard 'data.json'. Using distributed data.")
        # Load local JSON
        dataset = load_dataset('json', data_files='data.json', split='train')
        # Split into train/test (since we only got one chunk)
        raw_datasets = dataset.train_test_split(test_size=0.2)
    else:
        print("☁️ No local data found. Downloading full dataset from Hub.")
        raw_datasets = load_dataset(DATASET_NAME)
    
    # Load tokenizer
    print(f"Loading tokenizer: {MODEL_CHECKPOINT}...")
    tokenizer = AutoTokenizer.from_pretrained(MODEL_CHECKPOINT)

    # Tokenization function
    def tokenize_function(examples):
        return tokenizer(examples["text"], truncation=True)

    print("Tokenizing dataset...")
    tokenized_datasets = raw_datasets.map(tokenize_function, batched=True)
    data_collator = DataCollatorWithPadding(tokenizer=tokenizer)

    # Prepare model
    print(f"Loading model: {MODEL_CHECKPOINT}...")
    model = AutoModelForSequenceClassification.from_pretrained(MODEL_CHECKPOINT, num_labels=2)

    # Prepare training arguments
    training_args = TrainingArguments(
        output_dir=OUTPUT_DIR,
        learning_rate=LEARNING_RATE,
        per_device_train_batch_size=BATCH_SIZE,
        per_device_eval_batch_size=BATCH_SIZE,
        num_train_epochs=NUM_EPOCHS,
        weight_decay=0.01,
        eval_strategy="epoch",
        save_strategy="epoch",
        load_best_model_at_end=True,
        push_to_hub=False,
        report_to="none", # Change to "wandb" or "tensorboard" if needed
        no_cuda=not torch.cuda.is_available(), # Use CUDA if available
    )

    # Initialize Trainer
    trainer = Trainer(
        model=model,
        args=training_args,
        train_dataset=tokenized_datasets["train"],
        eval_dataset=tokenized_datasets["test"], # imdb has train/test, no validation
        tokenizer=tokenizer,
        data_collator=data_collator,
        compute_metrics=compute_metrics,
    )

    # Train
    print("Starting training...")
    trainer.train()

    # Evaluate
    print("Evaluating on test set...")
    test_results = trainer.predict(tokenized_datasets["test"])
    print("Test Results:", test_results.metrics)

    # Save final model
    print(f"Saving model to {OUTPUT_DIR}/final_model")
    trainer.save_model(f"{OUTPUT_DIR}/final_model")

if __name__ == "__main__":
    main()
