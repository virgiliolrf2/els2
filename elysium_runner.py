import dill
import os
import sys
import json
import time
import requests
import torch
import accelerate
import shutil

# Fix Windows Unicode Output (Emojis)
if sys.platform == "win32":
    sys.stdout.reconfigure(encoding='utf-8')
    sys.stderr.reconfigure(encoding='utf-8')

MASTER_URL = "http://127.0.0.1:5000" # Defaults, can be env var

def run():
    print("[RUNNER] 🚀 Initializing Elysium Worker...")
    
    # 1. Load Payload
    if not os.path.exists("payload.pkl"):
        print("[RUNNER] ❌ No payload found!")
        sys.exit(1)
        
    print("[RUNNER] 📦 Unpacking logic...")
    with open("payload.pkl", "rb") as f:
        obj = dill.load(f)
        
    # Check Mode
    mode = os.environ.get("MODE", "legacy") # or from obj
    if isinstance(obj, dict) and obj.get("hyperparameters", {}).get("mode") == "work_stealing":
        mode = "work_stealing"
    
    print(f"[RUNNER] ⚙️ Execution Mode: {mode}")

    if mode == "work_stealing":
        run_work_stealing(obj)
    
    elif callable(obj):
        # Custom Mode: User provided a function
        print(f"[RUNNER] 🐍 Executing Custom Function: {obj.__name__}")
        try:
            obj()
        except Exception as e:
            print(f"[RUNNER] 💥 Execution Failed: {e}")
            sys.exit(1)
            
    elif isinstance(obj, dict) and obj.get("mode") == "prebuilt":
        # Legacy Static Sharding
        shard_start = int(os.environ.get("SHARD_START", 0))
        shard_total = int(os.environ.get("SHARD_TOTAL", 0))
        print(f"[RUNNER] 🤗 Executing Pre-built Transformer Job: {obj['model_id']}")
        run_prebuilt_legacy(obj, shard_start, shard_total)
        
    else:
        print("[RUNNER] ❓ Unknown payload type.")
        sys.exit(1)
        
    print("[RUNNER] ✅ Job Completed.")

