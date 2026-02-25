"""
ELYSIUM PITCH DECK GENERATOR
Inspired by Airbnb, Uber, Stripe billion-dollar pitch decks.
Dark theme, minimal text, big numbers, clean visual hierarchy.
"""

from pptx import Presentation
from pptx.util import Inches, Pt, Emu
from pptx.dml.color import RGBColor
from pptx.enum.text import PP_ALIGN, MSO_ANCHOR
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_AUTO_SIZE
import os

# ============================================================
# DESIGN SYSTEM
# ============================================================
# Colors
BG_DARK       = RGBColor(0x14, 0x14, 0x1C)  # #14141c
BG_DARKER     = RGBColor(0x0D, 0x0D, 0x14)  # #0d0d14
BG_CARD       = RGBColor(0x1C, 0x1C, 0x28)  # #1c1c28
GREEN         = RGBColor(0x10, 0xB9, 0x81)  # #10B981
GREEN_LIGHT   = RGBColor(0x34, 0xD3, 0x99)  # #34D399
GREEN_DARK    = RGBColor(0x05, 0x96, 0x69)  # #059669
WHITE         = RGBColor(0xFF, 0xFF, 0xFF)
GRAY_LIGHT    = RGBColor(0x9C, 0xA3, 0xAF)  # #9CA3AF
GRAY_MED      = RGBColor(0x6B, 0x72, 0x80)  # #6B7280
RED_ACCENT    = RGBColor(0xEF, 0x44, 0x44)  # for problem slides
ORANGE_ACCENT = RGBColor(0xF5, 0x9E, 0x0B)  # for warning/urgency

# Dimensions (16:9)
SLIDE_W = Inches(13.333)
SLIDE_H = Inches(7.5)

OUT_DIR = os.path.dirname(os.path.abspath(__file__))
LOGO_PATH = os.path.join(OUT_DIR, "logo-icon-512px.png")

prs = Presentation()
prs.slide_width = SLIDE_W
prs.slide_height = SLIDE_H

# Use blank layout
blank_layout = prs.slide_layouts[6]


# ============================================================
# HELPER FUNCTIONS
# ============================================================
def add_bg(slide, color=BG_DARK):
    """Fill slide background with solid color"""
    bg = slide.background
    fill = bg.fill
    fill.solid()
    fill.fore_color.rgb = color


def add_shape(slide, left, top, width, height, fill_color=None, border_color=None, border_width=Pt(0), shape_type=MSO_SHAPE.RECTANGLE, corner_radius=None):
    """Add a shape to the slide"""
    shape = slide.shapes.add_shape(shape_type, left, top, width, height)
    shape.line.fill.background()
    if fill_color:
        shape.fill.solid()
        shape.fill.fore_color.rgb = fill_color
    else:
        shape.fill.background()
    if border_color:
        shape.line.color.rgb = border_color
        shape.line.width = border_width
        shape.line.fill.solid()
    # Round corners if rectangle
    if corner_radius and shape_type == MSO_SHAPE.ROUNDED_RECTANGLE:
        pass  # python-pptx handles this via the shape type
    return shape


def add_text(slide, left, top, width, height, text, font_size=18, color=WHITE, bold=False, alignment=PP_ALIGN.LEFT, font_name="Segoe UI", line_spacing=1.15, anchor=MSO_ANCHOR.TOP):
    """Add a text box"""
    txBox = slide.shapes.add_textbox(left, top, width, height)
    txBox.text_frame.word_wrap = True
    txBox.text_frame.auto_size = MSO_AUTO_SIZE.NONE

    # Set vertical alignment
    try:
        txBox.text_frame.paragraphs[0].alignment = alignment
    except:
        pass

    p = txBox.text_frame.paragraphs[0]
    p.text = text
    p.font.size = Pt(font_size)
    p.font.color.rgb = color
    p.font.bold = bold
    p.font.name = font_name
    p.alignment = alignment
    p.space_after = Pt(0)
    p.space_before = Pt(0)

    # Line spacing
    if line_spacing != 1.0:
        p.line_spacing = Pt(font_size * line_spacing)

    return txBox


def add_multiline_text(slide, left, top, width, height, lines, default_size=18, default_color=WHITE, alignment=PP_ALIGN.LEFT, font_name="Segoe UI"):
    """Add text with multiple styled paragraphs.
    lines = [(text, font_size, color, bold, line_spacing), ...]
    """
    txBox = slide.shapes.add_textbox(left, top, width, height)
    txBox.text_frame.word_wrap = True
    txBox.text_frame.auto_size = MSO_AUTO_SIZE.NONE

    for i, line_data in enumerate(lines):
        text = line_data[0]
        size = line_data[1] if len(line_data) > 1 else default_size
        color = line_data[2] if len(line_data) > 2 else default_color
        bold = line_data[3] if len(line_data) > 3 else False
        spacing = line_data[4] if len(line_data) > 4 else 1.15

        if i == 0:
            p = txBox.text_frame.paragraphs[0]
        else:
            p = txBox.text_frame.add_paragraph()

        p.text = text
        p.font.size = Pt(size)
        p.font.color.rgb = color
        p.font.bold = bold
        p.font.name = font_name
        p.alignment = alignment
        p.space_after = Pt(4)
        p.line_spacing = Pt(size * spacing)

    return txBox


def add_green_accent_line(slide, left, top, width=Inches(0.8)):
    """Add a small green accent line"""
    shape = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, left, top, width, Pt(4))
    shape.fill.solid()
    shape.fill.fore_color.rgb = GREEN
    shape.line.fill.background()
    return shape


