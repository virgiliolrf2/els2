#!/usr/bin/env python3
"""Generate NeuralMind proposal presentation."""
from pptx import Presentation
from pptx.util import Pt, Emu
from pptx.dml.color import RGBColor
from pptx.enum.text import PP_ALIGN
from pptx.enum.shapes import MSO_SHAPE

prs = Presentation()
prs.slide_width = 12191695
prs.slide_height = 6858000

# === COLORS ===
BG_DARK = RGBColor(0x0D, 0x11, 0x17)
BG_CARD = RGBColor(0x15, 0x1B, 0x23)
BG_CARD2 = RGBColor(0x1C, 0x23, 0x33)
BRAND = RGBColor(0x10, 0xB9, 0x81)
BRAND_LIGHT = RGBColor(0x34, 0xD3, 0x99)
WHITE = RGBColor(0xF0, 0xF6, 0xFC)
GRAY = RGBColor(0x8B, 0x94, 0x9E)
MUTED = RGBColor(0x48, 0x4F, 0x58)
INFO = RGBColor(0x58, 0xA6, 0xFF)
DANGER = RGBColor(0xF8, 0x51, 0x49)
BORDER = RGBColor(0x2D, 0x33, 0x3B)
DARK_GREEN = RGBColor(0x0A, 0x2E, 0x1F)
CODE_BG = RGBColor(0x11, 0x15, 0x1C)

W = prs.slide_width
H = prs.slide_height
MARGIN = Emu(731520)
GAP = Emu(365760)


def set_slide_bg(slide, color=BG_DARK):
    fill = slide.background.fill
    fill.solid()
    fill.fore_color.rgb = color


def add_rect(slide, left, top, width, height, color):
    s = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, left, top, width, height)
    s.fill.solid(); s.fill.fore_color.rgb = color; s.line.fill.background()
    return s


def add_rounded_rect(slide, left, top, width, height, color):
    s = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, left, top, width, height)
    s.fill.solid(); s.fill.fore_color.rgb = color; s.line.fill.background()
    return s


def add_text(slide, left, top, width, height, text, size=18, color=WHITE,
             bold=False, align=PP_ALIGN.LEFT, font_name="Calibri"):
    tb = slide.shapes.add_textbox(left, top, width, height)
    tb.fill.background()
    tf = tb.text_frame; tf.word_wrap = True
    p = tf.paragraphs[0]; p.alignment = align
    r = p.add_run(); r.text = text
    r.font.size = Pt(size); r.font.color.rgb = color
    r.font.bold = bold; r.font.name = font_name
    return tb


def add_multiline(slide, left, top, width, height, lines, size=13,
                  color=GRAY, spacing=6):
    tb = slide.shapes.add_textbox(left, top, width, height)
    tb.fill.background()
    tf = tb.text_frame; tf.word_wrap = True
    for i, line in enumerate(lines):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.space_after = Pt(spacing)
        r = p.add_run(); r.text = line
        r.font.size = Pt(size); r.font.color.rgb = color; r.font.name = "Calibri"
    return tb


def add_badge(slide, left, top, text):
    w = Emu(len(text) * 110000 + 400000)
    s = add_rounded_rect(slide, left, top, w, Emu(320040), BRAND)
    tf = s.text_frame; tf.word_wrap = False
    p = tf.paragraphs[0]; p.alignment = PP_ALIGN.CENTER
    r = p.add_run(); r.text = text
    r.font.size = Pt(11); r.font.bold = True
    r.font.color.rgb = BG_DARK; r.font.name = "Calibri"
    return s


def add_accent_line(slide, left, top, width=Emu(731520)):
    return add_rect(slide, left, top, width, Emu(50800), BRAND)


def add_card(slide, left, top, width, height, color=BG_CARD):
    return add_rounded_rect(slide, left, top, width, height, color)


def add_dot(slide, left, top, color=BRAND):
    s = slide.shapes.add_shape(MSO_SHAPE.OVAL, left, top, Emu(109728), Emu(109728))
    s.fill.solid(); s.fill.fore_color.rgb = color; s.line.fill.background()
    return s


# ============================================================
# SLIDE 1: TITLE
# ============================================================
sl = prs.slides.add_slide(prs.slide_layouts[6])
set_slide_bg(sl)
add_rect(sl, 0, 0, W, Emu(50800), BRAND)
add_text(sl, 0, Emu(2400000), W, Emu(914400),
         "Elysium", size=52, color=WHITE, bold=True, align=PP_ALIGN.CENTER)
