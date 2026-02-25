"""Generate high-quality PNG pitch assets for Elysium"""
from PIL import Image, ImageDraw, ImageFont
import os

OUT = os.path.dirname(os.path.abspath(__file__))
LOGO_PATH = os.path.join(OUT, "logo-icon.png")
FONT_BOLD = "C:/Windows/Fonts/segoeuib.ttf"
FONT_LIGHT = "C:/Windows/Fonts/segoeuil.ttf"
FONT_REG = "C:/Windows/Fonts/segoeui.ttf"

GREEN = (16, 185, 129)       # #10B981
GREEN_DARK = (5, 150, 105)   # #059669
WHITE = (255, 255, 255)
DARK_BG = (20, 20, 28)       # #14141c
GRAY = (156, 163, 175)       # #9CA3AF
BLACK = (17, 24, 39)         # #111827

def load_logo(size):
    logo = Image.open(LOGO_PATH).convert("RGBA")
    logo = logo.resize((size, size), Image.LANCZOS)
    return logo

# ============================================================
# 1. Logo icon only (square, transparent bg) - multiple sizes
# ============================================================
for sz in [128, 256, 512, 1024]:
    logo = load_logo(sz)
    logo.save(os.path.join(OUT, f"logo-icon-{sz}px.png"))
    print(f"  -> logo-icon-{sz}px.png")

# ============================================================
# 2. Horizontal: Logo + "Elysium" (white text, transparent bg)
# ============================================================
def make_horizontal(text_color, suffix, bg_color=None):
    logo_sz = 200
    logo = load_logo(logo_sz)
    font = ImageFont.truetype(FONT_BOLD, 120)

    # Measure text
    dummy = Image.new("RGBA", (1, 1))
    dd = ImageDraw.Draw(dummy)
    bbox = dd.textbbox((0, 0), "Elysium", font=font)
    tw = bbox[2] - bbox[0]
    th = bbox[3] - bbox[1]

    gap = 40
    pad = 40
    W = pad + logo_sz + gap + tw + pad
    H = pad + max(logo_sz, th + 20) + pad

    if bg_color:
        img = Image.new("RGBA", (W, H), bg_color + (255,))
    else:
        img = Image.new("RGBA", (W, H), (0, 0, 0, 0))

    # Paste logo
    ly = (H - logo_sz) // 2
    img.paste(logo, (pad, ly), logo)

    # Draw text
    draw = ImageDraw.Draw(img)
    ty = (H - th) // 2 - bbox[1]
    draw.text((pad + logo_sz + gap, ty), "Elysium", fill=text_color, font=font)

    img.save(os.path.join(OUT, f"elysium-horizontal-{suffix}.png"))
    print(f"  -> elysium-horizontal-{suffix}.png")

make_horizontal(WHITE, "white")           # transparent bg, white text
make_horizontal(BLACK, "dark")            # transparent bg, dark text
make_horizontal(WHITE, "on-dark", DARK_BG)  # dark bg, white text

# ============================================================
# 3. Vertical: Logo on top + "Elysium" below (for slides)
# ============================================================
def make_vertical(text_color, suffix, bg_color=None, tagline=True):
    logo_sz = 300
    logo = load_logo(logo_sz)
    font_name = ImageFont.truetype(FONT_BOLD, 100)
    font_tag = ImageFont.truetype(FONT_REG, 24)

    dummy = Image.new("RGBA", (1, 1))
    dd = ImageDraw.Draw(dummy)

    bbox_name = dd.textbbox((0, 0), "Elysium", font=font_name)
    tw_name = bbox_name[2] - bbox_name[0]
    th_name = bbox_name[3] - bbox_name[1]

    tag_text = "DISTRIBUTED COMPUTE"
    bbox_tag = dd.textbbox((0, 0), tag_text, font=font_tag)
    tw_tag = bbox_tag[2] - bbox_tag[0]
    th_tag = bbox_tag[3] - bbox_tag[1]

    pad = 60
    gap1 = 30  # between logo and name
    gap2 = 20  # between name and tagline

    total_h = logo_sz + gap1 + th_name + (gap2 + th_tag if tagline else 0)
    W = max(logo_sz, tw_name, tw_tag) + pad * 2
    H = total_h + pad * 2

    if bg_color:
        img = Image.new("RGBA", (W, H), bg_color + (255,))
    else:
        img = Image.new("RGBA", (W, H), (0, 0, 0, 0))

    # Logo centered
    lx = (W - logo_sz) // 2
    img.paste(logo, (lx, pad), logo)

    draw = ImageDraw.Draw(img)

    # Name centered
    ny = pad + logo_sz + gap1 - bbox_name[1]
    nx = (W - tw_name) // 2
    draw.text((nx, ny), "Elysium", fill=text_color, font=font_name)

    # Tagline
    if tagline:
        ty = pad + logo_sz + gap1 + th_name + gap2 - bbox_tag[1]
        tx = (W - tw_tag) // 2
        draw.text((tx, ty), tag_text, fill=GRAY, font=font_tag)

    img.save(os.path.join(OUT, f"elysium-vertical-{suffix}.png"))
    print(f"  -> elysium-vertical-{suffix}.png")

