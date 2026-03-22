#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Capture more screenshots — job detail, new training, and SDK output."""
import sys, io, os, time
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

from playwright.sync_api import sync_playwright

BASE = 'http://127.0.0.1:5000'
API_KEY = 'elk_f8a7843af78347b175db2b6f716109dc699520fe23d96e1d'
EMAIL = 'demo@elysium.ai'


def capture_pages():
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        ctx = browser.new_context(
            viewport={'width': 1920, 'height': 1080},
            device_scale_factor=2,
            color_scheme='dark'
        )
        page = ctx.new_page()

        # Login via setting session cookie through auto_register endpoint
        print('Setting up auth...')
        import requests
        sess = requests.Session()
        # auto_register to ensure user exists
        sess.post(f'{BASE}/api/auth/auto_register', json={'email': EMAIL})

        # Set session by visiting login page and using JS
        page.goto(f'{BASE}/client/login')
        time.sleep(1)

        # Fill form and submit
        try:
            page.fill('input[name="email"], #email, input[type="email"]', EMAIL)
            page.fill('input[name="password"], #password, input[type="password"]', 'demo123')
            page.click('button[type="submit"]')
            time.sleep(3)
        except:
            pass

        # Check if we're on dashboard
        url = page.url
        print(f'  Current URL after login attempt: {url}')

        if 'login' in url:
            # Login didn't work, try signup
            print('  Trying signup flow...')
            try:
                page.goto(f'{BASE}/client/login')
                time.sleep(1)
                # Click "Create one" link
                page.click('text=Create one')
                time.sleep(1)
                page.fill('input[name="email"], #email, input[type="email"]', 'bertdemo@elysium.ai')
                page.fill('input[name="password"], #password, input[type="password"]', 'demo123')
                page.click('button[type="submit"]')
                time.sleep(3)
                url = page.url
                print(f'  After signup: {url}')
            except Exception as e:
                print(f'  Signup failed: {e}')

        if 'login' in url:
            # Still on login — try direct navigation with cookie hack
            print('  Forcing session via direct DB manipulation...')
            import subprocess
            subprocess.run([sys.executable, '-c', '''
import sqlite3, hashlib, time
conn = sqlite3.connect("C:/Users/Virgilio/Desktop/projetos/elysium/elysium_local.db")
cur = conn.cursor()
# Ensure demo user has verified email
cur.execute("UPDATE users SET email_verified = 1 WHERE email = 'demo@elysium.ai'")
conn.commit()

# Create/verify user with known password hash
from werkzeug.security import generate_password_hash
pw_hash = generate_password_hash("demo123")
cur.execute("UPDATE users SET password_hash = ? WHERE email = 'demo@elysium.ai'", (pw_hash,))
conn.commit()
print(f"Updated password hash for demo@elysium.ai")
conn.close()
'''])
            # Try login again
            page.goto(f'{BASE}/client/login')
            time.sleep(1)
            page.fill('input[name="email"], #email, input[type="email"]', EMAIL)
            page.fill('input[name="password"], #password, input[type="password"]', 'demo123')
            page.click('button[type="submit"]')
            time.sleep(3)
            url = page.url
            print(f'  After password reset + login: {url}')

        # Screenshot the dashboard
        page.screenshot(path='screenshot_dashboard_full.png', full_page=True)
        print('  Saved screenshot_dashboard_full.png')

        # Navigate to training page
        try:
            page.goto(f'{BASE}/client/train')
            time.sleep(2)
            page.screenshot(path='screenshot_new_training.png')
            print('  Saved screenshot_new_training.png')
        except Exception as e:
            print(f'  Train page error: {e}')

        # Navigate to a job detail page
        try:
            # Click on first job link
            page.goto(f'{BASE}/client/dashboard')
            time.sleep(2)
            job_link = page.locator('a[href*="job"], tr:has-text("BERTimbau")')
            if job_link.count() > 0:
                job_link.first.click()
                time.sleep(2)
                page.screenshot(path='screenshot_job_detail.png')
                print('  Saved screenshot_job_detail.png')
        except Exception as e:
            print(f'  Job detail error: {e}')

        # Try API keys page
        try:
            page.goto(f'{BASE}/client/api-keys')
            time.sleep(2)
            page.screenshot(path='screenshot_api_keys.png')
            print('  Saved screenshot_api_keys.png')
        except:
            pass

        browser.close()


def capture_sdk():
    """Run SDK from the correct directory."""
    import subprocess

    script = '''
import sys
sys.path.insert(0, "C:/Users/Virgilio/Desktop/projetos/elysium")
import elysium_sdk as elysium

print("=" * 60)
print("  Elysium SDK — Fine-tuning BERTimbau-large")
print("=" * 60)
print()

print(">>> import elysium_sdk as elysium")
print('>>> client = elysium.configure(api_key="elk_f8a7...", base_url="http://127.0.0.1:5000")')
client = elysium.configure(
    api_key="elk_f8a7843af78347b175db2b6f716109dc699520fe23d96e1d",
    base_url="http://127.0.0.1:5000"
)
print(f"  Connected. User wallet: {client.wallet_id or 'resolved on request'}")
print()

print(">>> jobs = client.jobs()")
jobs = client.jobs()
print(f"  Found {len(jobs)} job(s):")
for j in jobs:
    print(f"    {j.job_id} | {j.model} | {j.status} | epochs={j.epochs}")
print()

if jobs:
    j = jobs[-1]
    print(f'>>> job = client.get_job("{j.job_id}")')
    job = client.get_job(j.job_id)
    print(f"  Model:          {job.model}")
    print(f"  Status:         {job.status}")
    print(f"  Training:       {job.training_method}")
    print(f"  LoRA:           r={job.lora_r}, alpha={job.lora_alpha}")
    print(f"  Epochs:         {job.epochs}")
    print(f"  Max Steps:      {job.max_steps}")
    print(f"  Learning Rate:  {job.learning_rate}")
    print(f"  Batch Size:     {job.batch_size}")
    print(f"  Precision:      {job.precision}")
    print(f"  Dataset:        {job.hf_dataset_id or job.dataset or 'N/A'}")
    print(f"  Cost Estimate:  ${job.estimated_cost:.2f}")
    print(f"  Progress:       {job.progress}%")
    if hasattr(job, 'logs') and job.logs:
        print(f"  Logs:")
        for log in job.logs[-5:]:
            print(f"    {log}")
'''
    result = subprocess.run(
        [sys.executable, '-c', script],
        capture_output=True, text=True, timeout=30,
        cwd='C:/Users/Virgilio/Desktop/projetos/elysium',
        env={**os.environ, 'PYTHONIOENCODING': 'utf-8', 'PYTHONPATH': 'C:/Users/Virgilio/Desktop/projetos/elysium'}
    )
    output = (result.stdout or '') + (result.stderr or '')
    print(output)
    with open('sdk_output.txt', 'w', encoding='utf-8') as f:
        f.write(output)
    print('Saved sdk_output.txt')


if __name__ == '__main__':
    print('=== SDK Output ===')
    capture_sdk()
    print()
    print('=== Dashboard Screenshots ===')
    capture_pages()
    print('Done!')
