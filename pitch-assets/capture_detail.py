#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Capture job detail page screenshot."""
import sys, io, time
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

from playwright.sync_api import sync_playwright

BASE = 'http://127.0.0.1:5000'
EMAIL = 'demo@elysium.ai'
PASSWORD = 'demo123'
JOB_ID = 'API_1772064259_5b9121'

with sync_playwright() as p:
    browser = p.chromium.launch(headless=True)
    ctx = browser.new_context(
        viewport={'width': 1920, 'height': 1080},
        device_scale_factor=2,
        color_scheme='dark'
    )
    page = ctx.new_page()

    # Login
    print('Logging in...')
    page.goto(f'{BASE}/client/login')
    time.sleep(1)
    try:
        page.fill('input[name="email"], #email, input[type="email"]', EMAIL)
        page.fill('input[name="password"], #password, input[type="password"]', PASSWORD)
        page.click('button[type="submit"]')
        time.sleep(3)
    except Exception as e:
        print(f'Login form failed: {e}')

    url = page.url
    print(f'After login: {url}')

    # Try to navigate to job detail
    for path in [
        f'/client/jobs/{JOB_ID}',
        f'/client/job/{JOB_ID}',
        f'/client/dashboard/job/{JOB_ID}',
        f'/client/dashboard/{JOB_ID}',
    ]:
        print(f'Trying {path}...')
        page.goto(f'{BASE}{path}')
        time.sleep(2)
        current = page.url
        title = page.title()
        content = page.content()[:500]
        print(f'  URL: {current}, Title: {title}')
        if 'login' not in current and '404' not in content.lower():
            page.screenshot(path=f'screenshot_job_detail_real.png')
            print(f'  Saved screenshot!')
            break

    # Also try clicking View from dashboard
    print('Navigating to dashboard to click View...')
    page.goto(f'{BASE}/client/dashboard')
    time.sleep(2)

    # Look for View link
    view_links = page.locator('a:has-text("View"), button:has-text("View")')
    count = view_links.count()
    print(f'  Found {count} View links')
    if count > 0:
        view_links.first.click()
        time.sleep(2)
        page.screenshot(path='screenshot_job_detail_clicked.png')
        print(f'  URL after click: {page.url}')
        print('  Saved screenshot_job_detail_clicked.png')

    browser.close()
    print('Done.')
