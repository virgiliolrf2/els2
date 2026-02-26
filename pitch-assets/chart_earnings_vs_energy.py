"""
Elysium — RTX 4090 Earnings vs Energy Cost Chart
Generates a professional chart for pitch materials.
"""
import matplotlib.pyplot as plt
import matplotlib.ticker as mticker
import numpy as np

# ── Data from Elysium codebase ──────────────────────────────
GPU_NAME = "RTX 4090"
ELYS_RATE_PER_HOUR = 0.80        # ELYS/hr (services/state.py:68)
PLATFORM_FEE = 0.10              # 10% (services/job_executor.py:327)
WORKER_RATE = ELYS_RATE_PER_HOUR * (1 - PLATFORM_FEE)  # 0.72 ELYS/hr

# USD equivalent: Pro plan charges $0.45/GPU-hr; worker gets 90%
USER_PAYS_PER_HOUR = 0.45        # Pro plan overage (routes/billing.py)
WORKER_USD_PER_HOUR = USER_PAYS_PER_HOUR * (1 - PLATFORM_FEE)  # $0.405/hr

# RTX 4090 power consumption during ML training
GPU_POWER_WATTS = 350            # ~350W average under training load (TDP=450W)
GPU_POWER_KWH = GPU_POWER_WATTS / 1000  # 0.35 kWh

# Electricity tariffs (USD/kWh) — different scenarios
TARIFFS = {
    "Brasil - Residencial\n(R$0.70/kWh)":   0.14,
    "Brasil - Bandeira Verde\n(R$0.50/kWh)": 0.10,
    "EUA - Média\n($0.13/kWh)":              0.13,
    "Europa - Média\n(€0.28/kWh)":           0.30,
}

HOURS_PER_DAY = 24
DAYS = 30
TOTAL_HOURS = HOURS_PER_DAY * DAYS  # 720 hours/month

# ── Calculations ────────────────────────────────────────────
monthly_earning = WORKER_USD_PER_HOUR * TOTAL_HOURS

energy_costs = {}
for label, rate in TARIFFS.items():
    cost_per_hour = GPU_POWER_KWH * rate
    energy_costs[label] = cost_per_hour * TOTAL_HOURS

# ── Chart Style ─────────────────────────────────────────────
plt.style.use('dark_background')
fig, axes = plt.subplots(1, 2, figsize=(16, 7), gridspec_kw={'width_ratios': [1.2, 1]})
fig.patch.set_facecolor('#0d1117')

# Brand colors
BRAND_GREEN = '#10B981'
BRAND_CYAN  = '#06B6D4'
BRAND_GRADIENT = ['#10B981', '#34D399', '#06B6D4', '#0EA5E9']
ENERGY_COLOR = '#EF4444'
PROFIT_COLOR = '#10B981'
BAR_COLORS = ['#f59e0b', '#fb923c', '#3b82f6', '#8b5cf6']

# ═══════════════════════════════════════════════════════════
# LEFT PANEL: Monthly Cumulative (Line Chart)
# ═══════════════════════════════════════════════════════════
ax1 = axes[0]
days_range = np.arange(0, DAYS + 1)
hours_range = days_range * HOURS_PER_DAY

# Earnings line
earnings_cumulative = WORKER_USD_PER_HOUR * hours_range
ax1.plot(days_range, earnings_cumulative, color=BRAND_GREEN, linewidth=2.5,
         label=f'Receita Elysium ({GPU_NAME})', zorder=5)
ax1.fill_between(days_range, 0, earnings_cumulative, alpha=0.08, color=BRAND_GREEN)

# Energy cost lines
for (label, rate), color in zip(TARIFFS.items(), BAR_COLORS):
    cost_per_hour = GPU_POWER_KWH * rate
    cost_cumulative = cost_per_hour * hours_range
    short_label = label.split('\n')[0]
    ax1.plot(days_range, cost_cumulative, color=color, linewidth=1.8,
             linestyle='--', label=f'Energia - {short_label}', alpha=0.85)

# Profit zone (fill between earnings and worst-case energy)
worst_energy = GPU_POWER_KWH * max(TARIFFS.values()) * hours_range
ax1.fill_between(days_range, worst_energy, earnings_cumulative,
                 alpha=0.12, color=BRAND_GREEN, label='Lucro líquido')

ax1.set_xlabel('Dias de operação', fontsize=12, color='#9ca3af')
ax1.set_ylabel('USD acumulado ($)', fontsize=12, color='#9ca3af')
ax1.set_title(f'Receita vs Custo Energético — {GPU_NAME} (24/7)',
              fontsize=14, fontweight='bold', color='white', pad=15)