def add_badge(slide, left, top, text, bg_color=GREEN, text_color=BG_DARK):
    """Add a pill badge"""
    w = Inches(len(text) * 0.12 + 0.4)
    h = Inches(0.35)
    shape = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, left, top, w, h)
    shape.fill.solid()
    shape.fill.fore_color.rgb = bg_color
    shape.line.fill.background()

    tf = shape.text_frame
    tf.word_wrap = False
    p = tf.paragraphs[0]
    p.text = text
    p.font.size = Pt(10)
    p.font.color.rgb = text_color
    p.font.bold = True
    p.font.name = "Segoe UI"
    p.alignment = PP_ALIGN.CENTER

    return shape


def add_card(slide, left, top, width, height, title, body, icon_text=None, title_color=GREEN):
    """Add a card with optional icon, title, and body"""
    # Card background
    card = add_shape(slide, left, top, width, height, fill_color=BG_CARD)

    y_offset = top + Inches(0.3)
    x_offset = left + Inches(0.35)
    inner_w = width - Inches(0.7)

    # Icon/number
    if icon_text:
        add_text(slide, x_offset, y_offset, inner_w, Inches(0.5), icon_text,
                font_size=28, color=GREEN, bold=True)
        y_offset += Inches(0.45)

    # Title
    add_text(slide, x_offset, y_offset, inner_w, Inches(0.4), title,
            font_size=16, color=title_color, bold=True)
    y_offset += Inches(0.4)

    # Body
    add_text(slide, x_offset, y_offset, inner_w, height - (y_offset - top) - Inches(0.2), body,
            font_size=12, color=GRAY_LIGHT, bold=False, line_spacing=1.3)

    return card


def add_stat_block(slide, left, top, number, label, number_color=GREEN):
    """Add a big number + label stat"""
    add_text(slide, left, top, Inches(3), Inches(0.8), number,
            font_size=48, color=number_color, bold=True, font_name="Segoe UI")
    add_text(slide, left, top + Inches(0.7), Inches(3), Inches(0.4), label,
            font_size=14, color=GRAY_LIGHT, bold=False)


def add_logo(slide, left, top, size=Inches(0.6)):
    """Add the Elysium logo"""
    if os.path.exists(LOGO_PATH):
        slide.shapes.add_picture(LOGO_PATH, left, top, size, size)