add_text(sl, 0, Emu(3400000), W, Emu(548640),
         "Treinamento de IA distribu\u00eddo, seguro e acess\u00edvel",
         size=22, color=GRAY, align=PP_ALIGN.CENTER)
add_rect(sl, Emu(5638647), Emu(4200000), Emu(914400), Emu(38100), BRAND)
add_text(sl, 0, Emu(4600000), W, Emu(548640),
         "Proposta T\u00e9cnica para NeuralMind  |  Fevereiro 2026  |  Confidencial\n"
         "Pre-Seed  |  Beta Privado",
         size=12, color=MUTED, align=PP_ALIGN.CENTER)


# ============================================================
# SLIDE 2: QUEM SOMOS
# ============================================================
sl = prs.slides.add_slide(prs.slide_layouts[6])
set_slide_bg(sl)
add_badge(sl, MARGIN, Emu(548640), "QUEM SOMOS")
add_text(sl, MARGIN, Emu(1097280), Emu(10058400), Emu(1097280),
         "Estamos construindo uma nova forma\nde treinar modelos de IA.",
         size=32, color=WHITE, bold=True)
add_accent_line(sl, MARGIN, Emu(2400000))

card_w = Emu(3291840)
card_h = Emu(1600000)
for i, (num, label, desc) in enumerate([
    ("at\u00e9 70%", "Mais Barato",
     "Nossa meta \u00e9 reduzir custos de\ntreinamento comparado a AWS,\nAzure e GCP"),
    ("GPUs Ociosas", "Aproveitamento Inteligente",
     "Conectamos GPUs consumer\n(RTX 3090/4090/5070) que hoje\nficam paradas pelo mundo"),
    ("E2E", "Seguran\u00e7a desde o Dia 1",
     "Criptografia ponta-a-ponta,\nisolamento de processos e\nprote\u00e7\u00e3o contra ataques"),
]):
    x = Emu(MARGIN.emu + i * (card_w.emu + GAP.emu))
    y = Emu(2800000)
    add_card(sl, x, y, card_w, card_h)
    add_text(sl, Emu(x.emu+200000), Emu(y.emu+200000), Emu(card_w.emu-400000), Emu(500000),
             num, size=36, color=BRAND, bold=True)
    add_text(sl, Emu(x.emu+200000), Emu(y.emu+700000), Emu(card_w.emu-400000), Emu(300000),
             label, size=16, color=WHITE, bold=True)
    add_text(sl, Emu(x.emu+200000), Emu(y.emu+1000000), Emu(card_w.emu-400000), Emu(500000),
             desc, size=12, color=GRAY)

add_text(sl, MARGIN, Emu(4800000), Emu(10058400), Emu(1200000),
         "Fundada por Virg\u00edlio Filho  |  Escola Americana de Vit\u00f3ria (ES)\n"
         "Fase atual: Pre-Seed / Beta Privado  |  Plataforma funcional com arquitetura de produ\u00e7\u00e3o\n"
         "Byzantine Fault Tolerance, Gradient Aggregation, Write-Ahead Log, Differential Privacy e Raft Consensus",
         size=11, color=MUTED)


# ============================================================
# SLIDE 3: O DESAFIO
# ============================================================
sl = prs.slides.add_slide(prs.slide_layouts[6])
set_slide_bg(sl)
add_badge(sl, MARGIN, Emu(548640), "O DESAFIO")
add_text(sl, MARGIN, Emu(1097280), Emu(10058400), Emu(1097280),
         "Voc\u00eas j\u00e1 sabem: treinar bons modelos\nem Portugu\u00eas custa caro e demora.",
         size=32, color=WHITE, bold=True)
add_accent_line(sl, MARGIN, Emu(2400000))

