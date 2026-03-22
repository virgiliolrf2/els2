#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Generate slide 14: split image — terminal (left) + dashboard (right)
showing a BERTimbau fine-tuning job running on Elysium.
"""
import sys, io
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import matplotlib.patches as mpatches
from matplotlib.patches import FancyBboxPatch
import numpy as np

# ── Design tokens ──
BG       = '#0D1117'
CARD_BG  = '#161B22'
CARD_BG2 = '#21262D'
TERM_BG  = '#0c0c0c'
GREEN    = '#10B981'
GREEN_L  = '#34D399'
CYAN     = '#06B6D4'
BLUE     = '#58A6FF'
RED      = '#F85149'
YELLOW   = '#F0C030'
ORANGE   = '#F97316'
WHITE    = '#F0F6FC'
GRAY     = '#8B949E'
DIM      = '#484F58'
BORDER   = '#30363D'
PURPLE   = '#A78BFA'


def gen_demo_image():
    fig = plt.figure(figsize=(13.3, 6.5), dpi=220)
    fig.patch.set_facecolor(BG)

    # Two panels: left (terminal) 48%, right (dashboard) 52%
    ax_term = fig.add_axes([0.01, 0.02, 0.46, 0.96])
    ax_dash = fig.add_axes([0.49, 0.02, 0.50, 0.96])

    for ax in [ax_term, ax_dash]:
        ax.set_xlim(0, 100)
        ax.set_ylim(0, 100)
        ax.axis('off')

    # ═══════════════════════════════════════════════════
    # LEFT PANEL: Terminal
    # ═══════════════════════════════════════════════════
    ax_term.set_facecolor(TERM_BG)

    # Terminal chrome
    term_border = FancyBboxPatch((0, 0), 100, 100, boxstyle="round,pad=0.5",
                                  facecolor=TERM_BG, edgecolor=DIM,
                                  linewidth=1.5, zorder=1)
    ax_term.add_patch(term_border)

    # Title bar
    ax_term.fill_between([0, 100], [97, 97], [100, 100], color='#1a1a2e', zorder=2)
    # Window dots
    for cx, cc in [(3, '#FF5F56'), (6, '#FFBD2E'), (9, '#27C93F')]:
        ax_term.plot(cx, 98.5, 'o', color=cc, markersize=4, zorder=3)
    ax_term.text(50, 98.5, 'python finetune_bertimbau.py', ha='center', va='center',
                 fontsize=7, color=GRAY, family='monospace', zorder=3)

    # Terminal content
    lines = [
        ('$ python finetune_bertimbau.py', WHITE),
        ('', None),
        ('import elysium_sdk as elysium', PURPLE),
        ('', None),
        ('elysium.configure(api_key="elk_ea71...")', WHITE),
        ('job = elysium.train(', WHITE),
        ('    model_id="neuralmind/BERTimbau-large",', GREEN_L),
        ('    dataset="ner-portuguese-v3.jsonl",', GREEN_L),
        ('    lora=elysium.LoRAConfig(r=16, alpha=32),', GREEN_L),
        ('    epochs=3, learning_rate=2e-5', GREEN_L),
        (')', WHITE),
        ('job.stream()', WHITE),
        ('', None),
        ('Elysium  Fine-tuning Job #2847', CYAN),
        ('Model:    neuralmind/BERTimbau-large (335M)', GRAY),
        ('Dataset:  ner-portuguese-v3.jsonl (48K samples)', GRAY),
        ('Workers:  4x RTX 4090  |  Region: br-south', GRAY),
        ('', None),
        ('Step   Loss     LR         Throughput   GPU', YELLOW),
        ('----   ------   --------   ----------   ----', DIM),
        (' 100   1.8234   2.00e-05   342 tok/s    97%', WHITE),
        (' 200   1.4512   1.95e-05   338 tok/s    96%', WHITE),
        (' 300   1.1087   1.85e-05   345 tok/s    98%', WHITE),
        (' 400   0.8421   1.70e-05   341 tok/s    97%', WHITE),
        (' 500   0.6103   1.50e-05   344 tok/s    97%', GREEN_L),
        (' 600   0.4287   1.25e-05   340 tok/s    96%', GREEN_L),
        (' 700   0.3154   0.95e-05   343 tok/s    98%', GREEN_L),
        (' 800   0.2541   0.60e-05   339 tok/s    97%', GREEN_L),
        ('', None),
        ('[=============================   ] 89% | ETA 4min', GREEN),
    ]

    y = 95.5
    line_h = 3.1
    for text, color in lines:
        if text and color:
            ax_term.text(2, y, text, fontsize=6, color=color,
                        family='monospace', va='top', zorder=3)
        y -= line_h

    # ═══════════════════════════════════════════════════
    # RIGHT PANEL: Dashboard
    # ═══════════════════════════════════════════════════
    ax_dash.set_facecolor(BG)

    dash_border = FancyBboxPatch((0, 0), 100, 100, boxstyle="round,pad=0.5",
                                  facecolor=BG, edgecolor=BORDER,
                                  linewidth=1.5, zorder=1)
    ax_dash.add_patch(dash_border)

    # Dashboard header
    ax_dash.text(50, 97, 'Elysium Dashboard  —  Job #2847', ha='center', va='center',
                 fontsize=9, color=GREEN, fontweight='bold', zorder=3)
    ax_dash.plot([5, 95], [95, 95], color=BORDER, lw=0.8, zorder=2)

    # ── Status badge ──
    status_box = FancyBboxPatch((3, 90.5), 22, 4, boxstyle="round,pad=0.3",
                                 facecolor='#0a2e1a', edgecolor=GREEN,
                                 linewidth=1, zorder=2)
    ax_dash.add_patch(status_box)
    ax_dash.text(14, 92.5, 'TRAINING', ha='center', va='center',
                 fontsize=7.5, color=GREEN, fontweight='bold', zorder=3)

    # Model info
    ax_dash.text(28, 92.5, 'BERTimbau-large  |  LoRA r=16  |  4x RTX 4090  |  NER Portuguese',
                 ha='left', va='center', fontsize=6.5, color=GRAY, zorder=3)

    # ── Metrics cards row ──
    card_data = [
        ('Loss atual', '0.2541', GREEN_L, None),
        ('Throughput', '339 tok/s', CYAN, None),
        ('GPU média', '97%', YELLOW, None),
        ('Custo total', '$1.24', WHITE, None),
        ('ETA', '~4 min', ORANGE, None),
    ]

    card_w = 17.5
    card_gap = 1.8
    start_x = 3
    for i, (label, value, vc, _) in enumerate(card_data):
        cx = start_x + i * (card_w + card_gap)
        card = FancyBboxPatch((cx, 82), card_w, 7, boxstyle="round,pad=0.3",
                               facecolor=CARD_BG, edgecolor=BORDER,
                               linewidth=0.8, zorder=2)
        ax_dash.add_patch(card)
        ax_dash.text(cx + card_w/2, 87.5, value, ha='center', va='center',
                     fontsize=9, color=vc, fontweight='bold', zorder=3)
        ax_dash.text(cx + card_w/2, 83.5, label, ha='center', va='center',
                     fontsize=6, color=GRAY, zorder=3)

    # ── Loss chart (main) ──
    chart_box = FancyBboxPatch((3, 30), 60, 48, boxstyle="round,pad=0.3",
                                facecolor=CARD_BG, edgecolor=BORDER,
                                linewidth=0.8, zorder=2)
    ax_dash.add_patch(chart_box)
    ax_dash.text(6, 75.5, 'Training Loss', ha='left', va='center',
                 fontsize=7.5, color=WHITE, fontweight='bold', zorder=3)
    ax_dash.text(55, 75.5, 'Epoch 3/3', ha='right', va='center',
                 fontsize=6.5, color=GRAY, zorder=3)

    # Draw loss curve
    steps = np.linspace(0, 800, 200)
    loss = 2.4 * np.exp(-steps / 250) + 0.15 + np.random.normal(0, 0.02, len(steps))
    loss = np.clip(loss, 0.2, 2.5)

    # Map to chart area (x: 6-58, y: 33-73)
    chart_x = 6 + (steps / 800) * 52
    chart_y = 33 + (1 - (loss - 0.15) / 2.35) * 40

    ax_dash.plot(chart_x, chart_y, color=GREEN, lw=1.5, alpha=0.9, zorder=3)
    ax_dash.fill_between(chart_x, 33, chart_y, color=GREEN, alpha=0.08, zorder=2)

    # Y axis labels
    for val, label in [(2.4, '2.4'), (1.5, '1.5'), (0.8, '0.8'), (0.2, '0.2')]:
        yy = 33 + (1 - (val - 0.15) / 2.35) * 40
        ax_dash.text(5, yy, label, fontsize=5, color=DIM, ha='right', va='center', zorder=3)
        ax_dash.plot([6, 58], [yy, yy], color=DIM, lw=0.3, alpha=0.5, zorder=2)

    # X axis labels
    for step, label in [(0, '0'), (200, '200'), (400, '400'), (600, '600'), (800, '800')]:
        xx = 6 + (step / 800) * 52
        ax_dash.text(xx, 31.5, label, fontsize=5, color=DIM, ha='center', va='top', zorder=3)

    # ── Right side cards (stacked) ──
    # Progress
    prog_box = FancyBboxPatch((66, 62), 31, 16, boxstyle="round,pad=0.3",
                               facecolor=CARD_BG, edgecolor=BORDER,
                               linewidth=0.8, zorder=2)
    ax_dash.add_patch(prog_box)
    ax_dash.text(81.5, 76, 'Progresso', ha='center', va='center',
                 fontsize=7, color=WHITE, fontweight='bold', zorder=3)
    ax_dash.text(81.5, 72.5, '712 / 800 steps', ha='center', va='center',
                 fontsize=6.5, color=GRAY, zorder=3)
    ax_dash.text(81.5, 69, '89%', ha='center', va='center',
                 fontsize=14, color=GREEN, fontweight='bold', zorder=3)
    # Progress bar
    bar_bg = FancyBboxPatch((69, 64), 25, 2.5, boxstyle="round,pad=0.2",
                             facecolor=DIM, edgecolor='none', linewidth=0, zorder=2)
    ax_dash.add_patch(bar_bg)
    bar_fg = FancyBboxPatch((69, 64), 22.3, 2.5, boxstyle="round,pad=0.2",
                             facecolor=GREEN, edgecolor='none', linewidth=0, zorder=3)
    ax_dash.add_patch(bar_fg)

    # Workers panel
    workers_box = FancyBboxPatch((66, 30), 31, 29, boxstyle="round,pad=0.3",
                                  facecolor=CARD_BG, edgecolor=BORDER,
                                  linewidth=0.8, zorder=2)
    ax_dash.add_patch(workers_box)
    ax_dash.text(81.5, 57, 'Workers Ativos', ha='center', va='center',
                 fontsize=7, color=WHITE, fontweight='bold', zorder=3)

    workers = [
        ('GPU-01', 'RTX 4090', '97%', GREEN),
        ('GPU-02', 'RTX 4090', '96%', GREEN),
        ('GPU-03', 'RTX 4090', '98%', GREEN),
        ('GPU-04', 'RTX 4090', '97%', GREEN),
    ]
    for j, (wid, gpu, util, uc) in enumerate(workers):
        wy = 53 - j * 5.5
        ax_dash.text(69, wy, wid, fontsize=5.5, color=CYAN, zorder=3)
        ax_dash.text(78, wy, gpu, fontsize=5.5, color=GRAY, zorder=3)
        ax_dash.text(91, wy, util, fontsize=5.5, color=uc, fontweight='bold',
                     ha='center', zorder=3)
        # Mini bar
        bar_w = float(util.replace('%', '')) / 100 * 6
        mini_bg = FancyBboxPatch((86.5, wy - 1), 6, 1.8, boxstyle="round,pad=0.1",
                                  facecolor=DIM, edgecolor='none', zorder=2)
        ax_dash.add_patch(mini_bg)
        mini_fg = FancyBboxPatch((86.5, wy - 1), bar_w, 1.8, boxstyle="round,pad=0.1",
                                  facecolor=uc, alpha=0.7, edgecolor='none', zorder=3)
        ax_dash.add_patch(mini_fg)

    # ── Bottom section: Epoch metrics ──
    epoch_box = FancyBboxPatch((3, 3), 94, 24, boxstyle="round,pad=0.3",
                                facecolor=CARD_BG, edgecolor=BORDER,
                                linewidth=0.8, zorder=2)
    ax_dash.add_patch(epoch_box)
    ax_dash.text(6, 24.5, 'Métricas por Epoch', ha='left', va='center',
                 fontsize=7, color=WHITE, fontweight='bold', zorder=3)

    # Epoch table
    headers = ['Epoch', 'Loss Início', 'Loss Final', 'F1-Score', 'Tempo', 'Custo']
    for i, h in enumerate(headers):
        ax_dash.text(8 + i * 15.5, 21, h, fontsize=5.5, color=GRAY, fontweight='bold', zorder=3)

    epoch_rows = [
        ['1', '2.41', '0.87', '0.812', '12 min', '$0.48'],
        ['2', '0.87', '0.38', '0.891', '11 min', '$0.44'],
        ['3', '0.38', '0.25*', '0.923*', '~4 min*', '~$0.32*'],
    ]
    for ri, row in enumerate(epoch_rows):
        y = 17 - ri * 4.5
        row_color = GREEN_L if ri == 2 else WHITE
        for ci, val in enumerate(row):
            c = row_color
            if '*' in val:
                c = GREEN_L
                val = val.replace('*', '')
            ax_dash.text(8 + ci * 15.5, y, val, fontsize=6, color=c, zorder=3)

    ax_dash.text(85, 6, '* em andamento', fontsize=5, color=DIM, ha='right',
                 va='center', style='italic', zorder=3)

    path = 'img_demo_bertimbau.png'
    fig.savefig(path, facecolor=BG, dpi=220)
    plt.close(fig)
    print(f'Saved {path}')
    return path


def update_slide14(img_path):
    from pptx import Presentation
    from pptx.util import Emu, Pt
    from pptx.dml.color import RGBColor
    from pptx.enum.shapes import MSO_SHAPE
    from lxml import etree

    prs = Presentation('Elysium_NeuralMind_Proposta_v7.pptx')
    SW = prs.slide_width
    SH = prs.slide_height

    BG_DARK = RGBColor(0x0D, 0x11, 0x17)
    GREEN_C = RGBColor(0x10, 0xB9, 0x81)
    WHITE_C = RGBColor(0xF0, 0xF6, 0xFC)
    GRAY_C  = RGBColor(0x8B, 0x94, 0x9E)

    slide = prs.slides[13]  # Slide 14

    # Nuke all shapes
    sp_tree = slide.shapes._spTree
    to_remove = []
    for child in list(sp_tree):
        tag = etree.QName(child.tag).localname
        if tag in ('sp', 'pic', 'grpSp', 'cxnSp'):
            to_remove.append(child)
    for child in to_remove:
        sp_tree.remove(child)

    # Set background
    fill = slide.background.fill
    fill.solid()
    fill.fore_color.rgb = BG_DARK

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
    r.text = 'DEMO'
    r.font.size = Pt(28)
    r.font.bold = True
    r.font.color.rgb = GREEN_C

    # Subtitle
    tf2 = slide.shapes.add_textbox(Emu(731520), Emu(1097280), Emu(10058400), Emu(500000)).text_frame
    tf2.word_wrap = True
    p2 = tf2.paragraphs[0]
    r2 = p2.add_run()
    r2.text = 'Fine-tuning do BERTimbau na Elysium — código + dashboard em tempo real'
    r2.font.size = Pt(16)
    r2.font.color.rgb = GRAY_C

    # Green accent bar
    bar = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Emu(731520), Emu(1750000), Emu(731520), Emu(50800))
    bar.fill.solid()
    bar.fill.fore_color.rgb = GREEN_C
    bar.line.fill.background()

    # Add image
    slide.shapes.add_picture(img_path, Emu(200000), Emu(1850000), width=Emu(11800000))

    prs.save('Elysium_NeuralMind_Proposta_v8.pptx')
    print('Updated slide 14 and saved.')


if __name__ == '__main__':
    print('Generating demo image...')
    img = gen_demo_image()
    print('Updating PPTX...')
    update_slide14(img)
    print('Done!')
