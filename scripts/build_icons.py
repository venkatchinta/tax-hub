#!/usr/bin/env python3
"""Generate Tax Document Hub desktop app icons at build time.

Icons are generated into build/icons/ (gitignored) so zero binary image assets
need to be committed to the repository.
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUT_DIR = REPO_ROOT / "build" / "icons"

INK = "#0F1B24"
PAPER = "#FAF8F4"
LEDGER = "#1E6B7B"
VERIFIED = "#2E7D5B"
RULE = "#D6D1C7"

ICO_SIZES = [(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
ICONSET_SIZES = [
    ("icon_16x16.png", 16),
    ("icon_16x16@2x.png", 32),
    ("icon_32x32.png", 32),
    ("icon_32x32@2x.png", 64),
    ("icon_128x128.png", 128),
    ("icon_128x128@2x.png", 256),
    ("icon_256x256.png", 256),
    ("icon_256x256@2x.png", 512),
    ("icon_512x512.png", 512),
    ("icon_512x512@2x.png", 1024),
]


def render_base_icon(size: int = 1024) -> Image.Image:
    """Render a crisp geometric Tax Document Hub ledger icon."""
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Rounded dark-ink background
    pad = int(size * 0.06)
    bg_radius = int(size * 0.20)
    draw.rounded_rectangle(
        [pad, pad, size - pad, size - pad],
        radius=bg_radius,
        fill=INK,
    )

    # Inner warm paper document sheet
    doc_l = int(size * 0.22)
    doc_t = int(size * 0.16)
    doc_r = int(size * 0.78)
    doc_b = int(size * 0.84)
    doc_radius = int(size * 0.04)
    draw.rounded_rectangle(
        [doc_l, doc_t, doc_r, doc_b],
        radius=doc_radius,
        fill=PAPER,
    )

    # Ledger teal header band inside document
    hdr_b = int(size * 0.30)
    draw.rounded_rectangle(
        [doc_l, doc_t, doc_r, hdr_b],
        radius=doc_radius,
        fill=LEDGER,
    )
    draw.rectangle([doc_l, hdr_b - doc_radius, doc_r, hdr_b], fill=LEDGER)

    # Stylized horizontal form lines
    line_l = int(size * 0.29)
    line_r = int(size * 0.71)
    line_h = max(4, int(size * 0.024))
    for frac, width_frac in ((0.40, 0.75), (0.50, 1.0), (0.60, 0.85), (0.70, 0.55)):
        y = int(size * frac)
        x2 = int(line_l + (line_r - line_l) * width_frac)
        draw.rounded_rectangle([line_l, y, x2, y + line_h], radius=line_h // 2, fill=RULE)

    # Verified badge circle with checkmark at bottom-right of document
    cx = int(size * 0.72)
    cy = int(size * 0.73)
    r = int(size * 0.125)
    draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=VERIFIED, outline=INK, width=max(2, int(size * 0.018)))

    ck_w = max(4, int(size * 0.032))
    draw.line(
        [
            (cx - int(r * 0.42), cy + int(r * 0.02)),
            (cx - int(r * 0.10), cy + int(r * 0.34)),
            (cx + int(r * 0.46), cy - int(r * 0.28)),
        ],
        fill=PAPER,
        width=ck_w,
        joint="curve",
    )

    return img


def generate_icons(out_dir: Path) -> dict[str, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    base = render_base_icon(1024)

    png_path = out_dir / "icon.png"
    base.save(png_path, format="PNG")

    ico_path = out_dir / "icon.ico"
    base.save(ico_path, format="ICO", sizes=ICO_SIZES)

    outputs: dict[str, Path] = {"png": png_path, "ico": ico_path}

    if sys.platform == "darwin" and shutil.which("iconutil"):
        iconset_dir = out_dir / "icon.iconset"
        if iconset_dir.exists():
            shutil.rmtree(iconset_dir)
        iconset_dir.mkdir(parents=True)
        for filename, px in ICONSET_SIZES:
            resized = base.resize((px, px), Image.Resampling.LANCZOS)
            resized.save(iconset_dir / filename, format="PNG")
        icns_path = out_dir / "icon.icns"
        subprocess.run(
            ["iconutil", "-c", "icns", str(iconset_dir), "-o", str(icns_path)],
            check=True,
        )
        shutil.rmtree(iconset_dir, ignore_errors=True)
        outputs["icns"] = icns_path

    return outputs


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate desktop app icons for Tax Document Hub.")
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    args = parser.parse_args()

    outputs = generate_icons(args.out_dir)
    for kind, path in outputs.items():
        print(f"Generated {kind}: {path}")


if __name__ == "__main__":
    main()