for i, (icon, title, desc) in enumerate([
    ("$3.93/hr", "O pre\u00e7o de uma \u00fanica GPU H100",
     "Na AWS, cada H100 custa quase $4/hr. Para treinar um LLM de 7B par\u00e2metros do zero, isso significa mais de US$ 700 mil."),
    ("6-12 meses", "A fila para conseguir GPUs",
     "Mesmo quem pode pagar, espera meses por clusters H100. A escassez global de chips torna tudo mais dif\u00edcil."),
    ("US$ 11-44K", "S\u00f3 para adaptar um modelo ao PT",
     "Fazer continued pre-training de um LLM (7B-13B) para Portugu\u00eas custa entre US$ 11K e 44K nos provedores tradicionais."),
    ("Lock-in", "Preso a um \u00fanico provedor",
     "Al\u00e9m do compute, voc\u00ea paga taxas de transfer\u00eancia de dados, armazenamento e rede que somam 20-40% a mais na conta."),
]):
    y_pos = Emu(2800000 + i * 800000)
    add_dot(sl, MARGIN, Emu(y_pos.emu + 73000))
    add_text(sl, Emu(MARGIN.emu+300000), y_pos, Emu(2200000), Emu(300000),
             icon, size=18, color=BRAND, bold=True)
    add_text(sl, Emu(MARGIN.emu+2600000), y_pos, Emu(7500000), Emu(300000),
             title, size=16, color=WHITE, bold=True)
    add_text(sl, Emu(MARGIN.emu+2600000), Emu(y_pos.emu+280000), Emu(7500000), Emu(500000),
             desc, size=12, color=GRAY)


# ============================================================
# SLIDE 4: ARQUITETURA
# ============================================================
sl = prs.slides.add_slide(prs.slide_layouts[6])
set_slide_bg(sl)
add_badge(sl, MARGIN, Emu(548640), "COMO FUNCIONA")
add_text(sl, MARGIN, Emu(1097280), Emu(10058400), Emu(640080),
         "Por dentro da Elysium: como seu modelo \u00e9 treinado",
         size=32, color=WHITE, bold=True)
add_accent_line(sl, MARGIN, Emu(1920240))

# Top row: 3 architecture boxes
arch_boxes = [
    ("Voc\u00ea envia o job", "A NeuralMind submete o\ntreinamento pelo SDK,\nDashboard ou API"),
    ("N\u00f3s orquestramos", "O servidor central distribui\nas tarefas, gerencia\ncertificados e monitora tudo"),
    ("GPUs trabalham juntas", "Dezenas ou centenas de GPUs\nprocessam em paralelo\ne devolvem os resultados"),
]
box_w = Emu(2800000)
box_h = Emu(1200000)
box_gap = Emu(600000)
arrow_w = Emu(500000)
for i, (title, desc) in enumerate(arch_boxes):
    x = Emu(MARGIN.emu + i * (box_w.emu + box_gap.emu + arrow_w.emu))
    y = Emu(2300000)
    add_card(sl, x, y, box_w, box_h, BG_CARD2)
    add_text(sl, Emu(x.emu+150000), Emu(y.emu+100000), Emu(box_w.emu-300000), Emu(250000),
             title, size=14, color=BRAND, bold=True, align=PP_ALIGN.CENTER)
    add_text(sl, Emu(x.emu+150000), Emu(y.emu+400000), Emu(box_w.emu-300000), Emu(700000),
             desc, size=11, color=GRAY, align=PP_ALIGN.CENTER)
    if i < 2:
        ax = Emu(x.emu + box_w.emu + 50000)
        add_text(sl, ax, Emu(y.emu+400000), arrow_w, Emu(300000),
                 "\u25B6\u25B6\u25B6", size=16, color=BRAND, bold=True, align=PP_ALIGN.CENTER)

# Bottom row: 3 feature cards
feat_w = Emu(3291840)
feat_h = Emu(2400000)
for i, (title, items) in enumerate([
    ("Agrega\u00e7\u00e3o de Gradientes", [
        "  Resultados parciais s\u00e3o combinados por regi\u00e3o",
        "  Mediana ponderada filtra contribui\u00e7\u00f5es ruins",
        "  Detec\u00e7\u00e3o autom\u00e1tica de outliers",
        "  Log de escrita antecipada garante que nada se perde",
    ]),
    ("Paralelismo de Dados", [
        "  O dataset \u00e9 dividido entre as GPUs",
        "  Cada uma treina com seu peda\u00e7o",
        "  Gradientes s\u00e3o comprimidos (Top-K) para economizar banda",
        "  Redu\u00e7\u00e3o de 10-50x no tr\u00e1fego de rede",
    ]),
    ("Modelos Suportados", [
        "  LLMs: LLaMA, Mistral, Gemma, Qwen, BERT",
        "  Alinhamento: DPO, PPO, ORPO, KTO",
        "  Vis\u00e3o: ViT, LLaVA",
        "  \u00c1udio: Whisper fine-tuning",
    ]),
]):
    x = Emu(MARGIN.emu + i * (feat_w.emu + GAP.emu))
    y = Emu(3900000)
    add_card(sl, x, y, feat_w, feat_h)
    add_text(sl, Emu(x.emu+200000), Emu(y.emu+150000), Emu(feat_w.emu-400000), Emu(300000),
             title, size=14, color=BRAND, bold=True)
    add_multiline(sl, Emu(x.emu+200000), Emu(y.emu+500000), Emu(feat_w.emu-400000), Emu(1800000),
                  items, size=11, color=GRAY)