# ============================================================
# SLIDE 1: COVER
# ============================================================
def slide_cover():
    slide = prs.slides.add_slide(blank_layout)
    add_bg(slide, BG_DARKER)

    # Subtle green gradient bar at top
    add_shape(slide, Inches(0), Inches(0), SLIDE_W, Pt(4), fill_color=GREEN)

    # Logo centered
    logo_size = Inches(1.8)
    if os.path.exists(LOGO_PATH):
        slide.shapes.add_picture(LOGO_PATH,
            (SLIDE_W - logo_size) // 2, Inches(1.5), logo_size, logo_size)

    # Company name
    add_text(slide, Inches(0), Inches(3.5), SLIDE_W, Inches(1), "Elysium",
            font_size=64, color=WHITE, bold=True, alignment=PP_ALIGN.CENTER,
            font_name="Segoe UI")

    # Tagline
    add_text(slide, Inches(0), Inches(4.5), SLIDE_W, Inches(0.6),
            "The Decentralized Supercomputer for AI Training",
            font_size=22, color=GRAY_LIGHT, bold=False, alignment=PP_ALIGN.CENTER)

    # Green accent line
    line_w = Inches(1)
    add_shape(slide, (SLIDE_W - line_w) // 2, Inches(5.3), line_w, Pt(3), fill_color=GREEN)

    # Bottom info
    add_text(slide, Inches(0), Inches(6.2), SLIDE_W, Inches(0.4),
            "Pre-Seed  |  2025  |  Confidential",
            font_size=12, color=GRAY_MED, bold=False, alignment=PP_ALIGN.CENTER)


# ============================================================
# SLIDE 2: THE PROBLEM
# ============================================================
def slide_problem():
    slide = prs.slides.add_slide(blank_layout)
    add_bg(slide)

    add_badge(slide, Inches(0.8), Inches(0.6), "THE PROBLEM", bg_color=RGBColor(0x7F, 0x1D, 0x1D), text_color=RGBColor(0xFE, 0xCA, 0xCA))

    add_text(slide, Inches(0.8), Inches(1.2), Inches(11), Inches(1.2),
            "AI is eating the world.\nBut only 5 companies can afford to train it.",
            font_size=42, color=WHITE, bold=True, line_spacing=1.2)

    add_green_accent_line(slide, Inches(0.8), Inches(2.8))

    # Problem cards
    card_w = Inches(3.6)
    card_h = Inches(3)
    gap = Inches(0.4)
    start_x = Inches(0.8)
    cards_y = Inches(3.4)

    problems = [
        ("$400M+", "Cost to Train GPT-4",
         "Training frontier AI models requires massive GPU clusters that cost hundreds of millions. Only Big Tech can play."),
        ("6-12 months", "GPU Waitlists",
         "Companies wait months to access NVIDIA H100 clusters. The chip shortage and geopolitical tensions make it worse."),
        ("90%+ idle", "Consumer GPUs Worldwide",
         "Millions of powerful RTX 3090/4090 GPUs sit idle while the world desperately needs compute for AI.")
    ]

    for i, (num, title, body) in enumerate(problems):
        x = start_x + i * (card_w + gap)
        card = add_shape(slide, x, cards_y, card_w, card_h, fill_color=BG_CARD)

        add_text(slide, x + Inches(0.35), cards_y + Inches(0.3), card_w - Inches(0.7), Inches(0.6),
                num, font_size=32, color=RED_ACCENT if i < 2 else ORANGE_ACCENT, bold=True)
        add_text(slide, x + Inches(0.35), cards_y + Inches(0.9), card_w - Inches(0.7), Inches(0.35),
                title, font_size=16, color=WHITE, bold=True)
        add_text(slide, x + Inches(0.35), cards_y + Inches(1.4), card_w - Inches(0.7), Inches(1.4),
                body, font_size=13, color=GRAY_LIGHT, line_spacing=1.35)


# ============================================================
# SLIDE 3: THE SOLUTION
# ============================================================
def slide_solution():
    slide = prs.slides.add_slide(blank_layout)
    add_bg(slide)

    add_badge(slide, Inches(0.8), Inches(0.6), "THE SOLUTION")

    add_text(slide, Inches(0.8), Inches(1.2), Inches(11), Inches(1.2),
            "We turn the world's idle GPUs\ninto the largest AI supercomputer.",
            font_size=42, color=WHITE, bold=True, line_spacing=1.2)

    add_green_accent_line(slide, Inches(0.8), Inches(2.8))

    # Key points
    points_y = Inches(3.4)
    points = [
        ("Swarm Intelligence", "Thousands of consumer GPUs (RTX 3090/4090) work together as one unified supercomputer through hierarchical gradient aggregation."),
        ("70% Cheaper", "Train AI models at a fraction of the cost of AWS/Azure/GCP. No waitlists. No vendor lock-in. Instant access to distributed compute."),
        ("Zero Configuration", "Any GPU owner installs our node software and starts earning in seconds. We auto-provision CUDA, PyTorch, and all dependencies."),
        ("Enterprise Security", "mTLS authentication, Byzantine fault tolerance, secure memory — military-grade protection for your models and data.")
    ]

    for i, (title, body) in enumerate(points):
        y = points_y + i * Inches(0.95)

        # Green dot
        add_shape(slide, Inches(0.8), y + Inches(0.08), Inches(0.12), Inches(0.12),
                 fill_color=GREEN, shape_type=MSO_SHAPE.OVAL)

        # Title + body on same line area
        add_text(slide, Inches(1.15), y, Inches(2.5), Inches(0.35), title,
                font_size=16, color=GREEN, bold=True)
        add_text(slide, Inches(3.8), y, Inches(8.5), Inches(0.7), body,
                font_size=14, color=GRAY_LIGHT, line_spacing=1.3)


# ============================================================
# SLIDE 4: HOW IT WORKS
# ============================================================
def slide_how_it_works():
    slide = prs.slides.add_slide(blank_layout)
    add_bg(slide)

    add_badge(slide, Inches(0.8), Inches(0.6), "HOW IT WORKS")

    add_text(slide, Inches(0.8), Inches(1.2), Inches(11), Inches(0.7),
            "From idle GPU to trained AI model in 3 steps",
            font_size=36, color=WHITE, bold=True)

    add_green_accent_line(slide, Inches(0.8), Inches(2.1))

    # 3 step cards
    card_w = Inches(3.6)
    card_h = Inches(4)
    gap = Inches(0.4)
    start_x = Inches(0.8)
    cards_y = Inches(2.7)

    steps = [
        ("01", "SUBMIT", "Client sends training job",
         "Developers submit AI training jobs via our SDK, Dashboard, or API. Choose your model, dataset, and training configuration. Pay per compute — 70% less than cloud."),
        ("02", "ORCHESTRATE", "Swarm assembles & trains",
         "Our Master Server selects optimal GPU nodes, distributes workloads, and coordinates gradient aggregation. Byzantine fault tolerance ensures training integrity."),
        ("03", "DELIVER", "Trained model returned",
         "Hierarchical aggregation merges results from thousands of nodes. Checkpointing ensures zero data loss. You receive your fine-tuned model, ready to deploy.")
    ]

    for i, (num, title, subtitle, body) in enumerate(steps):
        x = start_x + i * (card_w + gap)

        # Card
        add_shape(slide, x, cards_y, card_w, card_h, fill_color=BG_CARD)

        # Step number (large)
        add_text(slide, x + Inches(0.35), cards_y + Inches(0.25), Inches(1), Inches(0.6),
                num, font_size=48, color=GREEN, bold=True, font_name="Segoe UI")

        # Title
        add_text(slide, x + Inches(0.35), cards_y + Inches(1.0), card_w - Inches(0.7), Inches(0.35),
                title, font_size=18, color=WHITE, bold=True, font_name="Segoe UI")

        # Subtitle
        add_text(slide, x + Inches(0.35), cards_y + Inches(1.4), card_w - Inches(0.7), Inches(0.3),
                subtitle, font_size=12, color=GREEN_LIGHT, bold=False)

        # Body
        add_text(slide, x + Inches(0.35), cards_y + Inches(1.9), card_w - Inches(0.7), Inches(1.8),
                body, font_size=12, color=GRAY_LIGHT, line_spacing=1.4)

        # Arrow between cards
        if i < 2:
            arrow_x = x + card_w + Inches(0.05)
            add_text(slide, arrow_x, cards_y + Inches(1.5), Inches(0.3), Inches(0.4),
                    "→", font_size=28, color=GREEN, bold=True, alignment=PP_ALIGN.CENTER)


# ============================================================
# SLIDE 5: MARKET SIZE (TAM/SAM/SOM)
# ============================================================
def slide_market():
    slide = prs.slides.add_slide(blank_layout)
    add_bg(slide)

    add_badge(slide, Inches(0.8), Inches(0.6), "MARKET OPPORTUNITY")

    add_text(slide, Inches(0.8), Inches(1.2), Inches(11), Inches(0.7),
            "A $2.48 trillion wave is building",
            font_size=36, color=WHITE, bold=True)

    add_text(slide, Inches(0.8), Inches(1.9), Inches(8), Inches(0.5),
            "The AI infrastructure market is the fastest-growing sector in technology history.",
            font_size=15, color=GRAY_LIGHT)

    add_green_accent_line(slide, Inches(0.8), Inches(2.6))

    # TAM/SAM/SOM - concentric visualization via cards
    # Big number blocks
    blocks_y = Inches(3.2)

    # TAM
    add_shape(slide, Inches(0.8), blocks_y, Inches(3.5), Inches(3.5), fill_color=BG_CARD)
    add_text(slide, Inches(1.1), blocks_y + Inches(0.3), Inches(3), Inches(0.8),
            "$2.48T", font_size=44, color=GREEN, bold=True)
    add_text(slide, Inches(1.1), blocks_y + Inches(1.0), Inches(3), Inches(0.35),
            "TAM", font_size=14, color=WHITE, bold=True)
    add_text(slide, Inches(1.1), blocks_y + Inches(1.3), Inches(3), Inches(0.3),
            "Total Addressable Market", font_size=11, color=GRAY_MED)
    add_text(slide, Inches(1.1), blocks_y + Inches(1.8), Inches(2.8), Inches(1.2),
            "Global AI market by 2034. Cloud computing + data center infrastructure spending exceeds $6T annually. 26.6% CAGR.",
            font_size=12, color=GRAY_LIGHT, line_spacing=1.4)

    # SAM
    add_shape(slide, Inches(4.7), blocks_y, Inches(3.5), Inches(3.5), fill_color=BG_CARD)
    add_text(slide, Inches(5.0), blocks_y + Inches(0.3), Inches(3), Inches(0.8),
            "$376B", font_size=44, color=GREEN_LIGHT, bold=True)
    add_text(slide, Inches(5.0), blocks_y + Inches(1.0), Inches(3), Inches(0.35),
            "SAM", font_size=14, color=WHITE, bold=True)
    add_text(slide, Inches(5.0), blocks_y + Inches(1.3), Inches(3), Inches(0.3),
            "Serviceable Addressable Market", font_size=11, color=GRAY_MED)
    add_text(slide, Inches(5.0), blocks_y + Inches(1.8), Inches(2.8), Inches(1.2),
            "DePIN for AI: startups, researchers, and developers priced out of AWS/Azure. HPC training infrastructure growing at 40%+ CAGR.",
            font_size=12, color=GRAY_LIGHT, line_spacing=1.4)

    # SOM
    add_shape(slide, Inches(8.6), blocks_y, Inches(3.5), Inches(3.5), fill_color=BG_CARD)
    add_text(slide, Inches(8.9), blocks_y + Inches(0.3), Inches(3), Inches(0.8),
            "$2-5B", font_size=44, color=GREEN_DARK, bold=True)
    add_text(slide, Inches(8.9), blocks_y + Inches(1.0), Inches(3), Inches(0.35),
            "SOM", font_size=14, color=WHITE, bold=True)
    add_text(slide, Inches(8.9), blocks_y + Inches(1.3), Inches(3), Inches(0.3),
            "Serviceable Obtainable Market", font_size=11, color=GRAY_MED)
    add_text(slide, Inches(8.9), blocks_y + Inches(1.8), Inches(2.8), Inches(1.2),
            "Decentralized AI training niche. 5-10% capture of DePIN for AI in first 36 months. Blue ocean — no dominant player yet.",
            font_size=12, color=GRAY_LIGHT, line_spacing=1.4)


# ============================================================
# SLIDE 6: BUSINESS MODEL
# ============================================================
def slide_business_model():
    slide = prs.slides.add_slide(blank_layout)
    add_bg(slide)

    add_badge(slide, Inches(0.8), Inches(0.6), "BUSINESS MODEL")

    add_text(slide, Inches(0.8), Inches(1.2), Inches(11), Inches(0.7),
            "Compute-as-a-Service with network effects",
            font_size=36, color=WHITE, bold=True)

    add_green_accent_line(slide, Inches(0.8), Inches(2.1))

    # Revenue streams
    card_w = Inches(3.6)
    card_h = Inches(2.2)
    start_x = Inches(0.8)
    cards_y = Inches(2.7)
    gap = Inches(0.4)

    streams = [
        ("Protocol Fee", "5-10%", "Commission on every training job processed through the network. Scales automatically with usage."),
        ("Enterprise Plans", "SLA-based", "Priority access, guaranteed uptime, private training environments, and dedicated support for corporations."),
        ("ELYS Credits", "Pay-per-use", "Credit system for job submission. Users buy compute credits via SDK or Dashboard.")
    ]

    for i, (title, metric, body) in enumerate(streams):
        x = start_x + i * (card_w + gap)
        add_shape(slide, x, cards_y, card_w, card_h, fill_color=BG_CARD)

        add_text(slide, x + Inches(0.35), cards_y + Inches(0.2), card_w - Inches(0.7), Inches(0.35),
                title, font_size=18, color=WHITE, bold=True)
        add_text(slide, x + Inches(0.35), cards_y + Inches(0.6), card_w - Inches(0.7), Inches(0.3),
                metric, font_size=24, color=GREEN, bold=True)
        add_text(slide, x + Inches(0.35), cards_y + Inches(1.1), card_w - Inches(0.7), Inches(0.9),
                body, font_size=12, color=GRAY_LIGHT, line_spacing=1.4)

    # Unit economics bar
    econ_y = Inches(5.3)
    add_shape(slide, Inches(0.8), econ_y, Inches(11.5), Inches(1.6), fill_color=BG_CARD)

    add_text(slide, Inches(1.2), econ_y + Inches(0.2), Inches(3), Inches(0.35),
            "UNIT ECONOMICS", font_size=12, color=GRAY_MED, bold=True, font_name="Segoe UI")

    metrics = [
        ("70%", "cheaper than\nAWS/Azure", Inches(1.2)),
        ("60-70%", "paid to GPU\nproviders", Inches(4.0)),
        ("10%", "protocol\nmargin", Inches(6.8)),
        ("18 mo", "to\nbreakeven", Inches(9.2)),
    ]

    for val, label, x in metrics:
        add_text(slide, x, econ_y + Inches(0.55), Inches(2), Inches(0.5),
                val, font_size=28, color=GREEN, bold=True)
        add_text(slide, x, econ_y + Inches(1.0), Inches(2), Inches(0.5),
                label, font_size=11, color=GRAY_LIGHT, line_spacing=1.3)


# ============================================================
# SLIDE 7: TECHNOLOGY MOAT
# ============================================================
def slide_tech():
    slide = prs.slides.add_slide(blank_layout)
    add_bg(slide)

    add_badge(slide, Inches(0.8), Inches(0.6), "TECHNOLOGY")

    add_text(slide, Inches(0.8), Inches(1.2), Inches(11), Inches(0.7),
            "Not just compute — a full training stack",
            font_size=36, color=WHITE, bold=True)

    add_text(slide, Inches(0.8), Inches(1.9), Inches(8), Inches(0.5),
            "We don't sell GPU hours. We deliver trained AI models.",
            font_size=15, color=GRAY_LIGHT)

    add_green_accent_line(slide, Inches(0.8), Inches(2.6))

    # Tech stack cards - 2x3 grid
    card_w = Inches(3.6)
    card_h = Inches(1.9)
    gap_x = Inches(0.35)
    gap_y = Inches(0.35)
    start_x = Inches(0.8)
    start_y = Inches(3.1)

    techs = [
        ("Hierarchical Aggregation", "Workers → Regional Coordinators → Master. Scales to 100K+ GPUs without bottlenecks."),
        ("Byzantine Fault Tolerance", "Weighted median aggregation prevents model poisoning. Raft consensus eliminates single points of failure."),
        ("Invisible Runtime", "Zero-config node setup. Auto-provisions CUDA, PyTorch, and dependencies. Any gamer becomes an AI miner in seconds."),
        ("RLHF / DPO / PPO", "Native support for AI alignment. Train preference models, reward functions, and policy optimization — all distributed."),
        ("Secure Memory (mTLS)", "Military-grade encryption. VirtualLock prevents memory dumping. Ed25519 certificates for every node."),
        ("WAL + Checkpointing", "Write-Ahead Logging ensures zero training progress lost. Survive node failures, network outages, power cuts.")
    ]

    for i, (title, body) in enumerate(techs):
        row = i // 3
        col = i % 3
        x = start_x + col * (card_w + gap_x)
        y = start_y + row * (card_h + gap_y)

        add_shape(slide, x, y, card_w, card_h, fill_color=BG_CARD)
        add_text(slide, x + Inches(0.3), y + Inches(0.2), card_w - Inches(0.6), Inches(0.35),
                title, font_size=14, color=GREEN, bold=True)
        add_text(slide, x + Inches(0.3), y + Inches(0.6), card_w - Inches(0.6), Inches(1.1),
                body, font_size=12, color=GRAY_LIGHT, line_spacing=1.4)


# ============================================================
# SLIDE 8: COMPETITIVE LANDSCAPE
# ============================================================
def slide_competition():
    slide = prs.slides.add_slide(blank_layout)
    add_bg(slide)

    add_badge(slide, Inches(0.8), Inches(0.6), "COMPETITION")

    add_text(slide, Inches(0.8), Inches(1.2), Inches(11), Inches(0.7),
            "The only platform built for AI training at scale",
            font_size=36, color=WHITE, bold=True)

    add_green_accent_line(slide, Inches(0.8), Inches(2.1))

    # Comparison table
    table_y = Inches(2.7)
    col_w = Inches(2.1)
    row_h = Inches(0.55)
    start_x = Inches(0.8)

    headers = ["Feature", "Elysium", "Bittensor", "Akash", "Render", "Gensyn"]
    header_colors = [GRAY_MED, GREEN, GRAY_LIGHT, GRAY_LIGHT, GRAY_LIGHT, GRAY_LIGHT]

    # Header row
    for i, (header, color) in enumerate(zip(headers, header_colors)):
        x = start_x + i * col_w
        add_shape(slide, x, table_y, col_w, row_h, fill_color=BG_CARD if i > 0 else None)
        add_text(slide, x + Inches(0.15), table_y + Inches(0.1), col_w - Inches(0.3), Inches(0.35),
                header, font_size=13, color=color, bold=True, alignment=PP_ALIGN.LEFT)

    # Elysium column highlight
    add_shape(slide, start_x + col_w, table_y, col_w, Inches(4.2),
             fill_color=None, border_color=GREEN, border_width=Pt(2))

    rows = [
        ["AI Model Training", "●", "◐", "○", "○", "◐"],
        ["RLHF / DPO Alignment", "●", "○", "○", "○", "○"],
        ["Consumer GPU Support", "●", "●", "◐", "●", "○"],
        ["Byzantine Tolerance", "●", "○", "○", "○", "●"],
        ["Zero-Config Runtime", "●", "○", "○", "○", "○"],
        ["Secure Memory/mTLS", "●", "○", "◐", "○", "○"],
    ]

    for r, row in enumerate(rows):
        y = table_y + (r + 1) * row_h
        bg = BG_CARD if r % 2 == 0 else None

        for c, cell in enumerate(row):
            x = start_x + c * col_w
            if c == 0:
                add_text(slide, x + Inches(0.15), y + Inches(0.1), col_w - Inches(0.3), Inches(0.35),
                        cell, font_size=12, color=WHITE, bold=False)
            else:
                color = GREEN if cell == "●" else (ORANGE_ACCENT if cell == "◐" else GRAY_MED)
                add_text(slide, x + Inches(0.15), y + Inches(0.05), col_w - Inches(0.3), Inches(0.4),
                        cell, font_size=18, color=color, bold=False, alignment=PP_ALIGN.CENTER)

    # Legend
    legend_y = table_y + Inches(4.4)
    add_text(slide, Inches(0.8), legend_y, Inches(8), Inches(0.3),
            "● Full support   ◐ Partial   ○ Not available",
            font_size=11, color=GRAY_MED)

    # Bottom insight
    add_shape(slide, Inches(0.8), Inches(5.8), Inches(11.5), Inches(1), fill_color=BG_CARD)
    add_text(slide, Inches(1.2), Inches(5.95), Inches(10.5), Inches(0.7),
            "Key insight: competitors sell GPU time. Elysium delivers trained models. We handle orchestration, aggregation, fault tolerance, and alignment — the hard parts that create real defensibility.",
            font_size=13, color=GRAY_LIGHT, line_spacing=1.4)


# ============================================================
# SLIDE 9: TRACTION / PRODUCT
# ============================================================
def slide_traction():
    slide = prs.slides.add_slide(blank_layout)
    add_bg(slide)

    add_badge(slide, Inches(0.8), Inches(0.6), "TRACTION")

    add_text(slide, Inches(0.8), Inches(1.2), Inches(11), Inches(0.7),
            "Built, not vaporware",
            font_size=36, color=WHITE, bold=True)

    add_text(slide, Inches(0.8), Inches(1.9), Inches(8), Inches(0.5),
            "Our full-stack platform is live in beta. Real code, real architecture, real compute.",
            font_size=15, color=GRAY_LIGHT)

    add_green_accent_line(slide, Inches(0.8), Inches(2.6))

    # What's built - stats
    stats_y = Inches(3.2)
    stat_data = [
        ("30+", "Core Modules"),
        ("Full Stack", "Master + Workers + SDK"),
        ("Live Beta", "Functional Platform"),
        ("3 Training\nModes", "LLM · Vision · Audio"),
    ]

    stat_w = Inches(2.7)
    for i, (num, label) in enumerate(stat_data):
        x = Inches(0.8) + i * (stat_w + Inches(0.2))
        add_shape(slide, x, stats_y, stat_w, Inches(1.5), fill_color=BG_CARD)
        add_text(slide, x + Inches(0.3), stats_y + Inches(0.25), stat_w - Inches(0.6), Inches(0.6),
                num, font_size=30, color=GREEN, bold=True)
        add_text(slide, x + Inches(0.3), stats_y + Inches(0.9), stat_w - Inches(0.6), Inches(0.4),
                label, font_size=12, color=GRAY_LIGHT)

    # Built components
    built_y = Inches(5.2)
    add_text(slide, Inches(0.8), built_y, Inches(5), Inches(0.35),
            "WHAT WE'VE BUILT", font_size=12, color=GRAY_MED, bold=True)

    components = [
        "Master Server with job scheduling & orchestration",
        "Distributed worker nodes with auto-runtime provisioning",
        "Hierarchical gradient aggregation with WAL durability",
        "RLHF/DPO/PPO alignment pipeline (distributed)",
        "mTLS security layer + Byzantine fault tolerance",
        "SDK, Dashboard, Prometheus metrics, billing system",
    ]

    for i, comp in enumerate(components):
        col = i // 3
        row = i % 3
        x = Inches(0.8) + col * Inches(5.8)
        y = built_y + Inches(0.4) + row * Inches(0.38)

        add_text(slide, x, y, Inches(0.2), Inches(0.3), "✓",
                font_size=13, color=GREEN, bold=True)
        add_text(slide, x + Inches(0.3), y, Inches(5), Inches(0.3), comp,
                font_size=12, color=GRAY_LIGHT)


# ============================================================
# SLIDE 10: ROADMAP
# ============================================================
def slide_roadmap():
    slide = prs.slides.add_slide(blank_layout)
    add_bg(slide)

    add_badge(slide, Inches(0.8), Inches(0.6), "ROADMAP")

    add_text(slide, Inches(0.8), Inches(1.2), Inches(11), Inches(0.7),
            "From beta to global infrastructure",
            font_size=36, color=WHITE, bold=True)

    add_green_accent_line(slide, Inches(0.8), Inches(2.1))

    # Timeline
    phases = [
        ("NOW", "Year 1", "Foundation",
         ["Public SDK + Dashboard v1", "HuggingFace integration", "First 10,000 GPUs in swarm", "Seed funding round"]),
        ("→", "Year 2", "Scale",
         ["Mainnet launch (Polygon/Solana)", "TEE for confidential data", "University & lab partnerships", "Enterprise pilot customers"]),
        ("→", "Year 3", "Dominate",
         ["20% adoption among AI startups", "Emerging markets expansion", "One-Click Mining integration", "Profitability (35% EBITDA)"]),
        ("→", "Year 4-5", "Ecosystem",
         ["1M+ active GPUs", "Agent infrastructure layer", "Surpass centralized clusters", "Global AI utility network"]),
    ]

    card_w = Inches(2.7)
    card_h = Inches(4)
    gap = Inches(0.2)
    start_x = Inches(0.8)
    cards_y = Inches(2.7)

    for i, (status, year, title, items) in enumerate(phases):
        x = start_x + i * (card_w + gap)

        # Card
        border = GREEN if i == 0 else None
        fill = BG_CARD
        add_shape(slide, x, cards_y, card_w, card_h, fill_color=fill,
                 border_color=border, border_width=Pt(2) if border else Pt(0))

        # Phase indicator
        if i == 0:
            add_badge(slide, x + Inches(0.2), cards_y + Inches(0.2), "NOW", bg_color=GREEN, text_color=BG_DARK)

        # Year
        y_start = cards_y + (Inches(0.65) if i == 0 else Inches(0.25))
        add_text(slide, x + Inches(0.25), y_start, card_w - Inches(0.5), Inches(0.35),
                year, font_size=14, color=GREEN_LIGHT, bold=True)

        # Title
        add_text(slide, x + Inches(0.25), y_start + Inches(0.35), card_w - Inches(0.5), Inches(0.35),
                title, font_size=20, color=WHITE, bold=True)

        # Items
        for j, item in enumerate(items):
            iy = y_start + Inches(0.85) + j * Inches(0.55)
            add_text(slide, x + Inches(0.25), iy, Inches(0.2), Inches(0.25),
                    "→", font_size=11, color=GREEN, bold=True)
            add_text(slide, x + Inches(0.5), iy, card_w - Inches(0.75), Inches(0.45),
                    item, font_size=11, color=GRAY_LIGHT, line_spacing=1.3)


# ============================================================
# SLIDE 11: NETWORK EFFECTS / MOAT
# ============================================================
def slide_moat():
    slide = prs.slides.add_slide(blank_layout)
    add_bg(slide)

    add_badge(slide, Inches(0.8), Inches(0.6), "THE MOAT")

    add_text(slide, Inches(0.8), Inches(1.2), Inches(11), Inches(0.7),
            "Winner-takes-most network effects",
            font_size=36, color=WHITE, bold=True)

    add_green_accent_line(slide, Inches(0.8), Inches(2.1))

    # Flywheel visual - center
    # Describe the flywheel as a cycle
    center_x = Inches(6.5)
    center_y = Inches(4.2)

    flywheel_steps = [
        ("More GPU Providers", Inches(3.5), Inches(2.7)),
        ("Lower Compute Cost", Inches(8.5), Inches(2.7)),
        ("More AI Clients", Inches(10), Inches(4.8)),
        ("Higher Revenue", Inches(6.5), Inches(6.0)),
        ("Better Incentives", Inches(1.5), Inches(4.8)),
    ]

    # Draw flywheel
    for i, (label, fx, fy) in enumerate(flywheel_steps):
        add_shape(slide, fx, fy, Inches(2.2), Inches(0.8), fill_color=BG_CARD,
                 shape_type=MSO_SHAPE.ROUNDED_RECTANGLE)
        add_text(slide, fx + Inches(0.1), fy + Inches(0.15), Inches(2), Inches(0.5),
                label, font_size=13, color=GREEN, bold=True, alignment=PP_ALIGN.CENTER)

    # Arrows between steps
    arrows_pos = [
        (Inches(5.7), Inches(2.85)),
        (Inches(10.0), Inches(3.5)),
        (Inches(9.8), Inches(5.4)),
        (Inches(4.5), Inches(6.15)),
        (Inches(2.0), Inches(3.5)),
    ]
    arrow_texts = ["→", "↘", "←", "←", "↗"]

    for (ax, ay), arrow in zip(arrows_pos, arrow_texts):
        add_text(slide, ax, ay, Inches(0.5), Inches(0.4),
                arrow, font_size=22, color=GREEN, bold=True, alignment=PP_ALIGN.CENTER)

    # Moat pillars - left side
    add_text(slide, Inches(0.8), Inches(2.7), Inches(2.5), Inches(0.3),
            "DEFENSIBILITY", font_size=11, color=GRAY_MED, bold=True)

    moats = [
        ("Network Effects", "More nodes = cheaper compute = more demand"),
        ("Proprietary IP", "Hierarchical aggregation + Byzantine tolerance"),
        ("Data Advantage", "Telemetry from millions of hardware configs"),
    ]

    # Left side labels only if space allows - skip for cleaner look


# ============================================================
# SLIDE 12: TEAM (Placeholder)
# ============================================================
def slide_team():
    slide = prs.slides.add_slide(blank_layout)
    add_bg(slide)

    add_badge(slide, Inches(0.8), Inches(0.6), "TEAM")

    add_text(slide, Inches(0.8), Inches(1.2), Inches(11), Inches(0.7),
            "The builders behind Elysium",
            font_size=36, color=WHITE, bold=True)

    add_green_accent_line(slide, Inches(0.8), Inches(2.1))

    # Team member placeholders
    card_w = Inches(3.5)
    card_h = Inches(3.5)
    gap = Inches(0.35)
    start_x = Inches(1.5)
    cards_y = Inches(2.8)

    team = [
        ("[Founder Name]", "CEO & Co-Founder", "[Background: experience in distributed systems, AI/ML, or relevant domain]"),
        ("[Co-Founder Name]", "CTO & Co-Founder", "[Background: deep expertise in GPU computing, P2P networks, or blockchain infrastructure]"),
        ("[Advisor Name]", "Technical Advisor", "[Background: notable experience in AI research, VC ecosystem, or enterprise sales]"),
    ]

    for i, (name, role, bg) in enumerate(team):
        x = start_x + i * (card_w + gap)

        add_shape(slide, x, cards_y, card_w, card_h, fill_color=BG_CARD)

        # Avatar placeholder circle
        circle_size = Inches(1.0)
        add_shape(slide, x + (card_w - circle_size) // 2, cards_y + Inches(0.35),
                 circle_size, circle_size, fill_color=RGBColor(0x26, 0x26, 0x38),
                 shape_type=MSO_SHAPE.OVAL, border_color=GREEN, border_width=Pt(2))

        # Initials in circle
        add_text(slide, x + (card_w - circle_size) // 2, cards_y + Inches(0.6),
                circle_size, Inches(0.5), "?",
                font_size=24, color=GREEN, bold=True, alignment=PP_ALIGN.CENTER)

        # Name
        add_text(slide, x + Inches(0.25), cards_y + Inches(1.5), card_w - Inches(0.5), Inches(0.35),
                name, font_size=18, color=WHITE, bold=True, alignment=PP_ALIGN.CENTER)

        # Role
        add_text(slide, x + Inches(0.25), cards_y + Inches(1.9), card_w - Inches(0.5), Inches(0.3),
                role, font_size=13, color=GREEN, bold=False, alignment=PP_ALIGN.CENTER)

        # Background
        add_text(slide, x + Inches(0.25), cards_y + Inches(2.4), card_w - Inches(0.5), Inches(0.8),
                bg, font_size=11, color=GRAY_LIGHT, alignment=PP_ALIGN.CENTER, line_spacing=1.3)


# ============================================================
# SLIDE 13: THE ASK
# ============================================================
def slide_ask():
    slide = prs.slides.add_slide(blank_layout)
    add_bg(slide, BG_DARKER)

    add_badge(slide, Inches(0.8), Inches(0.6), "THE ASK")

    add_text(slide, Inches(0.8), Inches(1.5), Inches(11), Inches(0.8),
            "Join us in democratizing AI compute",
            font_size=40, color=WHITE, bold=True)

    add_green_accent_line(slide, Inches(0.8), Inches(2.5))

    # Funding details
    add_shape(slide, Inches(0.8), Inches(3.2), Inches(5.2), Inches(3.5), fill_color=BG_CARD)

    add_text(slide, Inches(1.2), Inches(3.4), Inches(4), Inches(0.3),
            "PRE-SEED ROUND", font_size=12, color=GRAY_MED, bold=True)

    add_text(slide, Inches(1.2), Inches(3.8), Inches(4), Inches(0.7),
            "$[Amount]", font_size=48, color=GREEN, bold=True)

    add_text(slide, Inches(1.2), Inches(4.6), Inches(4), Inches(0.3),
            "[Instrument: SAFE / Equity / Convertible Note]", font_size=14, color=GRAY_LIGHT)

    # Use of funds
    add_text(slide, Inches(1.2), Inches(5.2), Inches(4), Inches(0.3),
            "USE OF FUNDS", font_size=11, color=GRAY_MED, bold=True)

    funds = [
        ("Engineering & Infrastructure", "50%"),
        ("Go-to-Market & Growth", "25%"),
        ("Operations & Legal", "15%"),
        ("Reserve", "10%"),
    ]

    for i, (item, pct) in enumerate(funds):
        y = Inches(5.5) + i * Inches(0.32)
        add_text(slide, Inches(1.2), y, Inches(3), Inches(0.3),
                item, font_size=12, color=GRAY_LIGHT)
        add_text(slide, Inches(4.2), y, Inches(1), Inches(0.3),
                pct, font_size=12, color=GREEN, bold=True, alignment=PP_ALIGN.RIGHT)

    # Milestones
    add_shape(slide, Inches(6.4), Inches(3.2), Inches(5.5), Inches(3.5), fill_color=BG_CARD)

    add_text(slide, Inches(6.8), Inches(3.4), Inches(4.5), Inches(0.3),
            "MILESTONES THIS ROUND ENABLES", font_size=12, color=GRAY_MED, bold=True)

    milestones = [
        "Launch public SDK and onboard first 1,000 GPU providers",
        "Complete HuggingFace integration for seamless model training",
        "Achieve 10,000 active GPU nodes in the swarm",
        "Sign first 3 enterprise pilot customers",
        "Prepare for Seed round with real traction metrics",
    ]

    for i, ms in enumerate(milestones):
        y = Inches(3.9) + i * Inches(0.52)
        add_text(slide, Inches(6.8), y, Inches(0.25), Inches(0.3),
                str(i + 1) + ".", font_size=13, color=GREEN, bold=True)
        add_text(slide, Inches(7.2), y, Inches(4.5), Inches(0.45),
                ms, font_size=13, color=GRAY_LIGHT, line_spacing=1.3)


# ============================================================
# SLIDE 14: CLOSING
# ============================================================
def slide_closing():
    slide = prs.slides.add_slide(blank_layout)
    add_bg(slide, BG_DARKER)

    # Top green line
    add_shape(slide, Inches(0), Inches(0), SLIDE_W, Pt(4), fill_color=GREEN)

    # Logo
    logo_size = Inches(1.4)
    if os.path.exists(LOGO_PATH):
        slide.shapes.add_picture(LOGO_PATH,
            (SLIDE_W - logo_size) // 2, Inches(1.8), logo_size, logo_size)

    # Name
    add_text(slide, Inches(0), Inches(3.4), SLIDE_W, Inches(0.8),
            "Elysium", font_size=52, color=WHITE, bold=True, alignment=PP_ALIGN.CENTER)

    # Vision statement
    add_text(slide, Inches(2), Inches(4.3), Inches(9.3), Inches(0.8),
            "\"We're not just building technology.\nWe're building the infrastructure for the age of intelligence.\"",
            font_size=20, color=GRAY_LIGHT, alignment=PP_ALIGN.CENTER, line_spacing=1.4,
            font_name="Segoe UI")

    # Green line
    line_w = Inches(1)
    add_shape(slide, (SLIDE_W - line_w) // 2, Inches(5.4), line_w, Pt(3), fill_color=GREEN)

    # Contact
    add_text(slide, Inches(0), Inches(5.8), SLIDE_W, Inches(0.4),
            "[your@email.com]  |  [website.com]  |  [linkedin/github]",
            font_size=14, color=GRAY_MED, alignment=PP_ALIGN.CENTER)

    add_text(slide, Inches(0), Inches(6.5), SLIDE_W, Inches(0.3),
            "Confidential  |  Pre-Seed 2025",
            font_size=11, color=GRAY_MED, alignment=PP_ALIGN.CENTER)


# ============================================================
# BUILD THE DECK
# ============================================================
print("Building Elysium Pitch Deck...")
print()

slide_cover()
print("  [1/13] Cover")

slide_problem()
print("  [2/13] Problem")

slide_solution()
print("  [3/13] Solution")

slide_how_it_works()
print("  [4/13] How It Works")

slide_market()
print("  [5/13] Market Size")

slide_business_model()
print("  [6/13] Business Model")

slide_tech()
print("  [7/13] Technology Moat")

slide_competition()
print("  [8/13] Competition")

slide_traction()
print("  [9/13] Traction")

slide_roadmap()
print("  [10/13] Roadmap")

slide_moat()
print("  [11/13] Network Effects / Moat")

slide_team()
print("  [12/13] Team")

slide_ask()
print("  [13/13] The Ask")

slide_closing()
print("  [14/14] Closing")

# Save
output_path = os.path.join(OUT_DIR, "Elysium_Pitch_Deck_PreSeed_2025.pptx")
prs.save(output_path)
print(f"\nDone! Pitch deck saved to: {output_path}")
print(f"   Slides: {len(prs.slides)}")
