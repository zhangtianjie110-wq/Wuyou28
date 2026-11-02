"""Build the raster assets for the Wuyou28 icon system.

The supplied brand artwork is the source of truth. This tool only removes the
black matte around its rounded silhouette, resizes it, and adds small semantic
tray badges. It never redraws or replaces the central 28 artwork.
"""
from __future__ import annotations

import argparse
from collections import deque
from pathlib import Path

try:
    from PIL import Image, ImageDraw
except ImportError as exc:  # pragma: no cover - build-time dependency guard
    raise SystemExit("Pillow is required to build icon resources") from exc


ROOT = Path(__file__).resolve().parents[1]
RESOURCES = ROOT / "resources"
BRAND_DIR = RESOURCES / "icons" / "brand"
TRAY_DIR = RESOURCES / "icons" / "tray"
MASTER = BRAND_DIR / "wuyou28_master.png"
ICO_SIZES = (256, 128, 64, 48, 32, 16)


def _remove_black_matte(image: Image.Image) -> Image.Image:
    """Recover transparency only from the edge-connected black matte."""

    rgb = image.convert("RGB")
    width, height = rgb.size
    pixels = rgb.load()
    queued = bytearray(width * height)
    edge = bytearray(width * height)
    work: deque[tuple[int, int]] = deque()

    def add(x: int, y: int) -> None:
        index = y * width + x
        if queued[index]:
            return
        queued[index] = 1
        if max(pixels[x, y]) <= 200:
            work.append((x, y))

    for x in range(width):
        add(x, 0)
        add(x, height - 1)
    for y in range(height):
        add(0, y)
        add(width - 1, y)

    while work:
        x, y = work.popleft()
        index = y * width + x
        edge[index] = 1
        if x:
            add(x - 1, y)
        if x + 1 < width:
            add(x + 1, y)
        if y:
            add(x, y - 1)
        if y + 1 < height:
            add(x, y + 1)

    output = Image.new("RGBA", rgb.size)
    target = output.load()
    for y in range(height):
        for x in range(width):
            red, green, blue = pixels[x, y]
            if not edge[y * width + x]:
                target[x, y] = (red, green, blue, 255)
                continue
            maximum = max(red, green, blue)
            if maximum <= 2:
                target[x, y] = (0, 0, 0, 0)
                continue
            alpha = min(255, maximum)
            scale = 255 / alpha
            target[x, y] = (
                min(255, round(red * scale)),
                min(255, round(green * scale)),
                min(255, round(blue * scale)),
                alpha,
            )
    return output


def _contain(image: Image.Image, size: int) -> Image.Image:
    result = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    artwork = image.copy()
    artwork.thumbnail((size, size), Image.Resampling.LANCZOS)
    result.alpha_composite(artwork, ((size - artwork.width) // 2, (size - artwork.height) // 2))
    return result


def _save_ico(image: Image.Image, path: Path, sizes: tuple[int, ...] = ICO_SIZES) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    base = _contain(image, max(sizes))
    base.save(path, format="ICO", sizes=[(size, size) for size in sizes], bitmap_format="png")


def _tray_variant(master: Image.Image, state: str) -> Image.Image:
    canvas = _contain(master, 256)
    draw = ImageDraw.Draw(canvas)
    colors = {"running": "#22C55E", "pause": "#F59E0B", "error": "#EF4444"}
    draw.ellipse((157, 157, 250, 250), fill="white")
    draw.ellipse((166, 166, 241, 241), fill=colors[state])
    if state == "running":
        draw.polygon(((192, 183), (192, 224), (224, 203)), fill="white")
    elif state == "pause":
        draw.rounded_rectangle((184, 183, 198, 224), radius=5, fill="white")
        draw.rounded_rectangle((210, 183, 224, 224), radius=5, fill="white")
    else:
        draw.rounded_rectangle((198, 180, 210, 211), radius=6, fill="white")
        draw.ellipse((198, 218, 210, 230), fill="white")
    return canvas


def build(source: Path | None) -> None:
    BRAND_DIR.mkdir(parents=True, exist_ok=True)
    TRAY_DIR.mkdir(parents=True, exist_ok=True)

    if source is not None:
        master = _remove_black_matte(Image.open(source))
        master.save(MASTER, optimize=True)
    elif MASTER.is_file():
        master = Image.open(MASTER).convert("RGBA")
    else:
        raise SystemExit("Provide --source for the first build")

    _save_ico(master, RESOURCES / "wuyou28.ico")
    _save_ico(master, RESOURCES / "app_icon.ico")
    _contain(master, 512).save(RESOURCES / "startup_logo.png", optimize=True)
    _contain(master, 256).save(RESOURCES / "about_logo.png", optimize=True)

    for state in ("running", "pause", "error"):
        variant = _tray_variant(master, state)
        _save_ico(variant, TRAY_DIR / f"tray_{state}.ico")

    print(f"brand master: {MASTER}")
    print(f"ico sizes: {', '.join(str(size) for size in ICO_SIZES)}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, help="Supplied Wuyou28 master PNG")
    args = parser.parse_args()
    build(args.source)


if __name__ == "__main__":
    main()