# ============================================================
# SLIDE 5: SEGURANCA
# ============================================================
sl = prs.slides.add_slide(prs.slide_layouts[6])
set_slide_bg(sl)
add_badge(sl, MARGIN, Emu(548640), "SEGURAN\u00c7A")
add_text(sl, MARGIN, Emu(1097280), Emu(10058400), Emu(1097280),
         "Levamos seguran\u00e7a a s\u00e9rio: seus dados\ne modelos ficam protegidos em cada etapa.",
         size=32, color=WHITE, bold=True)
add_accent_line(sl, MARGIN, Emu(2400000))

layers = [
    ("Identidade verificada (mTLS)", "TRANSPORTE", [
        "  Cada m\u00e1quina recebe um certificado \u00fanico de curta dura\u00e7\u00e3o",
        "  O servidor funciona como autoridade certificadora",
        "  Valida\u00e7\u00e3o por hardware fingerprint (desafio-resposta)",
        "  M\u00e1quinas suspeitas s\u00e3o desconectadas na hora",
    ]),
    ("Tudo criptografado ponta-a-ponta", "DADOS", [
        "  Troca de chaves segura (X25519) + cifra moderna (ChaCha20)",
        "  Escolha autom\u00e1tica do melhor algoritmo para o hardware",
        "  Chaves mudam a cada etapa (forward secrecy)",
        "  Nem n\u00f3s conseguimos ler os gradientes em tr\u00e2nsito",
    ]),
    ("Cada processo roda isolado", "PROCESSO", [
        "  O treinamento acontece em sandbox separado",
        "  A mem\u00f3ria \u00e9 travada: n\u00e3o vai pro disco (sem swap)",
        "  Dados sens\u00edveis s\u00e3o zerados ao liberar mem\u00f3ria",
        "  Privacidade diferencial dispon\u00edvel quando necess\u00e1rio",
    ]),
    ("Prote\u00e7\u00e3o contra sabotagem", "INTEGRIDADE", [
        "  Resultados s\u00e3o combinados por mediana (n\u00e3o m\u00e9dia simples)",
        "  Contribui\u00e7\u00f5es fora do padr\u00e3o s\u00e3o descartadas",
        "  Impede que uma GPU maliciosa corrompa o modelo",
        "  Cadeia de provas de computa\u00e7\u00e3o para auditoria",
    ]),
]

card_w = Emu(5000000)
card_h = Emu(1700000)
for i, (title, badge_txt, items) in enumerate(layers):
    col = i % 2
    row = i // 2
    x = Emu(MARGIN.emu + col * (card_w.emu + GAP.emu))
    y = Emu(2700000 + row * (card_h.emu + 200000))
    add_card(sl, x, y, card_w, card_h)

    bw = Emu(len(badge_txt) * 100000 + 300000)
    badge = add_rounded_rect(sl, Emu(x.emu+200000), Emu(y.emu+150000), bw, Emu(220000), BG_CARD2)
    tf = badge.text_frame; p = tf.paragraphs[0]; p.alignment = PP_ALIGN.CENTER
    r = p.add_run(); r.text = badge_txt
    r.font.size = Pt(8); r.font.bold = True; r.font.color.rgb = BRAND; r.font.name = "Calibri"

    add_text(sl, Emu(x.emu+200000), Emu(y.emu+420000), Emu(card_w.emu-400000), Emu(300000),
             title, size=14, color=WHITE, bold=True)
    add_multiline(sl, Emu(x.emu+200000), Emu(y.emu+720000), Emu(card_w.emu-400000), Emu(900000),
                  items, size=10, color=GRAY)


# ============================================================
# SLIDE 6: COMPARACAO DE CUSTOS
# ============================================================
sl = prs.slides.add_slide(prs.slide_layouts[6])
set_slide_bg(sl)
add_badge(sl, MARGIN, Emu(548640), "ECONOMIA")
add_text(sl, MARGIN, Emu(1097280), Emu(10058400), Emu(640080),
         "Na pr\u00e1tica, quanto isso pode economizar?",
         size=32, color=WHITE, bold=True)
add_accent_line(sl, MARGIN, Emu(1920240))

