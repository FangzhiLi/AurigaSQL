"""Make the desktop app's icons from the logo. Run it again only when the logo changes:

    uv run --no-project --with resvg-py --with pillow tools/desktop-icons/build_icons.py
"""

import io
import re
from pathlib import Path

import resvg_py
from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
LOGO = ROOT / "frontend/src/assets/auriga-logo.svg"
ASSETS = ROOT / "frontend/electron/assets"
SIZE = 1024


def drawing() -> tuple[str, tuple[int, int, int, int]]:
    """The logo without its off-white box, and where its ink is: the file's own margins are uneven."""
    svg = re.sub(r"<title>.*?</title>|<rect[^>]*/>", "", LOGO.read_text(encoding="utf-8"), flags=re.S)
    image = Image.open(io.BytesIO(bytes(resvg_py.svg_to_bytes(svg_string=svg))))
    return re.search(r"<svg[^>]*>(.*)</svg>", svg, re.S).group(1), image.getchannel("A").getbbox()


def icon(tile: int, radius: int) -> bytes:
    """The logo on a white rounded tile, centred on a transparent square."""
    body, (left, top, right, bottom) = drawing()
    edge = (SIZE - tile) / 2
    scale = tile * 0.76 / max(right - left, bottom - top)
    x, y = SIZE / 2 - scale * (left + right) / 2, SIZE / 2 - scale * (top + bottom) / 2
    return bytes(resvg_py.svg_to_bytes(svg_string=(
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{SIZE}" height="{SIZE}">'
        f'<rect x="{edge}" y="{edge}" width="{tile}" height="{tile}" rx="{radius}" fill="#fff"/>'
        f'<g transform="translate({x} {y}) scale({scale})">{body}</g></svg>'
    )))


tile = icon(tile=1000, radius=180)
(ASSETS / "icon.png").write_bytes(tile)
(ASSETS / "linux").mkdir(exist_ok=True)
for size in (16, 24, 32, 48, 64, 128, 256, 512):  # Linux desktops look for these and ignore a bigger one
    Image.open(io.BytesIO(tile)).resize((size, size), Image.Resampling.LANCZOS).save(ASSETS / "linux" / f"{size}x{size}.png")
(ASSETS / "icon-mac.png").write_bytes(icon(tile=824, radius=185))  # Apple's margin around the tile
