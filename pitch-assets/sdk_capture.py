#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Capture real SDK terminal output for slide 14."""
import sys, os
sys.path.insert(0, "C:/Users/Virgilio/Desktop/projetos/elysium")

import elysium_sdk as elysium

print("=" * 60)
print("  Elysium SDK — Fine-tuning BERTimbau-large")
print("=" * 60)
print()

print('>>> import elysium_sdk as elysium')
print('>>> client = elysium.configure(api_key="elk_f8a7...", base_url="http://127.0.0.1:5000")')
client = elysium.configure(
    api_key="elk_f8a7843af78347b175db2b6f716109dc699520fe23d96e1d",
    base_url="http://127.0.0.1:5000"
)
print("  Connected to Elysium at http://127.0.0.1:5000")
print()

print(">>> jobs = client.list_jobs()")
result = client.list_jobs()
jobs = result.get("jobs", result) if isinstance(result, dict) else result
print("  Found %d job(s):" % len(jobs))
for j in jobs:
    jid = j.get("job_id", "?")
    model = j.get("model", "?")
    status = j.get("status", "?")
    epochs = j.get("epochs", "?")
    print("    %s | %s | %s | epochs=%s" % (jid, model, status, epochs))
print()

if jobs:
    j0 = jobs[0]
    jid = j0.get("job_id")
    print('>>> job = client.get_job("%s")' % jid)
    job = client.get_job(jid)
    if isinstance(job, dict) and "job" in job:
        job = job["job"]
    elif isinstance(job, dict) and "job_id" not in job:
        # might be nested
        pass

    print("  Model:          %s" % job.get("model", "?"))
    print("  Status:         %s" % job.get("status", "?"))
    print("  Training:       %s" % job.get("training_method", "?"))
    print("  LoRA:           r=%s, alpha=%s" % (job.get("lora_r", "?"), job.get("lora_alpha", "?")))
    print("  Epochs:         %s" % job.get("epochs", "?"))
    print("  Max Steps:      %s" % job.get("max_steps", "?"))
    print("  Learning Rate:  %s" % job.get("learning_rate", "?"))
    print("  Batch Size:     %s" % job.get("batch_size", "?"))
    print("  Precision:      %s" % job.get("precision", "?"))
    ds = job.get("hf_dataset_id") or job.get("dataset") or "Default"
    print("  Dataset:        %s" % ds)
    cost = job.get("estimated_cost", 0)
    print("  Cost Estimate:  $%.2f" % cost)
    progress = job.get("progress", 0)
    print("  Progress:       %s%%" % progress)
    logs = job.get("logs", [])
    if logs:
        print("  Logs:")
        for log in logs[-5:]:
            print("    %s" % log)