table = [
    ("Provedor",               "$/GPU/hr",    "BERT-Large\n(~24h 8xGPU)", "LLM 7B\nCont. Pre-train", "LLM 13B\nCont. Pre-train"),
    ("AWS (H100 on-demand)",   "$3.93",       "$754",                      "$21,600",                  "$43,200"),
    ("Azure (H100 on-demand)", "$12.29",      "$2,360",                    "$67,600",                  "$135,200"),
    ("GCP (H100 on-demand)",   "$3.00",       "$576",                      "$16,500",                  "$33,000"),
    ("AWS (Spot)",             "$2.50",       "$480",                      "$13,750",                  "$27,500"),
    ("Elysium (proje\u00e7\u00e3o beta)", "$0.80-1.20",  "$154-230",                  "$4,400-6,600",             "$8,800-13,200"),
]

col_ws = [Emu(3000000), Emu(1500000), Emu(1800000), Emu(2200000), Emu(2200000)]
row_h = Emu(420000)
ty = Emu(2200000)

for ri, row in enumerate(table):
    y = Emu(ty.emu + ri * row_h.emu)
    if ri == 0:
        bg = BG_CARD2
    elif ri == len(table) - 1:
        bg = DARK_GREEN
    else:
        bg = BG_CARD if ri % 2 == 1 else BG_CARD2

    xoff = MARGIN.emu
    for ci, cell in enumerate(row):
        cw = col_ws[ci]
        add_rect(sl, Emu(xoff), y, cw, row_h, bg)
        if ri == 0:
            tc, ts, tb = BRAND, 10, True
        elif ri == len(table) - 1:
            tc, ts, tb = BRAND_LIGHT, 12, True
        elif "Azure" in str(row[0]) and ci > 0:
            tc, ts, tb = DANGER, 12, True
        else:
            tc = WHITE if ci == 0 else GRAY
            ts, tb = 12, False
        add_text(sl, Emu(xoff+100000), y, Emu(cw.emu-200000), row_h,
                 cell, size=ts, color=tc, bold=tb,
                 align=PP_ALIGN.CENTER if ci > 0 else PP_ALIGN.LEFT)
        xoff += cw.emu

total_w = sum(c.emu for c in col_ws)
cy = Emu(ty.emu + len(table) * row_h.emu + 300000)
add_card(sl, MARGIN, cy, Emu(total_w), Emu(1200000), DARK_GREEN)
add_text(sl, Emu(MARGIN.emu+300000), Emu(cy.emu+100000), Emu(total_w-600000), Emu(400000),
         "Proje\u00e7\u00e3o de economia para a NeuralMind (com base nos custos atuais de mercado):", size=14, color=GRAY)
add_text(sl, Emu(MARGIN.emu+300000), Emu(cy.emu+400000), Emu(3500000), Emu(500000),
         "70-80%", size=42, color=BRAND, bold=True)
add_text(sl, Emu(MARGIN.emu+3900000), Emu(cy.emu+450000), Emu(6000000), Emu(600000),
         "de redu\u00e7\u00e3o estimada vs provedores tradicionais\n"
         "Sem taxas surpresa de transfer\u00eancia, armazenamento ou rede.\n"
         "Valores finais validados durante o piloto.",
         size=12, color=GRAY)


# ============================================================
# SLIDE 7: CENARIOS
# ============================================================
sl = prs.slides.add_slide(prs.slide_layouts[6])
set_slide_bg(sl)
add_badge(sl, MARGIN, Emu(548640), "NA PR\u00c1TICA")
add_text(sl, MARGIN, Emu(1097280), Emu(10058400), Emu(640080),
         "O que a NeuralMind poderia fazer com a Elysium?",
         size=32, color=WHITE, bold=True)
add_accent_line(sl, MARGIN, Emu(1920240))

scenarios = [
    ("01", "Pr\u00f3xima gera\u00e7\u00e3o\ndo BERTimbau",
     "Imagina treinar a nova vers\u00e3o do\nBERTimbau gastando uma fra\u00e7\u00e3o do\nque custaria no Google Cloud.",
     "BERT-Large: ~$150 vs $750 (AWS)\nBERT-XL: ~$800 vs $4,000 (AWS)",
     "Economia estimada: ~80%"),
    ("02", "LLM em Portugu\u00eas\npara dom\u00ednio espec\u00edfico",
     "Adaptar um LLaMA ou Mistral para\nPortugu\u00eas jur\u00eddico, m\u00e9dico ou\nregulat\u00f3rio via continued pre-training.",
     "7B params: ~$5K vs $22K (AWS)\n13B params: ~$10K vs $44K (AWS)",
     "Economia estimada: ~75%"),
    ("03", "Alinhamento com\nRLHF / DPO",
     "Refinar modelos para responder\nmelhor no contexto da NeuralMind\nusando feedback humano.",
     "DPO 7B: ~$200 vs $800 (AWS)\nPPO + reward model: ~$500 vs $2K",
     "Economia estimada: ~75%"),
]

