# -*- coding: utf-8 -*-
"""Build Elysium NeuralMind Proposta v3 — updated with real architecture."""

from pptx import Presentation
from pptx.util import Pt, Emu
from pptx.enum.text import PP_ALIGN
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE

# ── Design Tokens ─────────────────────────────────────────────────
BG       = RGBColor(0x0D, 0x11, 0x17)
ACCENT   = RGBColor(0x10, 0xB9, 0x81)
WHITE    = RGBColor(0xF0, 0xF6, 0xFC)
GRAY     = RGBColor(0x8B, 0x94, 0x9E)
DIM      = RGBColor(0x48, 0x4F, 0x58)
CARD_BG  = RGBColor(0x16, 0x1B, 0x22)
CARD_BD  = RGBColor(0x2D, 0x33, 0x3B)
AMBER    = RGBColor(0xF5, 0xA6, 0x23)
ELYSIUM_DARK = RGBColor(0x10, 0x2E, 0x23)

SLIDE_W = 12191695
SLIDE_H = 6858000
MARGIN  = 731520
FONT    = "Calibri"

prs = Presentation()
prs.slide_width  = SLIDE_W
prs.slide_height = SLIDE_H


# ── Helpers ───────────────────────────────────────────────────────
def set_bg(slide, color=BG):
    bg = slide.background.fill
    bg.solid()
    bg.fore_color.rgb = color

def accent_bar(slide, left=0, top=0, width=SLIDE_W, height=50800, color=ACCENT):
    shape = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, left, top, width, height)
    shape.fill.solid()
    shape.fill.fore_color.rgb = color
    shape.line.fill.background()

def txt(slide, left, top, width, height, text, size=12, bold=False,
        color=WHITE, align=PP_ALIGN.LEFT, font_name=FONT):
    box = slide.shapes.add_textbox(left, top, width, height)
    box.text_frame.word_wrap = True
    p = box.text_frame.paragraphs[0]
    p.text = text
    p.font.size = Pt(size)
    p.font.bold = bold
    p.font.color.rgb = color
    p.font.name = font_name
    p.alignment = align
    return box

def badge(slide, left, top, text, width=None, bg_color=ACCENT,
          text_color=RGBColor(0x0D, 0x11, 0x17)):
    w = width or Pt(len(text) * 10 + 30)
    shape = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, left, top, w, 320040)
    shape.fill.solid()
    shape.fill.fore_color.rgb = bg_color
    shape.line.fill.background()
    tf = shape.text_frame
    tf.word_wrap = False
    p = tf.paragraphs[0]
    p.text = text
    p.font.size = Pt(11)
    p.font.bold = True
    p.font.color.rgb = text_color
    p.font.name = FONT
    p.alignment = PP_ALIGN.CENTER
    tf.margin_top = Pt(4)
    tf.margin_bottom = Pt(4)

def card(slide, left, top, width, height, bg_color=CARD_BG, border_color=CARD_BD):
    shape = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, left, top, width, height)
    shape.fill.solid()
    shape.fill.fore_color.rgb = bg_color
    shape.line.color.rgb = border_color
    shape.line.width = Pt(1)

def stat_card(slide, left, top, value, label, description, w=3291840):
    card(slide, left, top, w, 1600000)
    txt(slide, left+Pt(15), top+Pt(15), w-Pt(30), Pt(40), value,
        size=36, bold=True, color=ACCENT)
    txt(slide, left+Pt(15), top+Pt(55), w-Pt(30), Pt(22), label,
        size=16, bold=True, color=WHITE)
    txt(slide, left+Pt(15), top+Pt(82), w-Pt(30), Pt(50), description,
        size=12, color=GRAY)

def blank():
    return prs.slides.add_slide(prs.slide_layouts[6])


# ══════════════════════════════════════════════════════════════════
# SLIDE 1 — COVER
# ══════════════════════════════════════════════════════════════════
s = blank(); set_bg(s)
accent_bar(s)
txt(s, 0, 2200000, SLIDE_W, 914400,
    "Elysium", size=52, bold=True, color=WHITE, align=PP_ALIGN.CENTER)
txt(s, 0, 3200000, SLIDE_W, 548640,
    "Treine IA distribuída. Pague uma fração. Mantenha controle total.",
    size=22, color=GRAY, align=PP_ALIGN.CENTER)
