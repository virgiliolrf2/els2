#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Generate slide 14 with REAL screenshots from the platform.
Left: Terminal with SDK output
Right: Job detail page from dashboard
"""
import sys, io
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

from PIL import Image, ImageDraw, ImageFont
from pptx import Presentation
from pptx.util import Inches, Pt, Emu
from pptx.dml.color import RGBColor
from lxml import etree
import os

# ── Configuration ──
PPTX_IN = 'Elysium_NeuralMind_Proposta_v7.pptx'
PPTX_OUT = 'Elysium_NeuralMind_Proposta_v9.pptx'
SLIDE_INDEX = 13  # Slide 14 (0-indexed)
COMPOSITE_PATH = 'slide14_composite.png'

# ── 1. Create terminal image from SDK output ──
def render_terminal(output_file, out_path, width=960, padding=30):
    """Render SDK terminal output as a dark terminal window image."""
    with open(output_file, 'r', encoding='utf-8') as f:
        lines = f.read().strip().split('\n')

    # Try to find a good monospace font
    font_paths = [
        'C:/Windows/Fonts/consola.ttf',   # Consolas
        'C:/Windows/Fonts/cour.ttf',       # Courier New
        'C:/Windows/Fonts/lucon.ttf',      # Lucida Console
    ]
    font = None
    font_size = 16
    for fp in font_paths:
        if os.path.exists(fp):
            font = ImageFont.truetype(fp, font_size)
            break
    if font is None:
        font = ImageFont.load_default()

    # Calculate dimensions
    line_height = font_size + 6
    title_bar_h = 36
    content_h = len(lines) * line_height + padding * 2
    total_h = title_bar_h + content_h

    img = Image.new('RGB', (width, total_h), color=(30, 30, 30))
    draw = ImageDraw.Draw(img)

    # Title bar
    draw.rectangle([0, 0, width, title_bar_h], fill=(50, 50, 50))
    # Window buttons (red, yellow, green circles)
    for i, color in enumerate([(255, 95, 86), (255, 189, 46), (39, 201, 63)]):
        cx = 20 + i * 24
        cy = title_bar_h // 2
        draw.ellipse([cx-7, cy-7, cx+7, cy+7], fill=color)
    # Title text
    title_font = font
    draw.text((width // 2 - 80, 8), 'elysium-sdk  —  python3', fill=(180, 180, 180), font=title_font)

    # Terminal content
    y = title_bar_h + padding
    for line in lines:
        # Color code: >>> lines in green, values in cyan, headers in white bold
        if line.startswith('>>>'):
            color = (80, 250, 123)   # Green for commands
        elif line.startswith('  ') and ':' in line and not line.strip().startswith('['):
            # Key: value lines — key in cyan, value in white
            parts = line.split(':', 1)
            draw.text((padding, y), parts[0] + ':', fill=(139, 233, 253), font=font)
            if len(parts) > 1:
                key_w = draw.textlength(parts[0] + ':', font=font)
                draw.text((padding + key_w, y), parts[1], fill=(248, 248, 242), font=font)
            y += line_height
            continue
        elif line.startswith('='):
            color = (98, 114, 164)   # Dim for separators
        elif line.startswith('  Found') or line.startswith('  Connected'):
            color = (255, 184, 108)  # Orange for status
        elif line.strip().startswith('['):
            color = (189, 147, 249)  # Purple for logs
        elif line.strip().startswith('API_'):
            color = (241, 250, 140)  # Yellow for job listings
        else:
            color = (248, 248, 242)  # Default white

        draw.text((padding, y), line, fill=color, font=font)
        y += line_height

    img.save(out_path, quality=95)
    print(f'  Terminal image saved: {out_path} ({width}x{total_h})')
    return img


def create_composite(terminal_path, dashboard_path, out_path, target_w=3200, target_h=1500):
    """Combine terminal + dashboard screenshot side by side."""
    terminal = Image.open(terminal_path)
    dashboard = Image.open(dashboard_path)

    # Background
    bg = Image.new('RGB', (target_w, target_h), color=(15, 23, 42))
    draw = ImageDraw.Draw(bg)

    # Layout: terminal on left (~45%), dashboard on right (~50%), gap in middle
    gap = 40
    left_w = int((target_w - gap * 3) * 0.42)
    right_w = int((target_w - gap * 3) * 0.55)

    # Resize terminal to fit left area
    t_ratio = terminal.height / terminal.width
    t_new_w = left_w
    t_new_h = int(t_new_w * t_ratio)
    if t_new_h > target_h - gap * 2:
        t_new_h = target_h - gap * 2
        t_new_w = int(t_new_h / t_ratio)
    terminal_resized = terminal.resize((t_new_w, t_new_h), Image.LANCZOS)

    # Resize dashboard to fit right area
    d_ratio = dashboard.height / dashboard.width
    d_new_w = right_w
    d_new_h = int(d_new_w * d_ratio)
    if d_new_h > target_h - gap * 2:
        d_new_h = target_h - gap * 2
        d_new_w = int(d_new_h / d_ratio)
    dashboard_resized = dashboard.resize((d_new_w, d_new_h), Image.LANCZOS)

    # Add rounded rectangle border effect for dashboard
    # Place terminal on left, vertically centered
    t_x = gap
    t_y = (target_h - t_new_h) // 2
    bg.paste(terminal_resized, (t_x, t_y))

    # Place dashboard on right, vertically centered
    d_x = target_w - gap - d_new_w
    d_y = (target_h - d_new_h) // 2
    bg.paste(dashboard_resized, (d_x, d_y))

    # Add subtle labels
    try:
        label_font = ImageFont.truetype('C:/Windows/Fonts/segoeui.ttf', 22)
    except:
        label_font = ImageFont.load_default()

    draw.text((t_x + t_new_w // 2 - 60, t_y - 30), 'SDK Terminal', fill=(148, 163, 184), font=label_font)
    draw.text((d_x + d_new_w // 2 - 100, d_y - 30), 'Dashboard — Job Detail', fill=(148, 163, 184), font=label_font)

    bg.save(out_path, quality=95)
    print(f'  Composite saved: {out_path} ({target_w}x{target_h})')
    return bg


def update_slide(pptx_in, pptx_out, slide_idx, image_path):
    """Replace slide 14 content with title + composite image."""
    prs = Presentation(pptx_in)
    slide = prs.slides[slide_idx]

    # Remove all shapes except background
    sp_tree = slide.shapes._spTree
    shapes_to_remove = []
    for sp in sp_tree:
        if sp.tag.endswith('}sp') or sp.tag.endswith('}pic') or sp.tag.endswith('}graphicFrame'):
            shapes_to_remove.append(sp)

    for sp in shapes_to_remove:
        sp_tree.remove(sp)
    print(f'  Removed {len(shapes_to_remove)} shapes from slide {slide_idx + 1}')

    # Slide dimensions
    sw = prs.slide_width   # EMU
    sh = prs.slide_height  # EMU

    # Add title
    from pptx.util import Inches, Pt, Emu
    from pptx.dml.color import RGBColor

    title_box = slide.shapes.add_textbox(Inches(0.5), Inches(0.2), Inches(9), Inches(0.7))
    tf = title_box.text_frame
    tf.word_wrap = True
    p = tf.paragraphs[0]
    p.text = "STATUS: Plataforma Funcional"
    p.font.size = Pt(28)
    p.font.bold = True
    p.font.color.rgb = RGBColor(255, 255, 255)

    # Subtitle
    from pptx.oxml.ns import qn
    p2 = tf.add_paragraph()
    p2.text = "Fine-tuning real do BERTimbau-large na Elysium"
    p2.font.size = Pt(14)
    p2.font.color.rgb = RGBColor(148, 163, 184)

    # Add composite image — fill remaining space
    img_top = Inches(1.0)
    img_left = Inches(0.3)
    img_width = sw - Inches(0.6)
    img_height = sh - Inches(1.3)

    slide.shapes.add_picture(image_path, img_left, img_top, img_width, img_height)
    print(f'  Added composite image to slide {slide_idx + 1}')

    prs.save(pptx_out)
    print(f'  Saved {pptx_out}')


if __name__ == '__main__':
    print('=== Step 1: Render terminal image ===')
    terminal_img = render_terminal('sdk_output_real.txt', 'terminal_render.png', width=1200)

    print()
    print('=== Step 2: Create composite ===')
    create_composite(
        'terminal_render.png',
        'screenshot_job_detail_real.png',
        COMPOSITE_PATH,
        target_w=3200,
        target_h=1500
    )

    print()
    print('=== Step 3: Update PPTX ===')
    update_slide(PPTX_IN, PPTX_OUT, SLIDE_INDEX, COMPOSITE_PATH)

    print()
    print('Done!')