card_w = Emu(3291840)
card_h = Emu(3800000)
for i, (num, title, desc, costs, saving) in enumerate(scenarios):
    x = Emu(MARGIN.emu + i * (card_w.emu + GAP.emu))
    y = Emu(2200000)
    add_card(sl, x, y, card_w, card_h)
    add_text(sl, Emu(x.emu+200000), Emu(y.emu+150000), Emu(900000), Emu(500000),
             num, size=36, color=BRAND, bold=True)
    add_text(sl, Emu(x.emu+200000), Emu(y.emu+700000), Emu(card_w.emu-400000), Emu(400000),
             title, size=16, color=WHITE, bold=True)
    add_text(sl, Emu(x.emu+200000), Emu(y.emu+1150000), Emu(card_w.emu-400000), Emu(1000000),
             desc, size=11, color=GRAY)
    # divider
    add_rect(sl, Emu(x.emu+200000), Emu(y.emu+2100000), Emu(card_w.emu-400000), Emu(2), BORDER)
    add_text(sl, Emu(x.emu+200000), Emu(y.emu+2150000), Emu(card_w.emu-400000), Emu(600000),
             costs, size=11, color=GRAY)
    # saving badge
    add_card(sl, Emu(x.emu+200000), Emu(y.emu+3100000), Emu(card_w.emu-400000), Emu(400000), DARK_GREEN)
    add_text(sl, Emu(x.emu+200000), Emu(y.emu+3150000), Emu(card_w.emu-400000), Emu(300000),
             saving, size=16, color=BRAND, bold=True, align=PP_ALIGN.CENTER)


# ============================================================
# SLIDE 8: PRIVACIDADE (reescrito - mais didatico)
# ============================================================
sl = prs.slides.add_slide(prs.slide_layouts[6])
set_slide_bg(sl)
add_badge(sl, MARGIN, Emu(548640), "A GRANDE PERGUNTA")
add_text(sl, MARGIN, Emu(1097280), Emu(10058400), Emu(640080),
         "\"Mas se s\u00e3o GPUs de terceiros,\ncomo garanto que meus dados n\u00e3o vazam?\"",
         size=30, color=WHITE, bold=True)
add_accent_line(sl, MARGIN, Emu(2200000))

# Left side: the concern explained
left_w = Emu(5200000)
add_text(sl, MARGIN, Emu(2500000), left_w, Emu(400000),
         "Entendemos essa preocupa\u00e7\u00e3o. Por isso desenhamos o sistema assim:",
         size=14, color=GRAY)

concerns = [
    ("Nenhuma GPU v\u00ea o dataset completo",
     "O dataset \u00e9 dividido em fragmentos antes de sair do seu ambiente. "
     "Cada GPU recebe apenas um peda\u00e7o pequeno, j\u00e1 criptografado. "
     "\u00c9 como entregar uma pe\u00e7a de quebra-cabe\u00e7a sem a imagem da caixa."),
    ("O que trafega na rede s\u00e3o gradientes, n\u00e3o dados",
     "As GPUs nunca enviam seus dados de volta. Elas enviam apenas os "
     "gradientes \u2014 n\u00fameros matem\u00e1ticos que indicam como o modelo deve "
     "ajustar seus pesos. \u00c9 imposs\u00edvel reconstruir os dados originais a partir deles."),
    ("Tudo \u00e9 criptografado do in\u00edcio ao fim",
     "Usamos criptografia moderna (ChaCha20 / AES-256) com chaves que "
     "mudam a cada etapa do treinamento. Mesmo que algu\u00e9m intercepte "
     "o tr\u00e1fego, s\u00f3 vai encontrar dados ileg\u00edveis."),
    ("M\u00e1quinas maliciosas n\u00e3o conseguem sabotar",
     "Cada resultado \u00e9 verificado estatisticamente. Se uma GPU tentar "
     "enviar gradientes corrompidos ou maliciosos, o sistema detecta "
     "e descarta automaticamente. \u00c9 o que chamamos de Byzantine Fault Tolerance."),
]

