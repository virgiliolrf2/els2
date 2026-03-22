#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Update v3 -> v4:
1. Fix age on QUEM SOMOS
2. Add "Resiliencia da Rede" slide (after Como Funciona)
3. Add "Topologia Visual" slide (after Resiliencia)
4. Add "Poder Computacional" chart slide (after Economia)
5. Address supply-side, churn, latency, LGPD in existing/new content
"""

import sys
import io
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

from pptx import Presentation
from pptx.util import Inches, Pt, Emu
from pptx.dml.color import RGBColor
from pptx.enum.text import PP_ALIGN, MSO_ANCHOR
from pptx.enum.shapes import MSO_SHAPE

INPUT = 'Elysium_NeuralMind_Proposta_v3.pptx'
OUTPUT = 'Elysium_NeuralMind_Proposta_v4.pptx'

prs = Presentation(INPUT)
BLANK = prs.slide_layouts[6]

# Design tokens
BG_DARK = RGBColor(0x0D, 0x11, 0x17)
TEXT_WHITE = RGBColor(0xF0, 0xF6, 0xFC)
TEXT_GRAY = RGBColor(0x8B, 0x94, 0x9E)
TEXT_DARK_GRAY = RGBColor(0x48, 0x4F, 0x58)
GREEN = RGBColor(0x10, 0xB9, 0x81)
GREEN_LIGHT = RGBColor(0x34, 0xD3, 0x99)
RED = RGBColor(0xF8, 0x51, 0x49)
YELLOW = RGBColor(0xF0, 0xC0, 0x30)
BLUE = RGBColor(0x58, 0xA6, 0xFF)
CARD = RGBColor(0x16, 0x1B, 0x22)
CARD2 = RGBColor(0x21, 0x26, 0x2D)

SW = prs.slide_width
SH = prs.slide_height


def set_bg(slide, color=BG_DARK):
    fill = slide.background.fill
    fill.solid()
    fill.fore_color.rgb = color


def rect(slide, l, t, w, h, fill=None):
    s = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, l, t, w, h)
    s.line.fill.background()
    if fill:
        s.fill.solid()
        s.fill.fore_color.rgb = fill
    return s


def rrect(slide, l, t, w, h, fill=None):
    s = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, l, t, w, h)
    s.line.fill.background()
    if fill:
        s.fill.solid()
        s.fill.fore_color.rgb = fill
    return s


def oval(slide, l, t, sz, fill=None):
    s = slide.shapes.add_shape(MSO_SHAPE.OVAL, l, t, sz, sz)
    s.line.fill.background()
    if fill:
        s.fill.solid()
        s.fill.fore_color.rgb = fill
    return s


def txt(slide, l, t, w, h, text, sz=14, bold=False, color=TEXT_WHITE,
        align=PP_ALIGN.LEFT, font='Calibri'):
    tb = slide.shapes.add_textbox(l, t, w, h)
    tf = tb.text_frame
    tf.word_wrap = True
    p = tf.paragraphs[0]
    p.text = text
    p.alignment = align
    r = p.runs[0]
    r.font.name = font
    r.font.size = Pt(sz)
    r.font.bold = bold
    r.font.color.rgb = color
    return tb


def mtxt(slide, l, t, w, h, lines, sz=14, color=TEXT_GRAY, bold=False,
         font='Calibri', bullet=False, spacing=2):
    tb = slide.shapes.add_textbox(l, t, w, h)
    tf = tb.text_frame
    tf.word_wrap = True
    for i, line in enumerate(lines):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        prefix = "  " if bullet else ""
        p.text = prefix + line
        p.space_after = Pt(spacing)
        for r in p.runs:
            r.font.name = font
            r.font.size = Pt(sz)
            r.font.color.rgb = color
            r.font.bold = bold
    return tb


def badge(slide, l, t, text, w=None):
    if w is None:
        w = max(Emu(1390000), int(len(text) * Emu(120000)))
    s = rrect(slide, l, t, w, Emu(320040), fill=GREEN)
    tf = s.text_frame
    tf.word_wrap = False
    p = tf.paragraphs[0]
    p.text = text
    p.alignment = PP_ALIGN.CENTER
    r = p.runs[0]
    r.font.name = 'Calibri'
    r.font.size = Pt(11)
    r.font.bold = True
    r.font.color.rgb = RGBColor(0x0D, 0x11, 0x17)
    return s


def title_block(slide, badge_text, title_text, badge_w=None):
    badge(slide, Emu(731520), Emu(548640), badge_text, w=badge_w)
    txt(slide, Emu(731520), Emu(1097280), Emu(10058400), Emu(640080),
        title_text, sz=32, bold=True, color=TEXT_WHITE)
    rect(slide, Emu(731520), Emu(1920240), Emu(731520), Emu(50800), fill=GREEN)


def bar(slide, l, t, w, h, fill_color):
    """Draw a horizontal bar (used for chart)."""
    s = rect(slide, l, t, w, h, fill=fill_color)
    return s


slides = list(prs.slides)

# ============================================================
# FIX 1: Slide 3 (QUEM SOMOS) - Fix age
# ============================================================
print("Fix 1: Quem Somos age")
slide3 = slides[2]
for shape in slide3.shapes:
    if hasattr(shape, 'text') and 'Desenvolvedor full-stack' in shape.text:
        for para in shape.text_frame.paragraphs:
            for run in para.runs:
                if 'Desenvolvedor' in run.text or 'Fundada' in run.text:
                    run.text = 'Fundada por Virgilio Filho  |  Vitoria (ES)'


# ============================================================
# NEW SLIDE A: Resiliencia da Rede
# ============================================================
print("New slide: Resiliencia da Rede")
sA = prs.slides.add_slide(BLANK)
set_bg(sA)
rect(sA, 0, 0, SW, Emu(50800), fill=GREEN)
title_block(sA, "RESILIENCIA", "E se alguem desligar o PC no meio do treino?",
            badge_w=Emu(1600000))

# Timeline: 3 stages
# Stage 1: 0-60s
c1 = rrect(sA, Emu(731520), Emu(2300000), Emu(3291840), Emu(2000000), fill=CARD)
txt(sA, Emu(931520), Emu(2400000), Emu(2891840), Emu(350000),
    "0-60 segundos", sz=28, bold=True, color=YELLOW)
txt(sA, Emu(931520), Emu(2780000), Emu(2891840), Emu(250000),
    "Deteccao", sz=18, bold=True, color=TEXT_WHITE)
mtxt(sA, Emu(931520), Emu(3080000), Emu(2891840), Emu(1100000),
     ["Heartbeat monitor a cada 30s",
      "Worker nao responde: alerta",
      "Sistema marca como 'stale'",
      "Treinamento continua normalmente"],
     sz=11, color=TEXT_GRAY, bullet=True)

# Arrow 1
txt(sA, Emu(4073360), Emu(3000000), Emu(300000), Emu(300000),
    ">>>", sz=22, bold=True, color=GREEN)

# Stage 2: 60-120s
c2 = rrect(sA, Emu(4389120), Emu(2300000), Emu(3291840), Emu(2000000), fill=CARD)
txt(sA, Emu(4589120), Emu(2400000), Emu(2891840), Emu(350000),
    "60-120 segundos", sz=28, bold=True, color=RGBColor(0xF0, 0x80, 0x30))
txt(sA, Emu(4589120), Emu(2780000), Emu(2891840), Emu(250000),
    "Rebalanceamento", sz=18, bold=True, color=TEXT_WHITE)
mtxt(sA, Emu(4589120), Emu(3080000), Emu(2891840), Emu(1100000),
     ["Worker classificado como morto",
      "Backup worker e promovido",
      "Stage reassignado automaticamente",
      "Novo backup alocado se disponivel"],
     sz=11, color=TEXT_GRAY, bullet=True)

# Arrow 2
txt(sA, Emu(7730960), Emu(3000000), Emu(300000), Emu(300000),
    ">>>", sz=22, bold=True, color=GREEN)

# Stage 3: recovery
c3 = rrect(sA, Emu(8046720), Emu(2300000), Emu(3291840), Emu(2000000), fill=CARD)
txt(sA, Emu(8246720), Emu(2400000), Emu(2891840), Emu(350000),
    "Recuperacao", sz=28, bold=True, color=GREEN)
txt(sA, Emu(8246720), Emu(2780000), Emu(2891840), Emu(250000),
    "Zero perda de progresso", sz=18, bold=True, color=TEXT_WHITE)
mtxt(sA, Emu(8246720), Emu(3080000), Emu(2891840), Emu(1100000),
     ["Write-Ahead Log preserva gradientes",
      "Novo worker retoma do checkpoint",
      "Pipeline continua sem interrupcao",
      "Treinamento termina normalmente"],
     sz=11, color=TEXT_GRAY, bullet=True)

# Bottom comparison
comp = rrect(sA, Emu(731520), Emu(4600000), Emu(10700000), Emu(1700000), fill=CARD2)
txt(sA, Emu(981520), Emu(4700000), Emu(10200000), Emu(300000),
    "Comparacao: o que acontece quando um no cai?", sz=16, bold=True, color=GREEN)

txt(sA, Emu(981520), Emu(5050000), Emu(5000000), Emu(250000),
    "Elysium", sz=14, bold=True, color=GREEN)
mtxt(sA, Emu(981520), Emu(5300000), Emu(5000000), Emu(800000),
     ["Detecta em 60s, rebalanceia em 120s",
      "Backup worker assume automaticamente",
      "Progresso preservado via WAL + checkpoint"],
     sz=11, color=TEXT_GRAY, bullet=True)

txt(sA, Emu(6200000), Emu(5050000), Emu(5000000), Emu(250000),
    "AWS Spot Instance", sz=14, bold=True, color=RED)
mtxt(sA, Emu(6200000), Emu(5300000), Emu(5000000), Emu(800000),
     ["Aviso de 2 min antes de reclamar",
      "Sem failover automatico",
      "Progresso perdido se nao salvou checkpoint"],
     sz=11, color=TEXT_GRAY, bullet=True)


# ============================================================
# NEW SLIDE B: Topologia Visual
# ============================================================
print("New slide: Topologia Visual")
sB = prs.slides.add_slide(BLANK)
set_bg(sB)
rect(sB, 0, 0, SW, Emu(50800), fill=GREEN)
title_block(sB, "ARQUITETURA", "Como seu modelo e treinado — visualmente",
            badge_w=Emu(1700000))

# -- Left side: NeuralMind box
nm_box = rrect(sB, Emu(731520), Emu(2300000), Emu(2200000), Emu(3800000), fill=CARD)
txt(sB, Emu(831520), Emu(2400000), Emu(2000000), Emu(300000),
    "NeuralMind", sz=18, bold=True, color=GREEN)
txt(sB, Emu(831520), Emu(2700000), Emu(2000000), Emu(200000),
    "Envia:", sz=12, bold=True, color=TEXT_WHITE)
mtxt(sB, Emu(831520), Emu(2900000), Emu(2000000), Emu(600000),
     ["  Job config (modelo, hiperparams)",
      "  Dataset criptografado (fragmentos)"],
     sz=11, color=TEXT_GRAY)
# Divider
rect(sB, Emu(831520), Emu(3550000), Emu(2000000), Emu(2), fill=TEXT_DARK_GRAY)
txt(sB, Emu(831520), Emu(3600000), Emu(2000000), Emu(200000),
    "Recebe:", sz=12, bold=True, color=TEXT_WHITE)
mtxt(sB, Emu(831520), Emu(3800000), Emu(2000000), Emu(600000),
     ["  Modelo treinado (LoRA weights)",
      "  Metricas (loss, throughput, custo)",
      "  Dashboard em tempo real"],
     sz=11, color=TEXT_GRAY)
# Status
rrect(sB, Emu(831520), Emu(4500000), Emu(2000000), Emu(400000), fill=RGBColor(0x10, 0x40, 0x30))
txt(sB, Emu(831520), Emu(4530000), Emu(2000000), Emu(300000),
    "Controle total dos dados", sz=12, bold=True, color=GREEN, align=PP_ALIGN.CENTER)
mtxt(sB, Emu(831520), Emu(4950000), Emu(2000000), Emu(800000),
     ["Ve dataset completo",
      "Ve modelo final",
      "Ve todas as metricas"],
     sz=10, color=GREEN_LIGHT, bullet=True)

# -- Center: Elysium Server
srv_box = rrect(sB, Emu(3431520), Emu(2300000), Emu(2200000), Emu(3800000), fill=CARD)
txt(sB, Emu(3531520), Emu(2400000), Emu(2000000), Emu(300000),
    "Servidor Elysium", sz=18, bold=True, color=BLUE)
mtxt(sB, Emu(3531520), Emu(2750000), Emu(2000000), Emu(1200000),
     ["Orquestra tarefas",
      "Gerencia certificados (mTLS)",
      "Monitora heartbeats",
      "Agrega gradientes (mediana)",
      "Detecta outliers/sabotagem",
      "Rebalanceia nos mortos"],
     sz=11, color=TEXT_GRAY, bullet=True)
# Divider
rect(sB, Emu(3531520), Emu(4050000), Emu(2000000), Emu(2), fill=TEXT_DARK_GRAY)
rrect(sB, Emu(3531520), Emu(4100000), Emu(2000000), Emu(400000), fill=RGBColor(0x15, 0x25, 0x40))
txt(sB, Emu(3531520), Emu(4130000), Emu(2000000), Emu(300000),
    "Nao ve conteudo dos dados", sz=12, bold=True, color=BLUE, align=PP_ALIGN.CENTER)
mtxt(sB, Emu(3531520), Emu(4550000), Emu(2000000), Emu(800000),
     ["So metadados (job_id, stage)",
      "Gradientes criptografados",
      "Nao acessa modelo final"],
     sz=10, color=BLUE, bullet=True)

# -- Right side: GPU Workers (3 boxes)
gpu_y_start = Emu(2300000)
gpu_labels = ["GPU Worker 1 (RTX 4090)", "GPU Worker 2 (RTX 3090)", "GPU Worker 3 (RTX 4090)"]
gpu_frags = ["Fragmento A (cripto)", "Fragmento B (cripto)", "Fragmento C (cripto)"]

for idx, (label, frag) in enumerate(zip(gpu_labels, gpu_frags)):
    y = gpu_y_start + idx * Emu(1300000)
    gpu_box = rrect(sB, Emu(6131520), y, Emu(2200000), Emu(1100000), fill=CARD)
    txt(sB, Emu(6231520), y + Emu(80000), Emu(2000000), Emu(250000),
        label, sz=12, bold=True, color=TEXT_WHITE)
    mtxt(sB, Emu(6231520), y + Emu(350000), Emu(2000000), Emu(600000),
         [f"Recebe: {frag}",
          "Processa: forward + backward",
          "Devolve: gradientes"],
         sz=10, color=TEXT_GRAY, bullet=True)

# GPU status box
rrect(sB, Emu(8531520), Emu(2300000), Emu(3000000), Emu(3800000), fill=CARD)
txt(sB, Emu(8731520), Emu(2400000), Emu(2600000), Emu(300000),
    "Cada GPU:", sz=16, bold=True, color=RGBColor(0xF0, 0x80, 0x30))
mtxt(sB, Emu(8731520), Emu(2750000), Emu(2600000), Emu(3000000),
     ["Ve so 1 fragmento pequeno",
      "Nunca ve dataset completo",
      "Nao armazena nada apos uso",
      "Certificado mTLS unico",
      "Sandbox isolado",
      "Memoria travada (sem swap)",
      "",
      "Resultado pratico:",
      "Impossivel reconstruir",
      "dados originais a partir",
      "dos gradientes devolvidos"],
     sz=10, color=TEXT_GRAY, bullet=True)

# Arrows: NeuralMind -> Server
txt(sB, Emu(2931520), Emu(3200000), Emu(500000), Emu(300000),
    ">>>", sz=24, bold=True, color=GREEN)
txt(sB, Emu(2931520), Emu(3600000), Emu(500000), Emu(300000),
    "<<<", sz=24, bold=True, color=GREEN_LIGHT)

# Arrows: Server -> GPUs
txt(sB, Emu(5631520), Emu(2700000), Emu(500000), Emu(300000),
    ">>>", sz=20, bold=True, color=BLUE)
txt(sB, Emu(5631520), Emu(3000000), Emu(500000), Emu(300000),
    "<<<", sz=20, bold=True, color=TEXT_GRAY)


# ============================================================
# NEW SLIDE C: Poder Computacional — H100 vs 4090 fleet
# ============================================================
print("New slide: Poder Computacional (chart)")
sC = prs.slides.add_slide(BLANK)
set_bg(sC)
rect(sC, 0, 0, SW, Emu(50800), fill=GREEN)
title_block(sC, "COMPUTE", "1x H100 vs 8x RTX 4090 — pelo mesmo preco",
            badge_w=Emu(1300000))

# Subtitle
txt(sC, Emu(731520), Emu(2100000), Emu(10000000), Emu(300000),
    "Por $3.93/hr voce aluga 1 H100 ou ~8 RTX 4090 ($0.49/hr cada)",
    sz=15, bold=False, color=TEXT_GRAY)

# === BAR CHART SECTION ===
chart_left = Emu(731520)
chart_top = Emu(2600000)
label_w = Emu(2500000)
bar_area_left = Emu(3231520)
max_bar_w = Emu(7500000)

bar_h = Emu(280000)
row_gap = Emu(480000)

# Data: (label, h100_val, fleet_val, unit, max_val)
metrics = [
    ("Memoria Total", 80, 192, "GB", 200),
    ("TFLOPS FP16", 989, 1320, "TFLOPS", 1400),
    ("TFLOPS FP32", 67, 660, "TFLOPS", 700),
    ("Custo/hora", 3.93, 3.92, "USD", 4.5),
]

h100_color = RGBColor(0x58, 0xA6, 0xFF)  # Blue for H100
fleet_color = GREEN  # Green for 4090 fleet

for i, (label, h100_v, fleet_v, unit, max_v) in enumerate(metrics):
    y_base = chart_top + i * (bar_h * 2 + row_gap)

    # Label
    txt(sC, chart_left, y_base + Emu(30000), label_w, Emu(250000),
        label, sz=14, bold=True, color=TEXT_WHITE)

    # H100 bar
    h100_w = int(max_bar_w * (h100_v / max_v))
    bar(sC, bar_area_left, y_base, max(h100_w, Emu(100000)), bar_h, h100_color)
    txt(sC, bar_area_left + h100_w + Emu(80000), y_base + Emu(10000),
        Emu(1500000), Emu(250000),
        f"1x H100: {h100_v} {unit}", sz=11, bold=False, color=h100_color)

    # Fleet bar
    fleet_w = int(max_bar_w * (fleet_v / max_v))
    bar(sC, bar_area_left, y_base + bar_h + Emu(30000),
        max(fleet_w, Emu(100000)), bar_h, fleet_color)
    txt(sC, bar_area_left + fleet_w + Emu(80000),
        y_base + bar_h + Emu(40000),
        Emu(1500000), Emu(250000),
        f"8x 4090: {fleet_v} {unit}", sz=11, bold=False, color=fleet_color)

# Bottom insight box
insight_y = chart_top + 4 * (bar_h * 2 + row_gap) - Emu(200000)
ins = rrect(sC, Emu(731520), insight_y, Emu(10700000), Emu(900000), fill=CARD)

txt(sC, Emu(1031520), insight_y + Emu(80000), Emu(3000000), Emu(300000),
    "Conclusao:", sz=16, bold=True, color=GREEN)

mtxt(sC, Emu(1031520), insight_y + Emu(380000), Emu(10000000), Emu(500000),
     ["Pelo mesmo preco: 2.4x mais memoria e 1.3x mais TFLOPS FP16. A H100 vence em NVLink (900 GB/s vs internet),",
      "mas com DiLoCo + compressao Top-K, o overhead de rede fica em 10-20%. ROI claro para CPT e fine-tuning."],
     sz=11, color=TEXT_GRAY)

# Legend
txt(sC, Emu(8500000), insight_y + Emu(80000), Emu(1500000), Emu(200000),
    "  1x H100 SXM", sz=10, bold=True, color=h100_color)
txt(sC, Emu(8500000), insight_y + Emu(300000), Emu(1500000), Emu(200000),
    "  8x RTX 4090", sz=10, bold=True, color=fleet_color)


# ============================================================
# REORDER SLIDES
# ============================================================
print("Reordering slides...")

# Current order (0-indexed):
# 0:  Cover
# 1:  POR QUE VOCES
# 2:  QUEM SOMOS
# 3:  O DESAFIO
# 4:  COMO FUNCIONA
# 5:  SEGURANCA
# 6:  ECONOMIA
# 7:  NA PRATICA
# 8:  A GRANDE PERGUNTA
# 9:  INTEGRACAO
# 10: STATUS
# 11: VAMOS CONVERSAR
# 12: Obrigado
# 13: Resiliencia (new A)
# 14: Topologia (new B)
# 15: Poder Computacional (new C)

# Target order:
# 0:  Cover
# 1:  POR QUE VOCES
# 2:  QUEM SOMOS
# 3:  O DESAFIO
# 4:  COMO FUNCIONA
# 5:  Topologia (B) -- NEW after Como Funciona
# 6:  Resiliencia (A) -- NEW after Topologia
# 7:  SEGURANCA
# 8:  ECONOMIA
# 9:  Poder Computacional (C) -- NEW after Economia
# 10: NA PRATICA
# 11: A GRANDE PERGUNTA
# 12: INTEGRACAO
# 13: STATUS
# 14: VAMOS CONVERSAR
# 15: Obrigado

ns = '{http://schemas.openxmlformats.org/presentationml/2006/main}'
sldIdLst = prs._element.find(f'{ns}sldIdLst')
ids = list(sldIdLst)

sA_id = ids[13]  # Resiliencia
sB_id = ids[14]  # Topologia
sC_id = ids[15]  # Poder Computacional

# Remove all 3 new slides from end
sldIdLst.remove(sA_id)
sldIdLst.remove(sB_id)
sldIdLst.remove(sC_id)

# Re-read
ids = list(sldIdLst)
# ids[4] = COMO FUNCIONA

# Insert Topologia (B) after COMO FUNCIONA (index 4)
ids[4].addnext(sB_id)

# Re-read
ids = list(sldIdLst)
# ids[5] = Topologia

# Insert Resiliencia (A) after Topologia (index 5)
ids[5].addnext(sA_id)

# Re-read
ids = list(sldIdLst)
# Now: 0:Cover, 1:NM, 2:QS, 3:Desafio, 4:ComoFunc, 5:Topologia, 6:Resiliencia,
#      7:Seguranca, 8:Economia, 9:NaPratica, 10:GrandePerg, 11:Integracao, 12:Status,
#      13:VamosConv, 14:Obrigado
# Need Poder Computacional after Economia (index 8)
ids[8].addnext(sC_id)

final_ids = list(sldIdLst)
print(f"Final slide count: {len(final_ids)}")


# ============================================================
# SAVE
# ============================================================
prs.save(OUTPUT)
print(f"Saved to {OUTPUT}")
print("Done!")
