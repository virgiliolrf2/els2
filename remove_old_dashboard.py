#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Remove old Flask-served HTML dashboard from elysium_master.py.
Keeps: /api/client/* JSON endpoints (used by React dashboard).
Removes: /client/* HTML routes + all CLIENT_*_TEMPLATE constants.
"""
import re

INPUT = 'elysium_master.py'
OUTPUT = 'elysium_master.py'  # overwrite in place
BACKUP = 'elysium_master.py.bak'

with open(INPUT, 'r', encoding='utf-8') as f:
    lines = f.readlines()

print(f'Original: {len(lines)} lines')

# Save backup
with open(BACKUP, 'w', encoding='utf-8') as f:
    f.writelines(lines)
print(f'Backup saved to {BACKUP}')

# ── Step 1: Find and mark template constant ranges ──
# Templates are multi-line strings: CLIENT_*_TEMPLATE = """ ... """
# or CLIENT_*_TEMPLATE = ''' ... '''

templates_to_remove = [
    'CLIENT_LOGIN_TEMPLATE',
    'CLIENT_DASHBOARD_TEMPLATE',
    'CLIENT_UPLOAD_TEMPLATE',
    'CLIENT_TRAIN_TEMPLATE',
    'CLIENT_JOB_TEMPLATE',
    'CLIENT_BILLING_TEMPLATE',
    'CLIENT_APIKEYS_TEMPLATE',
    'CLIENT_PRICING_TEMPLATE',
]

remove_ranges = []  # list of (start, end) line indices (0-based, inclusive)

for tname in templates_to_remove:
    for i, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith(f'{tname} = ') or stripped.startswith(f'{tname}='):
            start = i
            # Detect quote type
            if '"""' in line:
                quote = '"""'
            elif "'''" in line:
                quote = "'''"
            else:
                continue

            # Find closing quote
            # The opening line has the first triple quote after =
            # Check if it closes on the same line (unlikely for templates)
            after_open = line.split(f'= {quote}', 1)
            if len(after_open) > 1 and quote in after_open[1]:
                # Single line template (unlikely)
                remove_ranges.append((start, start))
                print(f'  {tname}: line {start+1} (single line)')
                break

            # Find the closing triple quote
            for j in range(i + 1, len(lines)):
                if quote in lines[j] and lines[j].strip().endswith(quote) or lines[j].strip() == quote:
                    remove_ranges.append((start, j))
                    print(f'  {tname}: lines {start+1}-{j+1} ({j-start+1} lines)')
                    break
            break

# ── Step 2: Find and mark HTML route handler ranges ──
# These are the /client/* routes that render HTML templates

html_routes = [
    ('/client', '/client/dashboard', 'client_dashboard'),
    ('/client/login', None, 'client_login'),
    ('/client/upload', None, 'client_upload'),
    ('/client/train', None, 'client_train'),
    ('/client/jobs/', None, 'client_job_detail'),
    ('/client/api-keys', None, 'client_api_keys'),
    ('/client/billing', None, 'client_billing'),
    ('/client/pricing', None, 'client_pricing'),
]

for route_info in html_routes:
    route_path = route_info[0]
    func_name = route_info[2]

    for i, line in enumerate(lines):
        stripped = line.strip()
        # Match @app.route('/client...') decorator
        if stripped.startswith('@app.route(') and f"'{route_path}'" in stripped:
            # Check it's not an /api/client/ route
            if '/api/' in stripped:
                continue

            start = i
            # Find the end of the function
            # Look for the next @app.route or def at the same indentation level
            # The decorator + def + body
            in_function = False
            end = i
            for j in range(i + 1, min(i + 100, len(lines))):
                l = lines[j]
                if l.strip().startswith('def '):
                    in_function = True
                    continue
                if in_function:
                    # Function body continues until next def at indent 0 or @app.route at indent 0
                    if (l.strip().startswith('@app.route') or
                        (l.strip().startswith('def ') and not l.startswith(' ')) or
                        (l.strip().startswith('#') and not l.startswith(' ') and j > i + 5) or
                        (l.strip() and not l.startswith(' ') and not l.startswith('\t') and j > i + 3 and not l.strip().startswith('#') and not l.strip().startswith('@'))):
                        end = j - 1
                        break
                    end = j

            # Remove blank lines at end
            while end > start and not lines[end].strip():
                end -= 1

            # Check if there are additional @app.route decorators before the def
            # (e.g., @app.route('/client') + @app.route('/client/dashboard'))
            if start > 0 and lines[start - 1].strip().startswith('@app.route'):
                start = start - 1

            remove_ranges.append((start, end))
            print(f'  Route {route_path}: lines {start+1}-{end+1} ({end-start+1} lines)')
            break

# ── Step 3: Merge overlapping ranges and sort ──
remove_ranges.sort()
merged = []
for start, end in remove_ranges:
    if merged and start <= merged[-1][1] + 2:  # allow 1-line gap
        merged[-1] = (merged[-1][0], max(merged[-1][1], end))
    else:
        merged.append((start, end))

print(f'\nMerged ranges to remove: {len(merged)}')
total_removed = sum(end - start + 1 for start, end in merged)
print(f'Total lines to remove: {total_removed}')

# ── Step 4: Remove the lines ──
remove_set = set()
for start, end in merged:
    for i in range(start, end + 1):
        remove_set.add(i)

new_lines = [line for i, line in enumerate(lines) if i not in remove_set]

print(f'New file: {len(new_lines)} lines (removed {len(lines) - len(new_lines)})')

# ── Step 5: Write output ──
with open(OUTPUT, 'w', encoding='utf-8') as f:
    f.writelines(new_lines)

print(f'Saved to {OUTPUT}')
print('Done!')