cy = Emu(2950000)
for i, (title, desc) in enumerate(concerns):
    add_dot(sl, MARGIN, Emu(cy.emu + 65000))
    add_text(sl, Emu(MARGIN.emu + 250000), cy, left_w, Emu(250000),
             title, size=13, color=WHITE, bold=True)
    add_text(sl, Emu(MARGIN.emu + 250000), Emu(cy.emu + 250000), left_w, Emu(600000),
             desc, size=10, color=GRAY)
    cy = Emu(cy.emu + 850000)

# Right side: visual summary card
rx = Emu(MARGIN.emu + 5600000)
rw = Emu(5200000)
rh = Emu(3700000)
ry = Emu(2500000)
add_card(sl, rx, ry, rw, rh, BG_CARD2)
add_text(sl, Emu(rx.emu + 250000), Emu(ry.emu + 200000), Emu(rw.emu - 500000), Emu(300000),
         "Resumo: o que cada parte v\u00ea", size=14, color=BRAND, bold=True)

summary_items = [
    ("A NeuralMind", "V\u00ea tudo: envia o job, acompanha\nm\u00e9tricas em tempo real e recebe\no modelo treinado no final.", WHITE),
    ("O servidor Elysium", "Orquestra as tarefas, mas n\u00e3o\nacessa conte\u00fado dos dados nem\ndo modelo \u2014 s\u00f3 metadados.", GRAY),
    ("Cada GPU worker", "Recebe um fragmento criptografado,\nprocessa e devolve gradientes.\nNunca v\u00ea o dataset completo.", GRAY),
    ("Um atacante externo", "V\u00ea tr\u00e1fego criptografado e\nileg\u00edvel. Sem chaves, sem acesso.\nForward secrecy em cada step.", MUTED),
]

sy = Emu(ry.emu + 550000)
for i, (actor, sees, clr) in enumerate(summary_items):
    add_text(sl, Emu(rx.emu + 250000), sy, Emu(rw.emu - 500000), Emu(250000),
             actor, size=12, color=BRAND, bold=True)
    add_text(sl, Emu(rx.emu + 250000), Emu(sy.emu + 220000), Emu(rw.emu - 500000), Emu(550000),
             sees, size=10, color=clr)
    sy = Emu(sy.emu + 750000)


# ============================================================
# SLIDE 9: SDK
# ============================================================
sl = prs.slides.add_slide(prs.slide_layouts[6])
set_slide_bg(sl)
add_badge(sl, MARGIN, Emu(548640), "INTEGRA\u00c7\u00c3O")
add_text(sl, MARGIN, Emu(1097280), Emu(10058400), Emu(640080),
         "Come\u00e7ar \u00e9 simples: poucas linhas de Python",
         size=32, color=WHITE, bold=True)
add_accent_line(sl, MARGIN, Emu(1920240))

code = (
    'import elysium_sdk as els\n'
    '\n'
    '# Configurar\n'
    'els.configure(api_key="elk_...")\n'
    '\n'
    '# Fine-tuning BERTimbau com LoRA\n'
    'job = els.train(\n'
    '    model_id="neuralmind/bert-large-portuguese-cased",\n'
    '    dataset="seu-dataset-juridico.jsonl",\n'
    '    lora=els.LoRAConfig(r=16, alpha=32),\n'
    '    epochs=3,\n'
    '    learning_rate=2e-5\n'
    ')\n'
    '\n'
    '# Monitorar em tempo real\n'
    'job.stream()\n'
    '\n'
    '# Baixar modelo treinado\n'
    'job.download("./bertimbau-juridico-finetuned")'
)

add_card(sl, MARGIN, Emu(2200000), Emu(6500000), Emu(4000000), CODE_BG)
add_text(sl, Emu(MARGIN.emu+300000), Emu(2350000), Emu(6000000), Emu(3800000),
         code, size=11, color=BRAND_LIGHT, font_name="Consolas")

rx = Emu(MARGIN.emu + 6800000)
rw = Emu(4000000)
for i, (title, desc) in enumerate([
    ("Sem complica\u00e7\u00e3o", "Configure, submeta e monitore\ncom poucos comandos."),
    ("Funciona com HuggingFace", "Qualquer modelo do Hub:\nBERTimbau, LLaMA, Mistral, etc."),
    ("Acompanhe em tempo real", "Dashboard mostra loss, throughput,\nuso de GPU e custo acumulado."),
    ("CLI para quem prefere terminal", "els train llm --model bert-large\n--dataset data.jsonl --lora-rank 16"),
]):
    by = Emu(2300000 + i * 950000)
    add_dot(sl, rx, Emu(by.emu + 73000))
    add_text(sl, Emu(rx.emu+250000), by, Emu(rw.emu-250000), Emu(300000),
             title, size=14, color=WHITE, bold=True)
    add_text(sl, Emu(rx.emu+250000), Emu(by.emu+300000), Emu(rw.emu-250000), Emu(500000),
             desc, size=11, color=GRAY)


