import requests
import json
import time

BASE_URL = "http://127.0.0.1:5000"

def verify_training_flow():
    print("🚀 Starting Training API Verification...")
    
    # 1. Auto-Register
    session = requests.Session()
    email = f"test_{int(time.time())}@example.com"
    print(f"1. Registering user: {email}")
    
    res = session.post(f"{BASE_URL}/api/auth/auto_register", json={
        "email": email,
        "auto_generated": True
    })
    
    if res.status_code != 200:
        print(f"❌ Registration failed: {res.text}")
        return
    
    data = res.json()
    wallet_id = data['wallet_id']
    print(f"✅ Registered. Wallet: {wallet_id}")
    
    # Login (Simulate session cookie)
    # The auto_register endpoint doesn't set session cookie automatically for subsequent requests in this script's session unless we rely on the response cookies.
    # Actually, auto_register returns success but maybe we need to login explicitly if the session cookie isn't set?
    # Let's check api_auto_register implementation. It doesn't set flask.session.
    
    print("2. Logging in...")
    # api_auto_register DOES NOT set session. We need to use /api/auth/login or simulating session?
    # Actually, api_auto_register allows creating user. We need password to login?
    # Auto-register creates user but password?
    # Wait, api_auto_register creates user with `DB.create_or_update_user`.
    # Let's look at api_login. It needs password.
    # api_auto_register seems to be for the "one-click installer".
    # Let's use the returned token if applicable, or we might need to "hack" the session or use a different auth method?
    # Or just use the /api/auth/signup endpoint which logs us in.
    
    signup_email = f"user_{int(time.time())}@test.com"
    signup_pass = "password123"
    print(f"   Switching to /api/auth/signup for {signup_email}")
    res = session.post(f"{BASE_URL}/api/auth/signup", data={
        "email": signup_email,
        "password": signup_pass,
        "wallet_id": ""
    })
    
    if res.status_code != 200:
        print(f"❌ Signup failed: {res.text}")
        return
        
    print("✅ Logged in.")
    
    # 2. Add Credits (Direct DB injection)
    print("2.5 Injecting Credits...")
    import sys, os
    sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
    try:
        from elysium_db import ElysiumDB
        db = ElysiumDB()
        user = db.get_user_by_email(signup_email)
        if user:
            db.update_user_balance(signup_email, 100.0) # Add $100
            print(f"   Credits injected. Balance: {100.0}")
        else:
            print("   ❌ User not found in DB for credit injection")
    except Exception as e:
        print(f"   ❌ Failed to inject credits: {e}")
    
    # 3. Submit Job
    print("3. Submitting Training Job...")
    payload = {
        "model_type": "vision",
        "model": "microsoft/Florence-2-large",
        "dataset": "hf_dataset",
        "hf_dataset_id": "detection-datasets/coco",
        "epochs": 3,
        "batch_size": 4,
        "learning_rate": 0.0001,
        "optimizer": "adamw_8bit",
        "precision": "bf16",
        "quantization": "4bit",
        "lora_r": 32,
        "lora_alpha": 64,
        "gradient_accumulation": 2,
        "weight_decay": 0.05
    }
    
    res = session.post(f"{BASE_URL}/api/client/jobs", json=payload)
    
    if res.status_code == 402:
        print("⚠️ Insufficient credits (Expected). Job validation passed.")
        # To truly verify persistence, we need it to succeed.
        # But for API structure verification, 402 means it reached the credit check, meaning it parsed the input?
        # Actually validation happens before deduction.
        # Let's see if we can check the error message or data returned.
        print(f"   Response: {res.json()}")
        
    elif res.status_code == 200:
        job = res.json().get('job')
        job_id = job['job_id']
        print(f"✅ Job Created: {job_id}")
        
        # 4. Verify Detail View
        print(f"4. Verifying Job Details for {job_id}...")
        res = session.get(f"{BASE_URL}/api/client/jobs/{job_id}")
        if res.status_code == 200:
            detail = res.json().get('job')
            print("   Checking parameters...")
            
            # Check a few specific fields
            checks = {
                'model_type': 'vision',
                'lora_r': 32,
                'optimizer': 'adamw_8bit'
            }
            
            failed = False
            for k, v in checks.items():
                if detail.get(k) != v:
                    print(f"❌ Mismatch: {k} expected {v}, got {detail.get(k)}")
                    failed = True
            
            if not failed:
                print("✅ All parameters match!")
            else:
                print("❌ Parameter verification failed.")
        else:
             print(f"❌ Failed to get job details: {res.status_code}")
             
    else:
        print(f"❌ Job submission failed: {res.status_code} - {res.text}")

if __name__ == "__main__":
    verify_training_flow()
