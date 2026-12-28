"""
Generate ZERX PWA icons into frontend/public/icons. Run: python3 scripts/make_icons.py
Needs Pillow. Icons are committed, so this only reruns when the design changes.
"""
from pathlib import Path
from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parents[1] / "frontend" / "public" / "icons"
TOP, BOTTOM = (0x8b, 0x6d, 0xff), (0x5a, 0x3f, 0xd6)  # accent gradient


def z_icon(size: int, glyph_scale: float, rounded: bool) -> Image.Image:
    s = size * 4  # draw large, downsample for smooth edges
    grad = Image.new("RGB", (1, 256))
    for y in range(256):
        t = y / 255
        grad.putpixel((0, y), tuple(int(a + (b - a) * t) for a, b in zip(TOP, BOTTOM)))
    img = grad.resize((s, s)).convert("RGBA")
    if rounded:
        mask = Image.new("L", (s, s), 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, s - 1, s - 1), radius=int(s * 0.22), fill=255)
        img.putalpha(mask)

    g = s * glyph_scale          # glyph box
    x0, y0 = (s - g) / 2, (s - g) / 2
    bar = g * 0.2                # stroke thickness
    d = ImageDraw.Draw(img)
    white = (255, 255, 255, 255)
    d.rectangle((x0, y0, x0 + g, y0 + bar), fill=white)                # top bar
    d.rectangle((x0, y0 + g - bar, x0 + g, y0 + g), fill=white)        # bottom bar
    d.polygon([(x0 + g - bar * 1.25, y0 + bar), (x0 + g, y0 + bar),    # diagonal
               (x0 + bar * 1.25, y0 + g - bar), (x0, y0 + g - bar)], fill=white)
    return img.resize((size, size), Image.LANCZOS)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    z_icon(192, 0.5, True).save(OUT / "icon-192.png")
    z_icon(512, 0.5, True).save(OUT / "icon-512.png")
    # Maskable: full bleed, glyph inside the 80% safe zone (Android crops to circles/squircles).
    z_icon(512, 0.4, False).save(OUT / "icon-maskable-512.png")
    # iOS rounds corners itself and shows transparency as black, so full bleed.
    z_icon(180, 0.5, False).convert("RGB").save(OUT / "apple-touch-icon.png")
    z_icon(32, 0.56, True).save(OUT / "favicon-32.png")
    print("icons written to", OUT)


if __name__ == "__main__":
    main()