# ============================================================
# SLIDE 10: PROXIMOS PASSOS
# ============================================================
sl = prs.slides.add_slide(prs.slide_layouts[6])
set_slide_bg(sl)
add_badge(sl, MARGIN, Emu(548640), "VAMOS CONVERSAR")
add_text(sl, MARGIN, Emu(1097280), Emu(10058400), Emu(1097280),
         "Como podemos come\u00e7ar juntos?",
         size=36, color=WHITE, bold=True)
add_accent_line(sl, MARGIN, Emu(2500000))

steps = [
    ("01", "Piloto gratuito, sem risco",
     "Colocamos a Elysium \u00e0 disposi\u00e7\u00e3o\n"
     "para voc\u00eas rodarem um treinamento\n"
     "real \u2014 BERTimbau, fine-tuning jur\u00eddico,\n"
     "o que fizer sentido. Sem custo."),
    ("02", "Comparamos lado a lado",
     "Rodamos o mesmo job na AWS e na\n"
     "Elysium. Entregamos um relat\u00f3rio\n"
     "com custo, tempo e qualidade.\n"
     "Voc\u00eas decidem com dados na m\u00e3o."),
    ("03", "Se fizer sentido, crescemos juntos",
     "Se os resultados forem bons, podemos\n"
     "evoluir para um plano com SLA,\n"
     "GPUs dedicadas e integra\u00e7\u00e3o direta\n"
     "no pipeline de voc\u00eas."),
]

card_w = Emu(3291840)
card_h = Emu(2800000)
for i, (num, title, desc) in enumerate(steps):
    x = Emu(MARGIN.emu + i * (card_w.emu + GAP.emu))
    y = Emu(2800000)
    add_card(sl, x, y, card_w, card_h)
    add_text(sl, Emu(x.emu+250000), Emu(y.emu+200000), Emu(900000), Emu(500000),
             num, size=42, color=BRAND, bold=True)
    add_text(sl, Emu(x.emu+250000), Emu(y.emu+800000), Emu(card_w.emu-500000), Emu(300000),
             title, size=18, color=WHITE, bold=True)
    add_text(sl, Emu(x.emu+250000), Emu(y.emu+1200000), Emu(card_w.emu-500000), Emu(1400000),
             desc, size=13, color=GRAY)

add_text(sl, 0, Emu(6000000), W, Emu(365760),
         "Virg\u00edlio Filho  |  virgiliolrf2@gmail.com  |  +55 27 99795-0352  |  Elysium Corporation",
         size=12, color=MUTED, align=PP_ALIGN.CENTER)


# ============================================================
# SLIDE 11: OBRIGADO
# ============================================================
sl = prs.slides.add_slide(prs.slide_layouts[6])
set_slide_bg(sl)
add_rect(sl, 0, 0, W, Emu(50800), BRAND)
add_text(sl, 0, Emu(2200000), W, Emu(914400),
         "Obrigado", size=52, color=WHITE, bold=True, align=PP_ALIGN.CENTER)
add_text(sl, 0, Emu(3200000), W, Emu(548640),
         "Elysium Corporation", size=22, color=BRAND, bold=True, align=PP_ALIGN.CENTER)
add_rect(sl, Emu(5638647), Emu(3900000), Emu(914400), Emu(38100), BRAND)
add_text(sl, 0, Emu(4300000), W, Emu(365760),
         "Virg\u00edlio Filho  |  Fundador", size=14, color=GRAY, align=PP_ALIGN.CENTER)
add_text(sl, 0, Emu(4650000), W, Emu(365760),
         "virgiliolrf2@gmail.com  |  +55 27 99795-0352",
         size=12, color=MUTED, align=PP_ALIGN.CENTER)
add_text(sl, 0, Emu(5100000), W, Emu(365760),
         "Escola Americana de Vit\u00f3ria (ES)  |  Brasil",
         size=11, color=MUTED, align=PP_ALIGN.CENTER)


# ============================================================
# SAVE
# ============================================================
out = "Elysium_NeuralMind_Proposta_v2.pptx"
prs.save(out)
print(f"OK: {out} ({len(prs.slides)} slides)")
