#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Capture real screenshots of the Elysium platform:
1. Dashboard showing the BERTimbau job
2. SDK terminal output
"""
import sys, io, time
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

from playwright.sync_api import sync_playwright

BASE = 'http://127.0.0.1:5000'
EMAIL = 'demo@elysium.ai'
PASSWORD = 'demo123'


def capture_dashboard():
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        ctx = browser.new_context(
            viewport={'width': 1920, 'height': 1080},
            device_scale_factor=2,
            color_scheme='dark'
        )
        page = ctx.new_page()

        # 1. Login
        print('Logging in...')
        page.goto(f'{BASE}/client/login')
        time.sleep(2)

        # Take screenshot of login page
        page.screenshot(path='screenshot_login.png')
        print('  Saved screenshot_login.png')

        # Try to fill login form
        try:
            # Look for email/password fields
            email_field = page.locator('input[type="email"], input[name="email"], #email')
            if email_field.count() > 0:
                email_field.first.fill(EMAIL)

            pwd_field = page.locator('input[type="password"], input[name="password"], #password')
            if pwd_field.count() > 0:
                pwd_field.first.fill(PASSWORD)

            # Click login button
            login_btn = page.locator('button[type="submit"], button:has-text("Sign In"), button:has-text("Login"), button:has-text("Entrar")')
            if login_btn.count() > 0:
                login_btn.first.click()
                time.sleep(3)
        except Exception as e:
            print(f'  Login form interaction failed: {e}')

        # Try auto_register + direct cookie approach
        print('Setting auth cookie...')
        import requests
        # Login via API to get session
        sess = requests.Session()
        r = sess.post(f'{BASE}/api/auth/login', json={'email': EMAIL, 'password': PASSWORD})
        print(f'  API login: {r.status_code} {r.text[:100]}')

        # If login fails, try auto_register then use API key directly
        API_KEY = 'elk_f8a7843af78347b175db2b6f716109dc699520fe23d96e1d'

        # Set cookies from session
        for cookie in sess.cookies:
            ctx.add_cookies([{
                'name': cookie.name,
                'value': cookie.value,
                'domain': '127.0.0.1',
                'path': '/'
            }])

        # Also try setting API key in localStorage for the React app
        page.goto(f'{BASE}/client/login')
        time.sleep(1)
        page.evaluate(f'''() => {{
            localStorage.setItem("elysium_api_key", "{API_KEY}");
            localStorage.setItem("api_key", "{API_KEY}");
            localStorage.setItem("user_email", "{EMAIL}");
        }}''')

        # 2. Navigate to dashboard
        print('Navigating to dashboard...')
        page.goto(f'{BASE}/client/dashboard')
        time.sleep(3)
        page.screenshot(path='screenshot_dashboard_1.png')
        print('  Saved screenshot_dashboard_1.png')

        # Try the React dashboard on port 3000 with API key
        print('Trying React dashboard on :3000...')
        page2 = ctx.new_page()
        page2.goto('http://127.0.0.1:3000')
        time.sleep(2)

        # Set API key in localStorage
        page2.evaluate(f'''() => {{
            localStorage.setItem("elysium_api_key", "{API_KEY}");
            localStorage.setItem("api_key", "{API_KEY}");
            localStorage.setItem("user_email", "{EMAIL}");
        }}''')
        page2.reload()
        time.sleep(3)
        page2.screenshot(path='screenshot_react_dashboard.png')
        print('  Saved screenshot_react_dashboard.png')

        # Navigate to jobs
        try:
            page2.goto('http://127.0.0.1:3000/jobs')
            time.sleep(2)
            page2.screenshot(path='screenshot_react_jobs.png')
            print('  Saved screenshot_react_jobs.png')
        except:
            pass

        # Navigate to training page
        try:
            page2.goto('http://127.0.0.1:3000/training')
            time.sleep(2)
            page2.screenshot(path='screenshot_react_training.png')
            print('  Saved screenshot_react_training.png')
        except:
            pass

        browser.close()
        print('Browser closed.')


def capture_sdk_terminal():
    """Run SDK and capture output."""
    import subprocess

    SDK_SCRIPT = '''
import elysium_sdk as elysium

# Configure
print(">>> import elysium_sdk as elysium")
print(">>> elysium.configure(api_key='elk_f8a7...')")
client = elysium.configure(
    api_key="elk_f8a7843af78347b175db2b6f716109dc699520fe23d96e1d",
    base_url="http://127.0.0.1:5000"
)
print(f"Connected to Elysium at http://127.0.0.1:5000")
print()

# List jobs
print(">>> client.jobs()")
jobs = client.jobs()
for j in jobs:
    print(f"  Job {j.job_id} | {j.model} | {j.status}")
print()

# Show job details
if jobs:
    j = jobs[-1]
    print(f">>> job = client.get_job('{j.job_id}')")
    print(f"Model:     {j.model}")
    print(f"Status:    {j.status}")
    print(f"Method:    {j.training_method}")
    print(f"LoRA:      r={j.lora_r}, alpha={j.lora_alpha}")
    print(f"Epochs:    {j.epochs}")
    print(f"Max Steps: {j.max_steps}")
    print(f"LR:        {j.learning_rate}")
    print(f"Dataset:   {j.dataset or j.hf_dataset_id or 'N/A'}")
'''

    result = subprocess.run(
        [sys.executable, '-c', SDK_SCRIPT],
        capture_output=True, text=True, timeout=30,
        env={**__import__('os').environ, 'PYTHONIOENCODING': 'utf-8'}
    )

    output = result.stdout + result.stderr
    print('SDK Output:')
    print(output)

    # Save to file
    with open('sdk_terminal_output.txt', 'w', encoding='utf-8') as f:
        f.write(output)
    print('Saved sdk_terminal_output.txt')


if __name__ == '__main__':
    print('=== Capturing SDK terminal ===')
    capture_sdk_terminal()
    print()
    print('=== Capturing dashboard screenshots ===')
    capture_dashboard()
    print('Done!')
