"""
Billing HTML template placeholder.
The actual template is still defined in elysium_master.py (CLIENT_BILLING_TEMPLATE).
This module will be populated when templates are fully extracted.
"""

CLIENT_BILLING_TEMPLATE = """
<!DOCTYPE html>
<html><head><title>Billing - Elysium</title>
<script src="https://cdn.tailwindcss.com"></script>
</head>
<body class="bg-slate-50 p-8">
<div class="max-w-4xl mx-auto">
<h1 class="text-2xl font-bold mb-4">Billing</h1>
<p class="text-slate-500">Billing page - redirecting to main billing interface.</p>
<script>window.location.href = '/client/billing';</script>
</div>
</body></html>
"""
