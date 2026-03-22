#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Capture scrolled-down job detail to show GPU list and cost table."""
import sys, io, time, json
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')
from playwright.sync_api import sync_playwright

REACT_URL = 'http://localhost:3000'
API_KEY = 'elk_f8a7843af78347b175db2b6f716109dc699520fe23d96e1d'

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

with sync_playwright() as p:
    # Refresh workers
    import sqlite3
    conn = sqlite3.connect('C:/Users/Virgilio/Desktop/projetos/elysium/elysium_local.db')
    conn.execute('UPDATE workers SET last_seen = ? WHERE worker_id IN (?, ?, ?, ?)',
        (time.time(), 'dc975d8e3d22', 'E2E_WORKER_1771361417', 'worker_gpu_3090_01', 'worker_a100_01'))
    conn.commit()
    conn.close()

    browser = p.chromium.launch(headless=True)
    ctx = browser.new_context(
        viewport={'width': 1920, 'height': 1200},
        device_scale_factor=2,
        color_scheme='light'
    )
    page = ctx.new_page()

    # Auth
    page.goto(REACT_URL)
    time.sleep(1)
    page.evaluate(f'() => localStorage.setItem("elysium-auth", {json.dumps(AUTH_STATE)})')
    page.reload()
    time.sleep(3)

    # Go to jobs, click first one
    page.goto(f'{REACT_URL}/jobs')
    time.sleep(2)
    page.locator('text=BERTimbau-large').first.click()
    time.sleep(4)

    # Take viewport screenshot
    page.screenshot(path='react_job_top.png')
    print('Saved react_job_top.png')

    # Scroll down to see cost + GPUs
    page.evaluate('window.scrollBy(0, 500)')
    time.sleep(1)
    page.screenshot(path='react_job_bottom.png')
    print('Saved react_job_bottom.png')

    # Full page
    page.screenshot(path='react_job_full.png', full_page=True)
    print('Saved react_job_full.png')

    browser.close()
    print('Done.')