ax1.legend(loc='upper left', fontsize=9, framealpha=0.3, edgecolor='#374151')
ax1.set_xlim(0, DAYS)
ax1.set_ylim(0, monthly_earning * 1.1)
ax1.grid(True, alpha=0.15, color='#374151')
ax1.tick_params(colors='#9ca3af')
for spine in ax1.spines.values():
    spine.set_color('#1f2937')

# Add final values annotation
ax1.annotate(f'${monthly_earning:.0f}',
             xy=(DAYS, monthly_earning), fontsize=11, fontweight='bold',
             color=BRAND_GREEN, ha='right', va='bottom')

# ═══════════════════════════════════════════════════════════
# RIGHT PANEL: Monthly Summary (Bar Chart)
# ═══════════════════════════════════════════════════════════
ax2 = axes[1]

categories = list(energy_costs.keys())
costs = list(energy_costs.values())
profits = [monthly_earning - c for c in costs]
margins = [(p / monthly_earning) * 100 for p in profits]

x = np.arange(len(categories))
bar_width = 0.35

# Stacked bars: energy (bottom) + profit (top) = total earning
bars_energy = ax2.bar(x, costs, bar_width * 2, color=ENERGY_COLOR, alpha=0.8,
                       label='Custo energia', edgecolor='#991b1b', linewidth=0.5)
bars_profit = ax2.bar(x, profits, bar_width * 2, bottom=costs, color=PROFIT_COLOR,
                       alpha=0.8, label='Lucro líquido', edgecolor='#065f46', linewidth=0.5)

# Add value labels
for i, (c, p, m) in enumerate(zip(costs, profits, margins)):
    # Energy cost label
    ax2.text(i, c / 2, f'${c:.0f}', ha='center', va='center',
             fontsize=9, fontweight='bold', color='white')
    # Profit label
    ax2.text(i, c + p / 2, f'${p:.0f}', ha='center', va='center',
             fontsize=10, fontweight='bold', color='white')
    # Margin label on top
    ax2.text(i, c + p + 8, f'{m:.0f}% margem', ha='center', va='bottom',
             fontsize=8, color='#9ca3af', style='italic')

# Earning reference line
ax2.axhline(y=monthly_earning, color=BRAND_CYAN, linewidth=1, linestyle=':',
            alpha=0.5, label=f'Receita total: ${monthly_earning:.0f}/mês')

ax2.set_ylabel('USD / mês', fontsize=12, color='#9ca3af')
ax2.set_title(f'Lucro Mensal por Cenário ({GPU_NAME}, 24/7)',
              fontsize=14, fontweight='bold', color='white', pad=15)
ax2.set_xticks(x)
ax2.set_xticklabels([l.replace('\n', '\n') for l in categories],
                     fontsize=8, color='#9ca3af', ha='center')
ax2.legend(loc='upper right', fontsize=9, framealpha=0.3, edgecolor='#374151')
ax2.set_ylim(0, monthly_earning * 1.25)
ax2.grid(True, axis='y', alpha=0.15, color='#374151')
ax2.tick_params(colors='#9ca3af')
for spine in ax2.spines.values():
    spine.set_color('#1f2937')

# ═══════════════════════════════════════════════════════════
# Footer with key metrics
# ═══════════════════════════════════════════════════════════
fig.text(0.5, 0.01,
         f'RTX 4090  ·  {GPU_POWER_WATTS}W carga média  ·  '
         f'Taxa Elysium: {ELYS_RATE_PER_HOUR} ELYS/hr  ·  '
         f'Worker recebe: ${WORKER_USD_PER_HOUR:.3f}/hr (90% da receita)  ·  '
         f'Operação 24/7 = 720 hrs/mês',
         ha='center', fontsize=9, color='#6b7280', style='italic')

plt.tight_layout(rect=[0, 0.04, 1, 1])

output_path = "pitch-assets/elysium_4090_earnings_vs_energy.png"
plt.savefig(output_path, dpi=200, bbox_inches='tight',
            facecolor='#0d1117', edgecolor='none')
print(f"Chart saved to: {output_path}")

# Also show summary table
print(f"\n{'='*60}")
print(f"  ELYSIUM — RTX 4090 — Resumo Financeiro Mensal (24/7)")
print(f"{'='*60}")
print(f"  Receita bruta:  ${monthly_earning:.2f}/mês ({WORKER_USD_PER_HOUR:.3f}/hr)")
print(f"  Taxa plataforma: {PLATFORM_FEE*100:.0f}%")
print(f"  Consumo GPU:    {GPU_POWER_WATTS}W médios")
print(f"{'-'*60}")
for label, cost in energy_costs.items():
    profit = monthly_earning - cost
    margin = (profit / monthly_earning) * 100
    short = label.split('\n')[0]
    print(f"  {short:30s} Energia: ${cost:6.2f}  Lucro: ${profit:6.2f}  ({margin:.0f}%)")
print(f"{'='*60}")

plt.show()
