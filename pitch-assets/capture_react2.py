#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Capture React dashboard screenshots — navigate via clicks to preserve SPA auth."""
import sys, io, time, json
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

from playwright.sync_api import sync_playwright

REACT_URL = 'http://localhost:3000'
API_KEY = 'elk_f8a7843af78347b175db2b6f716109dc699520fe23d96e1d'
JOB_ID = 'API_1772064259_5b9121'

AUTH_STATE = json.dumps({
    "state": {
        "token": API_KEY,
        "user": {
            "email": "demo@elysium.ai",
            "wallet_id": "ELYS-DEM00001",
            "balance": 100.0,
            "plan": "pro"
        }
    },
    "version": 0
})


def capture():
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        ctx = browser.new_context(
            viewport={'width': 1920, 'height': 1080},
            device_scale_factor=2,
            color_scheme='light'
        )
        page = ctx.new_page()

        # Log console messages for debugging
        page.on('console', lambda msg: print(f'  [console] {msg.type}: {msg.text}') if msg.type in ('error', 'warning') else None)

        # Set auth in localStorage
        print('Setting auth state...')
        page.goto(REACT_URL)
        time.sleep(1)
        page.evaluate(f'''() => {{
            localStorage.setItem("elysium-auth", {json.dumps(AUTH_STATE)});
        }}''')
        page.reload()
        time.sleep(3)

        # Check auth state
        auth = page.evaluate('() => localStorage.getItem("elysium-auth")')
        print(f'  Auth in localStorage: {auth[:100] if auth else "NONE"}...')
        print(f'  Current URL: {page.url}')

        # 1. Dashboard
        print('Capturing dashboard...')
        page.screenshot(path='react_dashboard.png')
        print('  Saved react_dashboard.png')

        # 2. Navigate to Jobs via sidebar click
        print('Navigating to Jobs via click...')
        try:
            jobs_link = page.locator('a[href="/jobs"], nav >> text=Jobs').first
            jobs_link.click()
            time.sleep(3)
        except:
            page.goto(f'{REACT_URL}/jobs')
            time.sleep(3)
        print(f'  URL: {page.url}')
        page.screenshot(path='react_jobs.png')
        print('  Saved react_jobs.png')

        # 3. Click on first job to get job detail
        print('Clicking on first job...')
        try:
            # Try clicking the job card/row
            job_card = page.locator('text=BERTimbau-large').first
            job_card.click()
            time.sleep(4)
            print(f'  URL after click: {page.url}')
            page.screenshot(path='react_job_detail.png')
            print('  Saved react_job_detail.png')
        except Exception as e:
            print(f'  Click failed: {e}')

        # Check if we're still on job detail or redirected to login
        if 'login' in page.url:
            print('  Redirected to login! Trying different approach...')
            # Debug: check what API response looks like
            page.goto(REACT_URL)
            time.sleep(1)
            page.evaluate(f'''() => {{
                localStorage.setItem("elysium-auth", {json.dumps(AUTH_STATE)});
            }}''')
            page.reload()
            time.sleep(2)

            # Try fetching the API directly
            result = page.evaluate(f'''async () => {{
                try {{
                    const res = await fetch("/api/v1/jobs/{JOB_ID}", {{
                        headers: {{ "X-API-Key": "{API_KEY}" }}
                    }});
                    return {{ status: res.status, body: await res.text() }};
                }} catch(e) {{
                    return {{ error: e.message }};
                }}
            }}''')
            print(f'  API test: {json.dumps(result)[:300]}')

            # Try job detail with direct navigation after re-auth
            page.evaluate(f'''() => {{
                localStorage.setItem("elysium-auth", {json.dumps(AUTH_STATE)});
            }}''')
            # Use React Router programmatic navigation instead of page.goto
            page.evaluate(f'''() => {{
                window.history.pushState({{}}, '', '/jobs/{JOB_ID}');
                window.dispatchEvent(new PopStateEvent('popstate'));
            }}''')
            time.sleep(4)
            print(f'  URL after pushState: {page.url}')
            page.screenshot(path='react_job_detail_v2.png')
            print('  Saved react_job_detail_v2.png')

        # Full page screenshot
        page.screenshot(path='react_job_detail_full.png', full_page=True)
        print('  Saved react_job_detail_full.png')

        # 4. Train page via sidebar
        print('Navigating to Train...')
        # Re-set auth and go back to dashboard first
        page.evaluate(f'''() => {{
            localStorage.setItem("elysium-auth", {json.dumps(AUTH_STATE)});
        }}''')
        page.goto(REACT_URL)
        time.sleep(3)
        try:
            train_link = page.locator('a[href="/train"], nav >> text=Train').first
            train_link.click()
            time.sleep(3)
        except:
            page.goto(f'{REACT_URL}/train')
            time.sleep(3)
        print(f'  URL: {page.url}')
        page.screenshot(path='react_train.png')
        print('  Saved react_train.png')

        browser.close()
        print('Done!')


if __name__ == '__main__':
    # Refresh workers
    import sqlite3
    conn = sqlite3.connect('C:/Users/Virgilio/Desktop/projetos/elysium/elysium_local.db')
    conn.execute('UPDATE workers SET last_seen = ? WHERE worker_id IN (?, ?, ?, ?)',
        (time.time(), 'dc975d8e3d22', 'E2E_WORKER_1771361417', 'worker_gpu_3090_01', 'worker_a100_01'))
    conn.commit()
    conn.close()
    print('Workers refreshed.')

    capture()
