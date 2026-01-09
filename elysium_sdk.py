import json
import os
import requests
import time
import zipfile
import io
import shutil
import dill
import inspect
import base64

# --- PUBLIC API ---

def launch(entry_point=None, model_id=None, dataset=None, hyperparameters=None, compute="cpu", wait=True):
    """
    Launches a distributed training job.
    
    Args:
        entry_point (callable): The function to execute on workers. (Custom Mode)
        model_id (str): HuggingFace Model ID. (Pre-built Mode)
        dataset (str): HuggingFace Dataset ID.
        hyperparameters (dict): Arguments for the job.
        compute (str): "cpu", "gpu", "gpu-high-performance".
        wait (bool): Block until job completion.
    """
    
    if entry_point is None and model_id is None:
        raise ValueError("Must provide either 'entry_point' (Custom Mode) or 'model_id' (Pre-built Mode)")

    hyperparameters = hyperparameters or {}
    
    # 1. Payload Serialization
    payload_bytes = None
    input_mode = "Serialized"
    
    if entry_point:
        print(f"📦 Serializing custom function '{entry_point.__name__}'...")
        payload_bytes = dill.dumps(entry_point)
    else:
        print(f"📦 Configuring pre-built job for model '{model_id}'...")
        # For pre-built, we create a wrapper function that uses our standard HF Trainer logic
        # We pickling a configuration object that the Node knows how to expand, 
        # or we just pickle a lambda that calls a library function.
        # Let's pickle a config dict for the Pre-built runner.
        job_config = {
            "mode": "prebuilt",
            "model_id": model_id,
            "dataset": dataset,
            "hyperparameters": hyperparameters
        }
        payload_bytes = dill.dumps(job_config)

    # 2. Job Spec Construction
    job_name = f"elysium-{int(time.time())}"
    job_spec = {
        "TrainingJobName": job_name,
        "AlgorithmSpecification": {
            "Framework": "dill-runtime",
            "InputMode": input_mode
        },
        "HyperParameters": {
            **hyperparameters, 
            "dataset": dataset # Ensure dataset is visible for Master sharding
        }, 
        "ResourceConfig": {"Compute": compute}
    }

    # 3. Submission
    master_url = os.environ.get("ELYSIUM_MASTER_URL", "http://127.0.0.1:5000")
    print(f"🚀 Submitting Job: {job_name} ({len(payload_bytes)} bytes)...")
    
    try:
        files = {'payload': ('job.pkl', payload_bytes, 'application/octet-stream')}
        
        r = requests.post(
            f"{master_url}/api/job/start", 
            data={'spec': json.dumps(job_spec)},
            files=files,
            timeout=30
        )
        
        if r.status_code == 200:
            print(f"✅ Job {job_name} Submitted Successfully.")
            if wait: _wait_for_job(master_url, job_name)
        else:
            print(f"❌ Submission Failed: {r.text}")
            
    except Exception as e:
        print(f"❌ Connection Error: {e}")

def _wait_for_job(master_url, job_name):
    print(f"⏳ Waiting for {job_name} to complete...")
    last_status = None
    while True:
        try:
            r = requests.get(f"{master_url}/api/job/current")
            if r.status_code == 200:
                meta = r.json().get('meta', {})
                jid = meta.get('job_id')
                status = meta.get('status')
                
                if jid == job_name:
                    if status != last_status:
                        print(f"   >> Status: {status}")
                        last_status = status
                    
                    if status in ['COMPLETED', 'FAILED', 'STOPPED']:
                        if status == 'COMPLETED': print("🎉 Job Completed!")
                        else: print("💀 Job Failed.")
                        break
                elif jid != job_name and jid is not None:
                     print(f"   >> Job pre-empted by {jid}")
                     break
            time.sleep(2)
        except KeyboardInterrupt:
            print("Stopped waiting.")
            break
        except:
            time.sleep(5)

# Backwards Compatibility (Deprecated)
class Estimator:
    def __init__(self, *args, **kwargs):
        raise DeprecationWarning("Estimator is deprecated. Use elysium.launch()")