make_vertical(WHITE, "white")              # transparent bg
make_vertical(BLACK, "dark")               # transparent bg, dark text
make_vertical(WHITE, "on-dark", DARK_BG)   # dark bg

# ============================================================
# 4. Full slide cover (1920x1080) - dark bg with centered logo
# ============================================================
def make_slide_cover():
    W, H = 1920, 1080
    img = Image.new("RGBA", (W, H), DARK_BG + (255,))
    draw = ImageDraw.Draw(img)

    logo_sz = 220
    logo = load_logo(logo_sz)
    font_name = ImageFont.truetype(FONT_BOLD, 96)
    font_tag = ImageFont.truetype(FONT_REG, 22)

    dummy = Image.new("RGBA", (1, 1))
    dd = ImageDraw.Draw(dummy)

    bbox_name = dd.textbbox((0, 0), "Elysium", font=font_name)
    tw_name = bbox_name[2] - bbox_name[0]
    th_name = bbox_name[3] - bbox_name[1]

    tag_text = "DISTRIBUTED COMPUTE"
    bbox_tag = dd.textbbox((0, 0), tag_text, font=font_tag)
    tw_tag = bbox_tag[2] - bbox_tag[0]
    th_tag = bbox_tag[3] - bbox_tag[1]

    gap1 = 35
    gap2 = 20
    total_h = logo_sz + gap1 + th_name + gap2 + th_tag
    start_y = (H - total_h) // 2

    # Logo
    lx = (W - logo_sz) // 2
    img.paste(logo, (lx, start_y), logo)

    # Name
    ny = start_y + logo_sz + gap1 - bbox_name[1]
    nx = (W - tw_name) // 2
    draw.text((nx, ny), "Elysium", fill=WHITE, font=font_name)

    # Tagline
    ty = start_y + logo_sz + gap1 + th_name + gap2 - bbox_tag[1]
    tx = (W - tw_tag) // 2
    draw.text((tx, ty), tag_text, fill=GRAY, font=font_tag)

    # Subtle green line accent
    line_w = 80
    line_y = start_y + logo_sz + gap1 + th_name + gap2 + th_tag + 40
    draw.rectangle([(W//2 - line_w, line_y), (W//2 + line_w, line_y + 3)], fill=GREEN)

    img.save(os.path.join(OUT, "elysium-slide-cover-1920x1080.png"))
    print("  -> elysium-slide-cover-1920x1080.png")

make_slide_cover()

# ============================================================
# 5. Name-only text PNG (large, high quality)
# ============================================================
def make_text_only(text_color, suffix):
    font = ImageFont.truetype(FONT_BOLD, 160)
    dummy = Image.new("RGBA", (1, 1))
    dd = ImageDraw.Draw(dummy)
    bbox = dd.textbbox((0, 0), "Elysium", font=font)
    tw = bbox[2] - bbox[0]
    th = bbox[3] - bbox[1]

    pad = 30
    W = tw + pad * 2
    H = th + pad * 2

    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.text((pad - bbox[0], pad - bbox[1]), "Elysium", fill=text_color, font=font)

    img.save(os.path.join(OUT, f"elysium-name-{suffix}.png"))
    print(f"  -> elysium-name-{suffix}.png")

make_text_only(WHITE, "white")
make_text_only(BLACK, "dark")
make_text_only(GREEN, "green")

print("\nDone! All assets generated.")