accent_bar(s, left=SLIDE_W//2 - 457200, top=4000000, width=914400, height=38100)
txt(s, 0, 4400000, SLIDE_W, 400000,
    "Proposta Técnica para NeuralMind  |  Fevereiro 2026  |  Confidencial",
    size=12, color=DIM, align=PP_ALIGN.CENTER)
txt(s, 0, 4850000, SLIDE_W, 400000,
    "~80K LOC  |  167 endpoints  |  Arquitetura de produção  |  Beta privado",
    size=11, color=DIM, align=PP_ALIGN.CENTER)
accent_bar(s, top=SLIDE_H - 50800)


# ══════════════════════════════════════════════════════════════════
# SLIDE 2 — QUEM SOMOS
# ══════════════════════════════════════════════════════════════════
s = blank(); set_bg(s)
accent_bar(s, left=MARGIN, top=2400000, width=731520, height=50800)
badge(s, MARGIN, 548640, "QUEM SOMOS", width=1500000)
txt(s, MARGIN, 1097280, 10058400, 1097280,
    "Treinar um bom modelo de IA não\ndeveria custar uma fortuna.",
    size=32, bold=True, color=WHITE)

col_w = 3291840; gap = 365760; x0 = MARGIN; y0 = 2800000
stat_card(s, x0, y0,
    "até 70%", "Mais barato",
    "Usamos GPUs consumer ociosas pelo\nmundo — sem datacenter próprio,\nsem markup de cloud provider.")
stat_card(s, x0 + col_w + gap, y0,
    "80K LOC", "Plataforma real",
    "Não é whitepaper. É código rodando:\norquestração, billing, segurança,\ndashboard e SDK funcionais.")
stat_card(s, x0 + 2*(col_w + gap), y0,
    "E2E", "Segurança nativa",
    "Ed25519 mTLS, ChaCha20/AES-256,\nforward secrecy por step, Byzantine\nFault Tolerance e Differential Privacy.")

txt(s, MARGIN, 4800000, 10058400, 400000,
    "Fundada por Virgílio Filho  |  Escola Americana de Vitória (ES)",
    size=11, color=DIM)
txt(s, MARGIN, 5100000, 10058400, 400000,
    "Fase: Pre-Seed / Beta Privado  |  167 endpoints, 21 serviços, React dashboard, SDK Python",
    size=11, color=DIM)


# ══════════════════════════════════════════════════════════════════
# SLIDE 3 — O DESAFIO
# ══════════════════════════════════════════════════════════════════
s = blank(); set_bg(s)
accent_bar(s, left=MARGIN, top=2400000, width=731520, height=50800)
badge(s, MARGIN, 548640, "O DESAFIO", width=1390000)
txt(s, MARGIN, 1097280, 10058400, 1097280,
    "Vocês já sabem: treinar bons modelos\nem Português custa caro e demora.",
    size=32, bold=True, color=WHITE)

items = [
    ("$3.93/hr", "O preço de uma única GPU H100",
     "Na AWS, cada H100 custa quase $4/hr. Treinar um LLM 7B do zero passa de US$ 700K. E o custo real é ainda maior com rede, storage e egress."),
    ("6-12 meses", "A fila para conseguir GPUs",
     "Mesmo quem pode pagar espera meses por clusters H100/H200. A escassez global de chips não tem previsão de acabar antes de 2027."),
    ("US$ 11-44K", "Só para adaptar um modelo ao PT",
     "Continued pre-training de um LLM (7B-13B) para Português custa entre US$ 11K e 44K nos provedores tradicionais. Fine-tuning com LoRA: US$ 150-800."),
    ("Lock-in", "Preso a um único provedor",
     "Além do compute, taxas de transferência, armazenamento e rede somam 20-40% extras. Migrar é caro e doloroso."),
]

y = 2800000
for val, title, desc in items:
    dot = s.shapes.add_shape(MSO_SHAPE.OVAL, MARGIN, y + 73000, 109728, 109728)
    dot.fill.solid(); dot.fill.fore_color.rgb = ACCENT; dot.line.fill.background()
    txt(s, MARGIN + 300000, y, 2200000, 300000, val, size=18, bold=True, color=ACCENT)
    txt(s, MARGIN + 2600000, y, 7500000, 300000, title, size=16, bold=True, color=WHITE)
    txt(s, MARGIN + 2600000, y + 280000, 7500000, 500000, desc, size=12, color=GRAY)
    y += 650000


# ══════════════════════════════════════════════════════════════════
# SLIDE 4 — ARQUITETURA REAL (3 colunas)
# ══════════════════════════════════════════════════════════════════
s = blank(); set_bg(s)
accent_bar(s, left=MARGIN, top=2200000, width=731520, height=50800)
badge(s, MARGIN, 548640, "ARQUITETURA", width=1700000)
txt(s, MARGIN, 1097280, 10058400, 1000000,
    "Por dentro da Elysium: o que já existe\ne funciona hoje.",
    size=32, bold=True, color=WHITE)

col_w = 3200000; col_gap = 280000; y0 = 2500000; card_h = 3700000

columns = [
    ("ORQUESTRAÇÃO", "elysium_master.py — 11K LOC", [
        ("Flask API — 167 rotas",          "Job scheduling, heartbeat, task dispatch,\ncheckpoint, download, billing, SSE."),
        ("Orchestrator + TaskQueue",        "Work-stealing com batch adaptativo.\nRedis opcional, fallback in-memory."),
        ("Multi-job concorrente",           "Até 5 jobs simultâneos com prioridade\npor plano (free → enterprise)."),
        ("Coordinator hierárquico",         "Workers → State → Country → Global.\nReduz comunicação de O(N) para O(log N)."),
        ("Prometheus + Dashboard",          "47 métricas: jobs, workers, GPU util,\nlatência, billing. React+TypeScript."),
    ]),
    ("WORKER & TRAINING", "elysium_node.py + els/ library", [
        ("LLMs",                  "LLaMA, Mistral, Gemma, Qwen, Phi, BERT.\nLoRA, QLoRA (4-bit), full fine-tuning."),
        ("Alinhamento",           "DPO, PPO, ORPO, KTO via trl.\nReward model + preference datasets."),
        ("Vision & Audio",        "ViT, LLaVA, Qwen-VL.\nWhisper fine-tuning (ASR em PT)."),
        ("Gradient Compression",  "Top-K sparsification + error feedback.\nRedução 10-50x no tráfego de rede."),
        ("Sandbox isolado",       "Cada treino roda em subprocess separado.\nMemory lock, zero-on-free, sem swap."),
    ]),
    ("SEGURANÇA & CRYPTO", "3 gerações de crypto implementadas", [
        ("mTLS com Ed25519 CA",        "Certificados de 24h por node.\nChallenge-response + hardware fingerprint."),
        ("Crypto V3 adaptativo",       "Auto-detecta AES-NI vs ChaCha20.\nRatcheting keys (forward secrecy/step)."),
        ("Pipeline zero-overhead",     "Encryption paralela com ThreadPool.\nEsconde latência atrás do PCIe transfer."),
        ("Byzantine Fault Tolerance",  "Mediana ponderada + outlier rejection.\nDescarta gradientes corrompidos (>2σ)."),
        ("WAL + Differential Privacy", "Write-ahead log com fsync por entry.\nDP opcional (ε-budget, noise clipping)."),
    ]),
]

for ci, (col_title, col_sub, items) in enumerate(columns):
    x = MARGIN + ci * (col_w + col_gap)
    card(s, x, y0, col_w, card_h)
    txt(s, x+Pt(12), y0+Pt(12), col_w-Pt(24), Pt(22), col_title,
        size=13, bold=True, color=ACCENT)
    txt(s, x+Pt(12), y0+Pt(38), col_w-Pt(24), Pt(16), col_sub,
        size=10, color=DIM)
    y = y0 + Pt(58)
    for title, body in items:
        txt(s, x+Pt(12), y, col_w-Pt(24), Pt(14), title,
            size=10, bold=True, color=WHITE)
        txt(s, x+Pt(12), y+Pt(14), col_w-Pt(24), Pt(26), body,
            size=9, color=GRAY)
        y += Pt(44)


# ══════════════════════════════════════════════════════════════════
# SLIDE 5 — FLUXO DE TREINAMENTO (5 steps)
# ══════════════════════════════════════════════════════════════════
s = blank(); set_bg(s)
accent_bar(s, left=MARGIN, top=2100000, width=731520, height=50800)
badge(s, MARGIN, 548640, "FLUXO", width=1200000)
txt(s, MARGIN, 1097280, 10058400, 900000,
    "O que acontece quando a NeuralMind\nsubmete um treinamento.",
    size=32, bold=True, color=WHITE)

steps = [
    ("01", "Submissão",    "SDK, API ou Dashboard.\nMaster valida créditos, estima\ncusto e cria o job."),
    ("02", "Distribuição",  "Orchestrator divide dataset\nem batches. TaskQueue com\nwork-stealing distribui tarefas."),
    ("03", "Treinamento",   "GPUs processam em paralelo.\nGradientes comprimidos (Top-K)\ne criptografados (ChaCha20)."),
    ("04", "Agregação",     "Coordinator regional combina\ngradientes. Mediana ponderada\nfiltra contribuições suspeitas."),
    ("05", "Checkpoint",    "Pesos parciais salvos via\nWAL. Final checkpoint extraído\npara download imediato."),
]

step_w = 1900000; step_gap = 150000; x = MARGIN; y_top = 2400000
for num, title, desc in steps:
    card(s, x, y_top, step_w, 2700000)
    txt(s, x+Pt(10), y_top+Pt(10), Pt(30), Pt(30), num,
        size=24, bold=True, color=ACCENT)
    txt(s, x+Pt(10), y_top+Pt(42), step_w-Pt(20), Pt(22), title,
        size=14, bold=True, color=WHITE)
    txt(s, x+Pt(10), y_top+Pt(66), step_w-Pt(20), Pt(100), desc,
        size=10, color=GRAY)
    if num != "05":
        txt(s, x + step_w, y_top + 1000000, step_gap, Pt(20), ">",
            size=18, bold=True, color=ACCENT, align=PP_ALIGN.CENTER)
    x += step_w + step_gap

txt(s, MARGIN, 5600000, 10058400, 400000,
    "Todo o fluxo é testado E2E: upload -> job -> tasks -> checkpoint -> download (10 testes, 11s, zero GPU).",
    size=10, color=DIM)


# ══════════════════════════════════════════════════════════════════
# SLIDE 6 — SEGURANÇA DETALHADA (4 quadrantes)
# ══════════════════════════════════════════════════════════════════
s = blank(); set_bg(s)
accent_bar(s, left=MARGIN, top=2200000, width=731520, height=50800)
badge(s, MARGIN, 548640, "SEGURANÇA", width=1600000)
txt(s, MARGIN, 1097280, 10058400, 1000000,
    "Não confiamos em nenhum nó da rede.\nCada camada assume que as outras falharam.",
    size=32, bold=True, color=WHITE)

quads = [
    ("IDENTIDADE — mTLS Ed25519", [
        "CA própria emite certificados de 24 horas",
        "Challenge-response com hardware fingerprint",
        "Replay protection: cache de assinaturas (5 min)",
        "Clock drift tolerance: ±60 segundos",
    ]),
    ("TRANSPORTE — Crypto V3 Adaptativo", [
        "Auto-detecção: AES-256-GCM (10 GB/s) ou ChaCha20 (3 GB/s)",
        "Ratcheting keys: chave nova a cada step (forward secrecy)",
        "Pipeline encryption: zero overhead (esconde atrás do PCIe)",
        "Header de algoritmo: swarm heterogêneo (x86 + ARM)",
    ]),
    ("INTEGRIDADE — Byzantine Tolerance", [
        "Agregação por mediana ponderada (não média)",
        "Outlier rejection: descarta se distância > média + 2σ",
        "Fallback: mediana pura se >50% são outliers",
        "Write-Ahead Log com fsync síncrono por entry",
    ]),
    ("PROCESSO — Isolamento Total", [
        "Cada treino roda em subprocess sandbox",
        "Memory lock (mlock): dados não vão pro swap",
        "Zero-on-free: memória limpa ao liberar",
        "Differential Privacy opcional (ε-budget, Gaussian noise)",
    ]),
]

qw = 4900000; qh = 1700000; qgap = 260000; y_base = 2500000
for idx, (title, bullets) in enumerate(quads):
    col = idx % 2; row = idx // 2
    x = MARGIN + col * (qw + qgap)
    y = y_base + row * (qh + qgap)
    card(s, x, y, qw, qh)
    txt(s, x+Pt(12), y+Pt(10), qw-Pt(24), Pt(18), title,
        size=11, bold=True, color=ACCENT)
    yy = y + Pt(32)
    for bullet in bullets:
        txt(s, x+Pt(18), yy, qw-Pt(36), Pt(14), "•  " + bullet,
            size=10, color=GRAY)
        yy += Pt(16)


# ══════════════════════════════════════════════════════════════════
# SLIDE 7 — ECONOMIA (tabela)
# ══════════════════════════════════════════════════════════════════
s = blank(); set_bg(s)
accent_bar(s, left=MARGIN, top=2200000, width=731520, height=50800)
badge(s, MARGIN, 548640, "ECONOMIA", width=1500000)
txt(s, MARGIN, 1097280, 10058400, 1000000,
    "Na prática, quanto isso pode\neconomizar para a NeuralMind?",
    size=32, bold=True, color=WHITE)

table_data = [
    ["Provedor",                  "$/GPU/hr",  "BERT-Large\n(~24h 8xGPU)", "LLM 7B\nCont. Pre-train", "LLM 13B\nCont. Pre-train"],
    ["AWS (H100 on-demand)",      "$3.93",     "$754",                      "$21,600",                  "$43,200"],
    ["Azure (H100 on-demand)",    "$12.29",    "$2,360",                    "$67,600",                  "$135,200"],
    ["GCP (H100 on-demand)",      "$3.00",     "$576",                      "$16,500",                  "$33,000"],
    ["AWS (Spot instances)",      "$2.50",     "$480",                      "$13,750",                  "$27,500"],
    ["Elysium (projeção beta)",   "$0.80-1.20","$154-230",                  "$4,400-6,600",             "$8,800-13,200"],
]

rows_n = len(table_data); cols_n = len(table_data[0])
tbl_shape = s.shapes.add_table(rows_n, cols_n, MARGIN, 2500000, 10200000, 2200000)
tbl = tbl_shape.table

for ri, row_data in enumerate(table_data):
    for ci, cell_text in enumerate(row_data):
        cell = tbl.cell(ri, ci)
        cell.text = ""
        p = cell.text_frame.paragraphs[0]
        p.text = cell_text
        p.font.name = FONT
        p.font.size = Pt(10)
        if ri == 0:
            p.font.bold = True; p.font.color.rgb = ACCENT; p.font.size = Pt(9)
            cell.fill.solid(); cell.fill.fore_color.rgb = CARD_BG
        elif ri == rows_n - 1:
            p.font.bold = True; p.font.color.rgb = ACCENT
            cell.fill.solid(); cell.fill.fore_color.rgb = ELYSIUM_DARK
        else:
            p.font.color.rgb = GRAY
            cell.fill.solid(); cell.fill.fore_color.rgb = BG

card(s, MARGIN, 5000000, 10200000, 600000, bg_color=ELYSIUM_DARK, border_color=ACCENT)
txt(s, MARGIN+Pt(20), 5000000+Pt(8), Pt(80), Pt(36), "70-80%",
    size=28, bold=True, color=ACCENT)
txt(s, MARGIN+Pt(110), 5000000+Pt(10), 7000000, Pt(20),
    "de redução estimada vs provedores tradicionais",
    size=14, bold=True, color=WHITE)
txt(s, MARGIN+Pt(110), 5000000+Pt(30), 7000000, Pt(16),
    "Sem taxas surpresa de transferência, armazenamento ou rede. Valores validados durante o piloto.",
    size=10, color=GRAY)


# ══════════════════════════════════════════════════════════════════
# SLIDE 8 — CASES NEURALMIND
# ══════════════════════════════════════════════════════════════════
s = blank(); set_bg(s)
accent_bar(s, left=MARGIN, top=2100000, width=731520, height=50800)
badge(s, MARGIN, 548640, "NA PRÁTICA", width=1500000)
txt(s, MARGIN, 1097280, 10058400, 900000,
    "O que a NeuralMind poderia fazer\ncom a Elysium hoje.",
    size=32, bold=True, color=WHITE)

cases = [
    ("01", "Próxima geração\ndo BERTimbau",
     "Treinar a nova versão gastando uma\nfração do cloud.\n\nBERT-Large: ~$150 vs $754 (AWS)\nBERT-XL: ~$800 vs $4,000 (AWS)\n\nLoRA fine-tuning nativo. 4-bit quant.\nEconomia estimada: ~80%"),
    ("02", "LLM em Português\npara domínio específico",
     "Adaptar LLaMA ou Mistral para PT\njurídico, médico ou regulatório.\n\n7B params: ~$5K vs $22K (AWS)\n13B params: ~$10K vs $44K (AWS)\n\nContinued pre-training ou full FT.\nEconomia estimada: ~75%"),
    ("03", "Alinhamento com\nDPO / RLHF",
     "Refinar modelos para responder\nmelhor usando feedback humano.\n\nDPO 7B: ~$200 vs $800 (AWS)\nPPO + reward model: ~$500 vs $2K\n\nDPO, PPO, ORPO e KTO suportados.\nEconomia estimada: ~75%"),
]

cw = 3200000; cgap = 280000; x = MARGIN; cy = 2400000
for num, title, desc in cases:
    card(s, x, cy, cw, 3400000)
    txt(s, x+Pt(12), cy+Pt(10), Pt(30), Pt(26), num,
        size=20, bold=True, color=ACCENT)
    txt(s, x+Pt(12), cy+Pt(38), cw-Pt(24), Pt(40), title,
        size=13, bold=True, color=WHITE)
    txt(s, x+Pt(12), cy+Pt(76), cw-Pt(24), Pt(180), desc,
        size=10, color=GRAY)
    x += cw + cgap


# ══════════════════════════════════════════════════════════════════
# SLIDE 9 — A GRANDE PERGUNTA
# ══════════════════════════════════════════════════════════════════
s = blank(); set_bg(s)
accent_bar(s, left=MARGIN, top=2100000, width=731520, height=50800)
badge(s, MARGIN, 548640, "CONFIANÇA", width=1500000)
txt(s, MARGIN, 1097280, 10058400, 900000,
    "\"Se são GPUs de terceiros, como\ngaranto que meus dados não vazam?\"",
    size=32, bold=True, color=WHITE)

answers = [
    ("Nenhuma GPU vê o dataset completo",
     "O dataset é dividido em fragmentos criptografados antes de sair do seu ambiente. Cada GPU recebe apenas um pedaço — como uma peça de quebra-cabeça sem a imagem da caixa."),
    ("O que trafega são gradientes, não dados",
     "As GPUs nunca enviam seus dados de volta. Enviam apenas gradientes — números que indicam como ajustar os pesos. É matematicamente impossível reconstruir os dados originais a partir deles."),
    ("Tudo criptografado com chaves rotativas",
     "ChaCha20 ou AES-256-GCM (auto-detectado por hardware) com ratcheting keys — chave nova a cada step do treinamento. Mesmo interceptando o tráfego, só encontra dados ilegíveis."),
    ("Máquinas maliciosas são neutralizadas",
     "Cada gradiente é verificado estatisticamente. Se uma GPU enviar dados corrompidos (distância > 2σ da mediana), o sistema descarta. Byzantine Fault Tolerance real, não teórica."),
]

aw = 4900000; ah = 1050000; agap = 200000; ay = 2400000
for idx, (title, desc) in enumerate(answers):
    col = idx % 2; row = idx // 2
    x = MARGIN + col * (aw + agap)
    y = ay + row * (ah + agap)
    card(s, x, y, aw, ah)
    txt(s, x+Pt(12), y+Pt(8), aw-Pt(24), Pt(16), title,
        size=12, bold=True, color=WHITE)
    txt(s, x+Pt(12), y+Pt(28), aw-Pt(24), Pt(60), desc,
        size=10, color=GRAY)

# Visibility matrix
ym = 5100000
txt(s, MARGIN, ym, 10058400, Pt(18), "Quem vê o quê:", size=12, bold=True, color=WHITE)
matrix = [
    ("NeuralMind",       "Tudo: envia job, monitora métricas, recebe modelo treinado.", WHITE),
    ("Servidor Elysium", "Orquestra tarefas, mas só vê metadados — nunca o conteúdo dos dados ou modelo.", GRAY),
    ("Cada GPU worker",  "Recebe fragmento criptografado, processa, devolve gradientes. Nunca vê o dataset completo.", GRAY),
    ("Atacante externo", "Tráfego criptografado e ilegível. Sem chaves, sem acesso. Forward secrecy em cada step.", DIM),
]
ym += Pt(22)
for label, desc, color in matrix:
    txt(s, MARGIN+Pt(6), ym, Pt(100), Pt(14), label,
        size=10, bold=True, color=ACCENT)
    txt(s, MARGIN+Pt(110), ym, 8000000, Pt(14), desc,
        size=10, color=color)
    ym += Pt(16)


# ══════════════════════════════════════════════════════════════════
# SLIDE 10 — INTEGRAÇÃO / SDK
# ══════════════════════════════════════════════════════════════════
s = blank(); set_bg(s)
accent_bar(s, left=MARGIN, top=2100000, width=731520, height=50800)
badge(s, MARGIN, 548640, "INTEGRAÇÃO", width=1600000)
txt(s, MARGIN, 1097280, 10058400, 900000,
    "Começar é simples: poucas linhas\nde Python. Sem complicação.",
    size=32, bold=True, color=WHITE)

code = (
    'import elysium_sdk as els\n'
    '\n'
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
    'job.stream()  # Métricas em tempo real\n'
    'job.download("./bertimbau-finetuned")'
)

card(s, MARGIN, 2400000, 5400000, 3200000, bg_color=RGBColor(0x0B, 0x0E, 0x13))
box = s.shapes.add_textbox(MARGIN+Pt(15), 2400000+Pt(15), 5400000-Pt(30), 3200000-Pt(30))
box.text_frame.word_wrap = True
p = box.text_frame.paragraphs[0]
p.text = code
p.font.size = Pt(10)
p.font.name = "Consolas"
p.font.color.rgb = GRAY

features = [
    ("SDK Python completo",        "Configure, submeta e monitore com\npoucos comandos. Exceptions tipadas:\nAuthError, InsufficientCredits, etc."),
    ("Qualquer modelo HuggingFace","BERTimbau, LLaMA, Mistral, Gemma,\nQwen, Phi, Whisper, ViT, LLaVA.\nLoRA, QLoRA (4-bit), full FT."),
    ("Dashboard em tempo real",    "React+TypeScript. Loss, throughput,\nuso de GPU, custo acumulado.\n47 métricas Prometheus expostas."),
    ("API REST + CLI",             "167 endpoints documentados.\nels train llm --model bert-large\n--dataset data.jsonl --lora-rank 16"),
]
fx = MARGIN + 5700000; fy = 2400000
for title, desc in features:
    txt(s, fx, fy, 4000000, Pt(16), title, size=12, bold=True, color=WHITE)
    txt(s, fx, fy+Pt(18), 4000000, Pt(46), desc, size=10, color=GRAY)
    fy += Pt(70)


# ══════════════════════════════════════════════════════════════════
# SLIDE 11 — STATUS: PRONTO vs ROADMAP
# ══════════════════════════════════════════════════════════════════
s = blank(); set_bg(s)
accent_bar(s, left=MARGIN, top=2200000, width=731520, height=50800)
badge(s, MARGIN, 548640, "STATUS", width=1200000)
txt(s, MARGIN, 1097280, 10058400, 1000000,
    "Isso não é um pitch de ideia.\nÉ uma plataforma que já roda.",
    size=32, bold=True, color=WHITE)

col_w = 4900000; col_gap = 260000; y0 = 2500000; ch = 3600000

# PRONTO
card(s, MARGIN, y0, col_w, ch, border_color=ACCENT)
txt(s, MARGIN+Pt(12), y0+Pt(10), col_w-Pt(24), Pt(20), "PRONTO HOJE",
    size=13, bold=True, color=ACCENT)

ready = [
    "Master completo (Flask, 11K LOC, 167 endpoints)",
    "Worker agent com GPU monitoring e task execution",
    "Training: LLM, Vision, Audio, RLHF (DPO/PPO/ORPO/KTO)",
    "Crypto V3: Ed25519, ChaCha20/AES-256, ratcheting keys",
    "mTLS CA: certificados, challenge-response, fingerprint",
    "Byzantine Tolerance: mediana ponderada, outlier rejection",
    "Billing real: Stripe + Polygon USDT, planos, créditos",
    "Dashboard React+TypeScript com métricas Prometheus",
    "SDK Python + CLI + API REST documentada",
    "WAL (Write-Ahead Log) com fsync para durabilidade",
    "Gradient compression: Top-K + error feedback (10-50x)",
    "Testes E2E: upload > job > tasks > checkpoint > download",
]

yy = y0 + Pt(34)
for item in ready:
    txt(s, MARGIN+Pt(16), yy, col_w-Pt(32), Pt(14), "✓  " + item,
        size=9, color=WHITE)
    yy += Pt(17)

# ROADMAP
x1 = MARGIN + col_w + col_gap
card(s, x1, y0, col_w, ch, border_color=AMBER)
txt(s, x1+Pt(12), y0+Pt(10), col_w-Pt(24), Pt(20), "ROADMAP Q1-Q2 2026",
    size=13, bold=True, color=AMBER)

roadmap = [
    "Ativar Raft Consensus (3+ masters, já implementado)",
    "WebSockets/SSE para dashboard (substituir polling 3s)",
    "Refatorar monolito master em microserviços",
    "Indexes de DB em produção (worker_id, created_at)",
    "Enforce mTLS em todos os endpoints de worker",
    "Rate limiting real (já tem infra, falta enforcement)",
    "Pipeline engine para workflows multi-step (DAG)",
    "Hyperparameter tuning automático (Optuna/Ray)",
    "A/B testing de modelos em produção",
    "Autoscaler baseado em demanda",
    "Multi-cloud: deploy de workers em AWS/GCP/Azure",
    "Inference API com rate limiting por plano",
]

yy = y0 + Pt(34)
for item in roadmap:
    txt(s, x1+Pt(16), yy, col_w-Pt(32), Pt(14), "→  " + item,
        size=9, color=GRAY)
    yy += Pt(17)


# ══════════════════════════════════════════════════════════════════
# SLIDE 12 — PROPOSTA
# ══════════════════════════════════════════════════════════════════
s = blank(); set_bg(s)
accent_bar(s, left=MARGIN, top=2100000, width=731520, height=50800)
badge(s, MARGIN, 548640, "PROPOSTA", width=1400000)
txt(s, MARGIN, 1097280, 10058400, 900000,
    "Como podemos começar juntos?",
    size=32, bold=True, color=WHITE)

proposals = [
    ("01", "Piloto gratuito, sem risco",
     "Colocamos a Elysium à disposição para vocês\nrodarem um treinamento real — BERTimbau,\nfine-tuning jurídico, o que fizer sentido.\nSem custo. Sem compromisso."),
    ("02", "Comparamos lado a lado",
     "Rodamos o mesmo job na AWS e na Elysium.\nEntregamos relatório com custo, tempo,\nqualidade e métricas de segurança.\nVocês decidem com dados na mão."),
    ("03", "Se fizer sentido, crescemos juntos",
     "Se os resultados forem bons, evoluímos para\num plano com SLA, GPUs dedicadas e\nintegração direta no pipeline de vocês.\nPartnership de longo prazo."),
]

pw = 3200000; pgap = 280000; x = MARGIN; py_top = 2400000
for num, title, desc in proposals:
    card(s, x, py_top, pw, 2400000)
    txt(s, x+Pt(12), py_top+Pt(12), Pt(30), Pt(28), num,
        size=22, bold=True, color=ACCENT)
    txt(s, x+Pt(12), py_top+Pt(44), pw-Pt(24), Pt(30), title,
        size=15, bold=True, color=WHITE)
    txt(s, x+Pt(12), py_top+Pt(76), pw-Pt(24), Pt(120), desc,
        size=11, color=GRAY)
    x += pw + pgap

txt(s, MARGIN, 5400000, 10058400, 400000,
    "Virgílio Filho  |  virgiliolrf2@gmail.com  |  +55 27 99795-0352  |  Elysium Corporation",
    size=12, bold=True, color=WHITE)


# ══════════════════════════════════════════════════════════════════
# SLIDE 13 — OBRIGADO
# ══════════════════════════════════════════════════════════════════
s = blank(); set_bg(s)
accent_bar(s)
txt(s, 0, 2400000, SLIDE_W, 800000, "Obrigado",
    size=48, bold=True, color=WHITE, align=PP_ALIGN.CENTER)
accent_bar(s, left=SLIDE_W//2 - 457200, top=3400000, width=914400, height=38100)
txt(s, 0, 3700000, SLIDE_W, 400000, "Elysium Corporation",
    size=16, bold=True, color=WHITE, align=PP_ALIGN.CENTER)
txt(s, 0, 4100000, SLIDE_W, 300000, "Virgílio Filho  |  Fundador",
    size=13, color=GRAY, align=PP_ALIGN.CENTER)
txt(s, 0, 4400000, SLIDE_W, 300000,
    "virgiliolrf2@gmail.com  |  +55 27 99795-0352",
    size=12, color=GRAY, align=PP_ALIGN.CENTER)
txt(s, 0, 4700000, SLIDE_W, 300000,
    "Escola Americana de Vitória (ES)  |  Brasil",
    size=11, color=DIM, align=PP_ALIGN.CENTER)
accent_bar(s, top=SLIDE_H - 50800)


# ── SAVE ──────────────────────────────────────────────────────────
output = "Elysium_NeuralMind_Proposta_v3.pptx"
prs.save(output)
print(f"OK: {output} ({len(prs.slides)} slides)")
