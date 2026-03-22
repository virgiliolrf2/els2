"""Generate updated Slide 10 chart with verified NVIDIA specs."""
import matplotlib.pyplot as plt
import matplotlib.patches as mpatches
import numpy as np

# ── Dark theme matching slide deck ──
BG_COLOR = '#0f1117'
TEXT_COLOR = '#e0e0e0'
H100_COLOR = '#5b9bd5'    # Blue
RTX_COLOR = '#2ecc71'     # Green
BADGE_COLOR = '#f0c040'   # Gold
BADGE_TEXT = '#1a1a2e'

# ── Verified data (NVIDIA datasheets, confirmed by Gemini) ──
categories = [
    'Memória\nTotal (GB)',
    'FP16 Tensor\nDense (TFLOPS)',
    'FP16 Tensor\nSparse (TFLOPS)',
    'FP32 Shader\n(TFLOPS)',
    'Custo/hora\n(USD)',
]

h100_vals  = [80,    989,    1979,   67,    3.93]
rtx_vals   = [192,   1322,   2642,   661,   3.92]
multipliers = ['2.4x', '1.3x', '1.3x', '9.9x', None]

# ── Figure setup ──
fig, ax = plt.subplots(figsize=(16.5, 7.2), dpi=180)
fig.patch.set_facecolor(BG_COLOR)
ax.set_facecolor(BG_COLOR)

x = np.arange(len(categories))
bar_w = 0.32
gap = 0.04

bars_h = ax.bar(x - bar_w/2 - gap/2, h100_vals, bar_w,
                color=H100_COLOR, edgecolor='none', zorder=3, alpha=0.92)
bars_r = ax.bar(x + bar_w/2 + gap/2, rtx_vals, bar_w,
                color=RTX_COLOR, edgecolor='none', zorder=3, alpha=0.92)

# ── Value labels on bars ──
def fmt_val(v, i):
    if i == 4:
        return f'${v:.2f}'
    if v >= 1000:
        return f'{v:,.0f}'
    return str(int(v))

for i, (bh, br) in enumerate(zip(bars_h, bars_r)):
    hv, rv = h100_vals[i], rtx_vals[i]
    y_offset = max(hv, rv) * 0.03

    ax.text(bh.get_x() + bh.get_width()/2, bh.get_height() + y_offset,
            fmt_val(hv, i), ha='center', va='bottom',
            fontsize=11, fontweight='bold', color=H100_COLOR, zorder=5)
    ax.text(br.get_x() + br.get_width()/2, br.get_height() + y_offset,
            fmt_val(rv, i), ha='center', va='bottom',
            fontsize=11, fontweight='bold', color=RTX_COLOR, zorder=5)

# ── Multiplier badges ──
for i, mult in enumerate(multipliers):
    if mult is None:
        continue
    # Position badge between the two bars, slightly above the taller one
    badge_y = max(h100_vals[i], rtx_vals[i]) * 0.55
    badge_x = x[i] + bar_w + gap + 0.22

    bbox = dict(boxstyle='round,pad=0.25', facecolor=BADGE_COLOR,
                edgecolor='none', alpha=0.95)
    ax.text(badge_x, badge_y, mult, ha='center', va='center',
            fontsize=9.5, fontweight='bold', color=BADGE_TEXT,
            bbox=bbox, zorder=6)

# ── Axes styling ──
ax.set_xticks(x)
ax.set_xticklabels(categories, fontsize=11, color=TEXT_COLOR, fontweight='medium')
ax.set_yticks([])
ax.spines['top'].set_visible(False)
ax.spines['right'].set_visible(False)
ax.spines['left'].set_visible(False)
ax.spines['bottom'].set_color('#333')
ax.tick_params(axis='x', colors=TEXT_COLOR, length=0, pad=8)

# Remove y-axis gridlines — keep it clean
ax.set_axisbelow(True)

# ── Legend ──
legend_h = mpatches.Patch(color=H100_COLOR, label='1x H100 SXM')
legend_r = mpatches.Patch(color=RTX_COLOR, label='8x RTX 4090')
leg = ax.legend(handles=[legend_h, legend_r], loc='upper left',
                fontsize=11, frameon=True, facecolor='#1a1f2e',
                edgecolor='#333', labelcolor=TEXT_COLOR,
                handlelength=1.5, handleheight=1.2)

# ── Footer note ──
footer = (
    "Pelo mesmo preço ($3.93/hr): 2.4x mais memória, 1.3x mais TFLOPS FP16 (Dense e Sparse), 9.9x mais TFLOPS FP32.\n"
    "A H100 vence em NVLink (900 GB/s vs internet), mas com DiLoCo + Top-K, o overhead fica em 10-20%."
)
fig.text(0.5, 0.02, footer, ha='center', va='bottom',
         fontsize=9, color='#88aacc', style='italic')

# ── Add subtle y gridlines for readability ──
# Compute a nice max for reference
y_max = max(max(h100_vals[:-1]), max(rtx_vals[:-1]))  # exclude cost
ax.set_ylim(0, y_max * 1.18)

plt.tight_layout(rect=[0.01, 0.08, 0.99, 0.98])
out = 'pitch-assets/slide10_chart_updated.png'
plt.savefig(out, facecolor=BG_COLOR, dpi=180)
plt.close()
print(f'Saved: {out}')
