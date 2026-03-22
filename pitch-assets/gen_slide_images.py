#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Generate professional images for Slides 6 (ARQUITETURA) and 10 (COMPUTE),
then replace the messy shape-based content with clean images in the PPTX.
"""
import sys, io
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import matplotlib.patches as mpatches
from matplotlib.patches import FancyBboxPatch, FancyArrowPatch
import numpy as np

# ─── DESIGN TOKENS ──────────────────────────────────────────────────
BG       = '#0D1117'
CARD_BG  = '#161B22'
CARD_BG2 = '#21262D'
GREEN    = '#10B981'
GREEN_L  = '#34D399'
CYAN     = '#06B6D4'
BLUE     = '#58A6FF'
RED      = '#F85149'
YELLOW   = '#F0C030'
ORANGE   = '#F97316'
WHITE    = '#F0F6FC'
GRAY     = '#8B949E'
DARK_G   = '#484F58'
BORDER   = '#30363D'

# ═══════════════════════════════════════════════════════════════════════
#  IMAGE 1: COMPUTE — H100 vs 8x RTX 4090 bar chart
# ═══════════════════════════════════════════════════════════════════════
def gen_compute_chart():
    fig, ax = plt.subplots(figsize=(11.5, 5.0), dpi=200)
    fig.patch.set_facecolor(BG)
    ax.set_facecolor(BG)

    categories = ['Memória Total\n(GB)', 'TFLOPS FP16', 'TFLOPS FP32', 'Custo/hora\n(USD)']
    h100_vals  = [80,    989,  67,   3.93]
    rtx_vals   = [192,   1320, 660,  3.92]

    # Normalize for visual — we'll show actual values as labels
    # Use separate axes for cost since scale is different
    x = np.arange(len(categories))
    width = 0.32

    bars1 = ax.bar(x - width/2, h100_vals, width, color=BLUE, alpha=0.9,
                   edgecolor='#3B82F6', linewidth=0.8, label='1x H100 SXM', zorder=3)
    bars2 = ax.bar(x + width/2, rtx_vals, width, color=GREEN, alpha=0.9,
                   edgecolor='#059669', linewidth=0.8, label='8x RTX 4090', zorder=3)

    # Value labels on bars
    for bar, val in zip(bars1, h100_vals):
        label = f'{val:,.0f}' if val > 10 else f'${val:.2f}'
        ax.text(bar.get_x() + bar.get_width()/2, bar.get_height() + max(h100_vals+rtx_vals)*0.02,
                label, ha='center', va='bottom', fontsize=10, fontweight='bold',
                color=BLUE, zorder=4)

    for bar, val in zip(bars2, rtx_vals):
        label = f'{val:,.0f}' if val > 10 else f'${val:.2f}'
        ax.text(bar.get_x() + bar.get_width()/2, bar.get_height() + max(h100_vals+rtx_vals)*0.02,
                label, ha='center', va='bottom', fontsize=10, fontweight='bold',
                color=GREEN_L, zorder=4)

    # Multiplier annotations
    multipliers = ['2.4x', '1.3x', '9.9x', '≈']
    for i, mult in enumerate(multipliers):
        if mult != '≈':
            ax.text(x[i] + width/2 + 0.22, rtx_vals[i] * 0.5,
                    mult, ha='left', va='center', fontsize=11, fontweight='bold',
                    color=YELLOW, zorder=4,
                    bbox=dict(boxstyle='round,pad=0.2', facecolor=BG, edgecolor=YELLOW, alpha=0.8))

    ax.set_xticks(x)
    ax.set_xticklabels(categories, fontsize=11, color=WHITE, fontweight='500')
    ax.set_ylabel('')
    ax.tick_params(axis='y', colors=DARK_G, labelsize=9)
    ax.spines['top'].set_visible(False)
    ax.spines['right'].set_visible(False)
    ax.spines['left'].set_color(DARK_G)
    ax.spines['bottom'].set_color(DARK_G)
    ax.grid(axis='y', color=DARK_G, alpha=0.3, linestyle='--', zorder=0)

    # Legend
    leg = ax.legend(loc='upper left', fontsize=11, frameon=True,
                    facecolor=CARD_BG, edgecolor=BORDER, labelcolor=WHITE)
    leg.get_frame().set_alpha(0.9)

    # Bottom note
    fig.text(0.5, 0.01,
             'Pelo mesmo preço ($3.93/hr): 2.4x mais memória, 1.3x mais TFLOPS FP16, 9.9x mais TFLOPS FP32.\n'
             'A H100 vence em NVLink (900 GB/s vs internet), mas com DiLoCo + Top-K, o overhead fica em 10-20%.',
             ha='center', va='bottom', fontsize=9.5, color=GRAY,
             style='italic')

    plt.tight_layout(rect=[0, 0.08, 1, 1])
    path = 'img_compute_chart.png'
    fig.savefig(path, facecolor=BG, bbox_inches='tight', pad_inches=0.2)
    plt.close(fig)
    print(f'  Saved {path}')
    return path


# ═══════════════════════════════════════════════════════════════════════
#  IMAGE 2: ARQUITETURA — Platform topology diagram
# ═══════════════════════════════════════════════════════════════════════
def gen_architecture_diagram():
    """
    Clean 3-column architecture: NeuralMind | Servidor | GPUs
    Simple horizontal arrows, no crossing, no bus pattern.
    """
    fig = plt.figure(figsize=(13.3, 6.2), dpi=220)
    ax = fig.add_axes([0, 0, 1, 1])
    fig.patch.set_facecolor(BG)
    ax.set_facecolor(BG)
    ax.set_xlim(0, 100)
    ax.set_ylim(0, 60)
    ax.axis('off')

    # ── helpers ──
    def rbox(x, y, w, h, bg, ec, lw=1.8):
        p = FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0.5",
                           facecolor=bg, edgecolor=ec, linewidth=lw, zorder=2)
        ax.add_patch(p)

    def txt(x, y, s, fs=9, c=WHITE, fw='normal', ha='left', va='top'):
        ax.text(x, y, s, fontsize=fs, color=c, fontweight=fw,
                ha=ha, va=va, zorder=3)

    def harrow(x1, x2, y, c, lw=1.8):
        ax.annotate('', xy=(x2, y), xytext=(x1, y),
                    arrowprops=dict(arrowstyle='->', color=c, lw=lw), zorder=4)

    def arrow_label(x, y, s, c):
        ax.text(x, y, s, fontsize=7.5, color=c, fontweight='bold',
                ha='center', va='center', zorder=5,
                bbox=dict(boxstyle='round,pad=0.2', facecolor=BG,
                          edgecolor=c, alpha=0.9, lw=0.6))

    # ════════════ LAYOUT CONSTANTS ════════════
    # 3 columns — bigger gap between col1-col2 for arrow labels
    c1_x, c1_w = 1, 22        # NeuralMind
    c2_x, c2_w = 35, 22       # Servidor (gap=12 for labels)
    c3_x, c3_w = 66, 22       # GPUs

    main_top = 56
    main_h = 36
    main_bot = main_top - main_h  # 20

    strip_top = 15
    strip_h = 12
    strip_bot = strip_top - strip_h  # 3

    # ════════════ CARD 1: NeuralMind ════════════
    rbox(c1_x, main_bot, c1_w, main_h, CARD_BG, BLUE)
    txt(c1_x + c1_w/2, main_top - 1.5, 'NeuralMind', fs=12, c=BLUE, fw='bold', ha='center')
    ax.plot([c1_x+1.5, c1_x+c1_w-1.5], [main_top-4, main_top-4],
            color=BLUE, alpha=0.3, lw=0.8, zorder=3)

    lines_nm = [
        ('Envia job + dataset criptografado', WHITE),
        ('Recebe modelo treinado (LoRA)', WHITE),
        ('Dashboard em tempo real', WHITE),
    ]
    for i, (l, c) in enumerate(lines_nm):
        txt(c1_x+2, main_top - 6 - i*3.2, l, fs=8.2, c=c)

    # separator
    ax.plot([c1_x+2, c1_x+c1_w-2], [main_top-16.5, main_top-16.5],
            color=BLUE, alpha=0.2, lw=0.6, zorder=3)

    vis_nm = [
        ('Acesso total aos dados', GREEN_L),
        ('Acesso total ao modelo', GREEN_L),
        ('Acesso total às métricas', GREEN_L),
    ]
    for i, (l, c) in enumerate(vis_nm):
        txt(c1_x+2, main_top - 19 - i*3.2, l, fs=8.2, c=c)

    # ════════════ CARD 2: Servidor Elysium ════════════
    rbox(c2_x, main_bot, c2_w, main_h, CARD_BG, GREEN)
    txt(c2_x + c2_w/2, main_top - 1.5, 'Servidor Elysium', fs=12, c=GREEN, fw='bold', ha='center')
    ax.plot([c2_x+1.5, c2_x+c2_w-1.5], [main_top-4, main_top-4],
            color=GREEN, alpha=0.3, lw=0.8, zorder=3)

    lines_sv = [
        ('Orquestra tarefas e workers', WHITE),
        ('Gerencia certificados mTLS', WHITE),
        ('Agrega gradientes (mediana)', WHITE),
    ]
    for i, (l, c) in enumerate(lines_sv):
        txt(c2_x+2, main_top - 6 - i*3.2, l, fs=8.2, c=c)

    ax.plot([c2_x+2, c2_x+c2_w-2], [main_top-16.5, main_top-16.5],
            color=GREEN, alpha=0.2, lw=0.6, zorder=3)

    vis_sv = [
        ('Não vê dados nem modelo', '#F87171'),
        ('Apenas metadados (job_id)', YELLOW),
        ('Gradientes criptografados', YELLOW),
    ]
    for i, (l, c) in enumerate(vis_sv):
        txt(c2_x+2, main_top - 19 - i*3.2, l, fs=8.2, c=c)

    # ════════════ CARD 3: GPUs (3 sub-cards stacked) ════════════
    gpu_h = 10.5
    gpu_gap = 1.2
    gpu_names = [
        ('GPU 1  ·  RTX 4090', 'Fragmento A criptografado'),
        ('GPU 2  ·  RTX 3090', 'Fragmento B criptografado'),
        ('GPU 3  ·  RTX 4090', 'Fragmento C criptografado'),
    ]

    gpu_ys = []
    for i, (name, frag) in enumerate(gpu_names):
        gy = main_top - gpu_h - i * (gpu_h + gpu_gap)
        gpu_ys.append(gy)
        rbox(c3_x, gy, c3_w, gpu_h, CARD_BG, CYAN, lw=1.5)
        txt(c3_x + c3_w/2, gy + gpu_h - 1.5, name, fs=9.5, c=CYAN, fw='bold', ha='center')
        txt(c3_x + 2, gy + gpu_h - 5, frag, fs=8, c=WHITE)
        txt(c3_x + 2, gy + gpu_h - 8, 'Processa: forward + backward', fs=8, c=GRAY)

    # ════════════ ARROWS: NeuralMind ↔ Servidor ════════════
    arr_y_top = 47    # going right
    arr_y_bot = 34    # going left — more gap

    harrow(c1_x + c1_w, c2_x, arr_y_top, BLUE, lw=2)
    arrow_label((c1_x+c1_w + c2_x)/2, arr_y_top + 2.2, 'Job + Dataset criptografado', BLUE)

    harrow(c2_x, c1_x + c1_w, arr_y_bot, '#93C5FD', lw=2)
    arrow_label((c1_x+c1_w + c2_x)/2, arr_y_bot - 2.2, 'Modelo treinado + métricas', '#93C5FD')

    # ════════════ ARROWS: Servidor ↔ GPUs (simple horizontal per-GPU) ════════════
    for i, gy in enumerate(gpu_ys):
        gpu_mid = gy + gpu_h / 2

        # Server → GPU (top half of GPU card): fragments
        harrow(c2_x + c2_w, c3_x, gpu_mid + 1.5, GREEN, lw=1.5)

        # GPU → Server (bottom half): gradients back
        harrow(c3_x, c2_x + c2_w, gpu_mid - 1.5, '#6EE7B7', lw=1.2)

    # Labels for the arrow groups (once, at the side)
    mid_gap_x = (c2_x + c2_w + c3_x) / 2
    arrow_label(mid_gap_x, gpu_ys[0] + gpu_h/2 + 4, 'Fragmentos criptografados', GREEN)
    arrow_label(mid_gap_x, gpu_ys[-1] + gpu_h/2 - 4.5, 'Gradientes (apenas números)', '#6EE7B7')

    # ════════════ SECURITY STRIP (bottom) ════════════
    rbox(1, strip_bot, 98, strip_h, '#14170d', YELLOW, lw=1.5)

    txt(50, strip_top - 1.2, 'Segurança: o que cada parte vê',
        fs=11, c=YELLOW, fw='bold', ha='center')

    # 3 columns in the strip
    strip_cols = [
        (17,  'NeuralMind',       BLUE,  'Vê TUDO: dataset, modelo,\nmétricas e logs', GREEN_L),
        (50,  'Servidor Elysium', GREEN, 'Vê apenas METADADOS:\njob_id, stage, gradientes cripto', YELLOW),
        (83,  'Cada GPU Worker',  CYAN,  'Vê 1 FRAGMENTO cripto.\nNão armazena. Sandbox isolado.', '#F87171'),
    ]
    for cx, title, tc, body, bc in strip_cols:
        txt(cx, strip_top - 4, title, fs=9, c=tc, fw='bold', ha='center')
        txt(cx, strip_top - 6.5, body, fs=7.5, c=bc, ha='center')

    path = 'img_architecture.png'
    fig.savefig(path, facecolor=BG, dpi=220)
    plt.close(fig)
    print(f'  Saved {path}')
    return path


# ═══════════════════════════════════════════════════════════════════════
#  PPTX UPDATE: Replace shape mess with clean images
# ═══════════════════════════════════════════════════════════════════════
def update_pptx(arch_img, compute_img):
    from pptx import Presentation
    from pptx.util import Inches, Emu, Pt
    from pptx.dml.color import RGBColor
    from lxml import etree

    prs = Presentation('Elysium_NeuralMind_Proposta_v4.pptx')
    SW = prs.slide_width
    SH = prs.slide_height

    BG_DARK = RGBColor(0x0D, 0x11, 0x17)
    WHITE_C = RGBColor(0xF0, 0xF6, 0xFC)
    GRAY_C  = RGBColor(0x8B, 0x94, 0x9E)
    GREEN_C = RGBColor(0x10, 0xB9, 0x81)

    def clear_shapes(slide, keep_ids=None):
        """Remove all shapes except those in keep_ids."""
        keep_ids = keep_ids or set()
        sp_tree = slide.shapes._spTree
        to_remove = []
        for sp in sp_tree:
            tag = etree.QName(sp.tag).localname if hasattr(sp, 'tag') else ''
            if tag in ('sp', 'pic', 'grpSp'):
                sp_id_elem = sp.find('.//{http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing}cNvPr')
                if sp_id_elem is None:
                    sp_id_elem = sp.find('.//{http://schemas.openxmlformats.org/presentationml/2006/main}cNvPr')
                # just remove everything
                if not keep_ids:
                    to_remove.append(sp)
                    continue
                # check if shape_id in keep
                nvSpPr = sp.find('{http://schemas.openxmlformats.org/presentationml/2006/main}nvSpPr')
                if nvSpPr is not None:
                    cNvPr = nvSpPr.find('{http://schemas.openxmlformats.org/presentationml/2006/main}cNvPr')
                else:
                    to_remove.append(sp)
                    continue
        for sp in to_remove:
            sp_tree.remove(sp)

    def nuke_slide(slide):
        """Remove ALL shapes from slide."""
        sp_tree = slide.shapes._spTree
        to_remove = []
        for child in list(sp_tree):
            tag = etree.QName(child.tag).localname
            if tag in ('sp', 'pic', 'grpSp', 'cxnSp'):
                to_remove.append(child)
        for child in to_remove:
            sp_tree.remove(child)

    def add_title_bar(slide, title_text, subtitle_text):
        """Add consistent title + subtitle + green accent bar."""
        from pptx.enum.shapes import MSO_SHAPE
        from pptx.enum.text import PP_ALIGN

        # Top accent line
        line = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, SW, Emu(50800))
        line.fill.solid()
        line.fill.fore_color.rgb = GREEN_C
        line.line.fill.background()

        # Title
        tf = slide.shapes.add_textbox(Emu(731520), Emu(548640), Emu(4000000), Emu(320040)).text_frame
        tf.word_wrap = False
        p = tf.paragraphs[0]
        r = p.add_run()
        r.text = title_text
        r.font.size = Pt(28)
        r.font.bold = True
        r.font.color.rgb = GREEN_C

        # Subtitle
        tf2 = slide.shapes.add_textbox(Emu(731520), Emu(1097280), Emu(10058400), Emu(500000)).text_frame
        tf2.word_wrap = True
        p2 = tf2.paragraphs[0]
        r2 = p2.add_run()
        r2.text = subtitle_text
        r2.font.size = Pt(16)
        r2.font.color.rgb = GRAY_C

        # Green accent bar
        bar = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Emu(731520), Emu(1750000), Emu(731520), Emu(50800))
        bar.fill.solid()
        bar.fill.fore_color.rgb = GREEN_C
        bar.line.fill.background()

    # ── SLIDE 6: ARQUITETURA ──
    print('Updating Slide 6 (ARQUITETURA)...')
    slide6 = prs.slides[5]
    nuke_slide(slide6)

    # Set background
    fill6 = slide6.background.fill
    fill6.solid()
    fill6.fore_color.rgb = BG_DARK

    add_title_bar(slide6, 'ARQUITETURA', 'Como seu modelo é treinado — visualmente')

    # Add image
    img_left = Emu(350000)
    img_top = Emu(1850000)
    img_width = Emu(11500000)
    # Let height be proportional
    slide6.shapes.add_picture(arch_img, img_left, img_top, width=img_width)
    print('  Slide 6 done.')

    # ── SLIDE 10: COMPUTE ──
    print('Updating Slide 10 (COMPUTE)...')
    slide10 = prs.slides[9]
    nuke_slide(slide10)

    fill10 = slide10.background.fill
    fill10.solid()
    fill10.fore_color.rgb = BG_DARK

    add_title_bar(slide10, 'COMPUTE', '1x H100 vs 8x RTX 4090 — pelo mesmo preço')

    # Subtitle line
    tf_sub = slide10.shapes.add_textbox(Emu(731520), Emu(1900000), Emu(10058400), Emu(350000)).text_frame
    tf_sub.word_wrap = True
    p_sub = tf_sub.paragraphs[0]
    r_sub = p_sub.add_run()
    r_sub.text = 'Por $3.93/hr você aluga 1 H100 ou ~8 RTX 4090 ($0.49/hr cada)'
    r_sub.font.size = Pt(14)
    r_sub.font.color.rgb = WHITE_C

    # Add chart image
    img_left2 = Emu(350000)
    img_top2 = Emu(2350000)
    img_width2 = Emu(11500000)
    slide10.shapes.add_picture(compute_img, img_left2, img_top2, width=img_width2)
    print('  Slide 10 done.')

    out = 'Elysium_NeuralMind_Proposta_v6.pptx'
    prs.save(out)
    print(f'\nSaved to {out}')


# ═══════════════════════════════════════════════════════════════════════
#  MAIN
# ═══════════════════════════════════════════════════════════════════════
if __name__ == '__main__':
    print('Generating images...')
    arch_path = gen_architecture_diagram()
    compute_path = gen_compute_chart()
    print('\nUpdating PPTX...')
    update_pptx(arch_path, compute_path)
    print('Done!')
