#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Capture real screenshots from the React dashboard on port 3000."""
import sys, io, time, json
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

from playwright.sync_api import sync_playwright

REACT_URL = 'http://localhost:3000'
API_KEY = 'elk_f8a7843af78347b175db2b6f716109dc699520fe23d96e1d'
JOB_ID = 'API_1772064259_5b9121'

# Auth state matching Zustand persist format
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

        # Set auth in localStorage before navigating
        print('Setting auth state...')
        page.goto(REACT_URL)
        time.sleep(2)
        page.evaluate(f'''() => {{
            localStorage.setItem("elysium-auth", {json.dumps(AUTH_STATE)});
        }}''')
        page.reload()
        time.sleep(3)

        # 1. Dashboard / Home
        print('Capturing dashboard...')
        page.goto(f'{REACT_URL}/')
        time.sleep(3)
        page.screenshot(path='react_dashboard.png')
        print('  Saved react_dashboard.png')

        # 2. Jobs list
        print('Capturing jobs list...')
        page.goto(f'{REACT_URL}/jobs')
        time.sleep(3)
        page.screenshot(path='react_jobs.png')
        print('  Saved react_jobs.png')

        # 3. Job detail page (the main one for slide 14)
        print(f'Capturing job detail ({JOB_ID})...')
        page.goto(f'{REACT_URL}/jobs/{JOB_ID}')
        time.sleep(3)
        page.screenshot(path='react_job_detail.png')
        print('  Saved react_job_detail.png')

        # Take a full-page screenshot too
        page.screenshot(path='react_job_detail_full.png', full_page=True)
        print('  Saved react_job_detail_full.png')

        # 4. New Training page
        print('Capturing new training page...')
        page.goto(f'{REACT_URL}/train')
        time.sleep(3)
        page.screenshot(path='react_train.png')
        print('  Saved react_train.png')

        browser.close()
        print('Done!')


if __name__ == '__main__':
    # First refresh workers so they show as active
    import sqlite3
    conn = sqlite3.connect('C:/Users/Virgilio/Desktop/projetos/elysium/elysium_local.db')
    conn.execute('UPDATE workers SET last_seen = ? WHERE worker_id IN (?, ?, ?, ?)',
        (time.time(), 'dc975d8e3d22', 'E2E_WORKER_1771361417', 'worker_gpu_3090_01', 'worker_a100_01'))
    conn.commit()
    conn.close()
    print('Workers refreshed.')

    capture()
