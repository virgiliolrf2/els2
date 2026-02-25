import sqlite3
import time
import json
import uuid
import os
import pickle

job_id = f"API_TEST_{uuid.uuid4().hex[:8]}"

payload = {
    "job_id": job_id,
    "model": "gpt2",
    "dataset": "wikitext",
    "preset": "LoRA",
    "epochs": 1,
    "batch_size": 2,
    "learning_rate": 2e-5,
    "hf_token": ""
}

db = sqlite3.connect('elysium_local.db')
cur = db.cursor()

wallet_id = "test_wallet_123"

# Insert the mock job
training_params = {
    "hf_token": payload["hf_token"],
    "model_type": "llm",
    "training_method": "lora",
    "lora_r": 8,
    "lora_alpha": 16,
    "max_seq_length": 128,
    "gradient_accumulation": 1,
    "max_steps": 10
}

cur.execute("""
    INSERT INTO client_jobs 
    (job_id, wallet_id, model, dataset, preset, epochs, batch_size, learning_rate, training_params, status, created_at)
    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'QUEUED', ?)
""", (job_id, wallet_id, payload["model"], payload["dataset"], payload["preset"], 
      payload["epochs"], payload["batch_size"], payload["learning_rate"], 
      json.dumps(training_params), time.time()))

db.commit()

# Create payload.pkl
storage_dir = f"C:/Users/Virgilio/.elysium_storage/jobs/{job_id}/"
os.makedirs(storage_dir, exist_ok=True)
with open(os.path.join(storage_dir, "payload.pkl"), "wb") as f:
    pickle.dump({}, f)

print(f"Submitting OPEN MODEL job: {job_id}")