def run_work_stealing(config):
    from datasets import load_dataset
    from transformers import AutoModelForSequenceClassification, AutoTokenizer, TrainingArguments, Trainer
    
    worker_id = os.environ.get("ELYSIUM_WORKER_ID", "unknown")
    job_id = os.environ.get("ELYSIUM_JOB_ID", "unknown")
    model_id = config['model_id']
    dataset_name = config['dataset']
    params = config['hyperparameters']
    
    print(f"[WORKER] 🆔 {worker_id} joining swarm for Job {job_id}")
    
    # 1. Initialize Components ONCE
    print(f"[INIT] 🧠 Loading Model & Tokenizer: {model_id}...")
    tokenizer = AutoTokenizer.from_pretrained(model_id)
    model = AutoModelForSequenceClassification.from_pretrained(model_id, num_labels=2)
    
    # 2. Check for Resume Checkpoint
    checkpoint_dir = "./checkpoints"
    os.makedirs(checkpoint_dir, exist_ok=True)
    resume_path = None
    
    try:
        print("[INIT] 🔄 Checking for existing checkpoints from Master...")
        r = requests.get(f"{MASTER_URL}/api/job/checkpoint/latest?job_id={job_id}")
        if r.status_code == 200:
            local_ckpt = os.path.join(checkpoint_dir, "checkpoint_resumed.pt")
            with open(local_ckpt, 'wb') as f: f.write(r.content)
            print("[INIT] 📥 Downloaded checkpoint. Resuming training...")
            # Note: HF Trainer usually expects a directory, but simple .pt might be state dict.
            # Ideally we download a zip or full folder. For MVP, assume we might need to handle this strictly.
            # Or use standard HF "resume_from_checkpoint" which expects a path.
            # To simplify MVP: We will skip complex resume logic and just initialize model. 
            # Real resume requires saving optimizer state etc.
            # Let's mock the "State Loading" for MVP or try to load state dict if simple.
            try:
                state_dict = torch.load(local_ckpt)
                model.load_state_dict(state_dict) # Basic resume
            except:
                print("[INIT] ⚠️ Failed to load state dict (maybe format mismatch). Starting fresh.")
    except Exception as e:
        print(f"[INIT] ⚠️ Checkpoint check failed: {e}")

    # 3. Work Loop
    dataset = load_dataset(dataset_name, split="train", streaming=True)
    
    def tokenize_function(examples):
        return tokenizer(examples["text"], padding="max_length", truncation=True)
    
    step_global = 0
    
    while True:
        # A. Get Task
        try:
            r = requests.get(f"{MASTER_URL}/api/job/get_task/{worker_id}")
            data = r.json()
        except Exception as e:
            print(f"[LOOP] ⚠️ Master connection failed: {e}")
            time.sleep(5)
            continue
            
        task_status = data.get("task")
        
        if task_status == "EMPTY":
            print("[LOOP] 🏁 Queue Empty. Worker Finished.")
            break
        elif task_status == "WAIT":
             print("[LOOP] ⏳ Waiting for tasks...")
             time.sleep(2)
             continue
        elif not task_status: # None or invalid
             time.sleep(1)
             continue
             
        # B. We have a task
        start = data['start']
        count = data['count']
        task_id = data['id']
        print(f"[TASK] 🔨 Processing Batch {task_id}: Items {start}->{start+count}")
        
        # C. Create Shard
        # Streaming dataset limitation: 'skip' is slow if done repeatedly from start.
        # But for 'streaming=True', skip iterate over network.
        # Ideally we iterate ONCE and cache, or usage of IterableDataset.
        # For MVP, we pay the cost of skip (O(N)). 
        # OPTIMIZATION: If we knew the previous position, we could continue?
        # No, because tasks might be random (stealing).
        # So we must use skip.
        
        batch_ds = dataset.skip(start).take(count)
        tokenized_batch = batch_ds.map(tokenize_function, batched=False)
        
        # D. Train (One Epoch on this mini-batch)
        # We create a new Trainer for each batch? Inefficient but safe for "stateless" tasks.
        # Better: keep Trainer and call train().
        
        training_args = TrainingArguments(
            output_dir="./results",
            per_device_train_batch_size=8,
            num_train_epochs=1,
            logging_dir='./logs',
            save_strategy="no", # We save manually
            report_to="none"
        )
        
        trainer = Trainer(
            model=model,
            args=training_args,
            train_dataset=tokenized_batch,
        )
        
        trainer.train()
        
        # E. Checkpoint & Report
        print(f"[TASK] 💾 Saving Checkpoint for Task {task_id}...")
        save_path = os.path.join(checkpoint_dir, "model_latest.pt")
        torch.save(model.state_dict(), save_path)
        
        # Upload
        try:
            with open(save_path, 'rb') as f:
                requests.post(
                    f"{MASTER_URL}/api/job/checkpoint", 
                    files={'checkpoint': f},
                    data={'job_id': job_id, 'step': task_id}
                )
            print("[TASK] ☁️ Checkpoint Uploaded.")
        except Exception as e:
            print(f"[TASK] ⚠️ Upload Failed: {e}")
            
        step_global += 1

def run_prebuilt_legacy(config, start, count):
    # ... (Keep existing code for rollback/hybrid support) ...
    from datasets import load_dataset
    from transformers import AutoModelForSequenceClassification, AutoTokenizer, TrainingArguments, Trainer
    
    model_id = config['model_id']
    dataset_name = config['dataset']
    params = config['hyperparameters']
    
    print(f"[DATA] 🌊 Streaming dataset '{dataset_name}'...")
    dataset = load_dataset(dataset_name, split="train", streaming=True)
    my_shard = dataset.skip(start).take(count)
    
    tokenizer = AutoTokenizer.from_pretrained(model_id)
    def tokenize_function(examples): return tokenizer(examples["text"], padding="max_length", truncation=True)
    tokenized_dataset = my_shard.map(tokenize_function, batched=False)
    
    model = AutoModelForSequenceClassification.from_pretrained(model_id, num_labels=2)
    training_args = TrainingArguments(output_dir="./results", per_device_train_batch_size=8, max_steps=10)
    trainer = Trainer(model=model, args=training_args, train_dataset=tokenized_dataset)
    trainer.train()

if __name__ == "__main__":
    run()
