#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Generate final slide 14 with REAL React dashboard screenshots.
Shows: dashboard overview + job detail with GPUs & cost tracking.
"""
import sys, io
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

from PIL import Image, ImageDraw, ImageFont
from pptx import Presentation
from pptx.util import Inches, Pt, Emu
from pptx.dml.color import RGBColor
import os

PPTX_IN = 'Elysium_NeuralMind_Proposta_v7.pptx'
PPTX_OUT = 'Elysium_NeuralMind_Proposta_v10.pptx'
SLIDE_INDEX = 13  # Slide 14

# Screenshots to compose
DASHBOARD = 'react_dashboard.png'
JOB_DETAIL = 'react_job_bottom.png'


def create_composite(dash_path, detail_path, out_path, target_w=3840, target_h=1800):
    """Side-by-side: dashboard (left) + job detail (right)."""
    dash = Image.open(dash_path)
    detail = Image.open(detail_path)

    bg = Image.new('RGB', (target_w, target_h), color=(15, 23, 42))
    draw = ImageDraw.Draw(bg)

    gap = 30
    usable_w = target_w - gap * 3
    left_w = int(usable_w * 0.47)
    right_w = int(usable_w * 0.50)

    # Resize dashboard
    d_ratio = dash.height / dash.width
    d_w = left_w
    d_h = int(d_w * d_ratio)
    if d_h > target_h - gap * 2 - 40:
        d_h = target_h - gap * 2 - 40
        d_w = int(d_h / d_ratio)
    dash_r = dash.resize((d_w, d_h), Image.LANCZOS)

    # Resize job detail
    j_ratio = detail.height / detail.width
    j_w = right_w
    j_h = int(j_w * j_ratio)
    if j_h > target_h - gap * 2 - 40:
        j_h = target_h - gap * 2 - 40
        j_w = int(j_h / j_ratio)
    detail_r = detail.resize((j_w, j_h), Image.LANCZOS)

    # Add subtle rounded border effect
    label_y = gap
    img_y = gap + 35

    # Place images
    d_x = gap
    bg.paste(dash_r, (d_x, img_y))

    j_x = target_w - gap - j_w
    bg.paste(detail_r, (j_x, img_y))

    # Labels above
    try:
        label_font = ImageFont.truetype('C:/Windows/Fonts/segoeui.ttf', 24)
    except:
        label_font = ImageFont.load_default()

    draw.text((d_x + 8, label_y), 'Dashboard — Jobs Ativos', fill=(148, 163, 184), font=label_font)
    draw.text((j_x + 8, label_y), 'Job Detail — Custo & GPUs', fill=(148, 163, 184), font=label_font)

    bg.save(out_path, quality=95)
    print(f'  Composite: {out_path} ({target_w}x{target_h})')


def update_slide(pptx_in, pptx_out, slide_idx, image_path):
    """Replace slide 14 content."""
    prs = Presentation(pptx_in)
    slide = prs.slides[slide_idx]

    # Remove all shapes
    sp_tree = slide.shapes._spTree
    to_remove = [sp for sp in sp_tree if sp.tag.endswith('}sp') or sp.tag.endswith('}pic') or sp.tag.endswith('}graphicFrame')]
    for sp in to_remove:
        sp_tree.remove(sp)
    print(f'  Removed {len(to_remove)} shapes from slide {slide_idx + 1}')

    sw = prs.slide_width
    sh = prs.slide_height

    # Title
    title_box = slide.shapes.add_textbox(Inches(0.5), Inches(0.15), Inches(9), Inches(0.7))
    tf = title_box.text_frame
    tf.word_wrap = True
    p = tf.paragraphs[0]
    p.text = "STATUS: Plataforma Funcional"
    p.font.size = Pt(28)
    p.font.bold = True
    p.font.color.rgb = RGBColor(255, 255, 255)

    p2 = tf.add_paragraph()
    p2.text = "Fine-tuning real do BERTimbau-large — dashboard React + 4 GPUs treinando"
    p2.font.size = Pt(13)
    p2.font.color.rgb = RGBColor(148, 163, 184)

    # Image
    img_top = Inches(0.85)
    img_left = Inches(0.15)
    img_width = sw - Inches(0.3)
    img_height = sh - Inches(1.0)
    slide.shapes.add_picture(image_path, img_left, img_top, img_width, img_height)
    print(f'  Added composite image')

    prs.save(pptx_out)
    print(f'  Saved {pptx_out}')


if __name__ == '__main__':
    print('=== Creating composite ===')
    create_composite(DASHBOARD, JOB_DETAIL, 'slide14_final.png')

    print()
    print('=== Updating PPTX ===')
    update_slide(PPTX_IN, PPTX_OUT, SLIDE_INDEX, 'slide14_final.png')

    print()
    print('Done!')
