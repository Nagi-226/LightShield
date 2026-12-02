"""从定稿 SVG 生成 LightShield 多尺寸图标。"""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

import cairosvg
from PIL import Image

SIZES = (16, 24, 32, 48, 64, 128, 256)
ROOT = Path(__file__).resolve().parent
ICONS = ROOT / "icons"


def main() -> None:
    """渲染七档 PNG，并生成 app.ico 与 app-256.png。"""
    source = ICONS / "app.svg"
    build_root = ROOT / "build"
    build_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="icons-", dir=build_root) as temp_dir:
        temp = Path(temp_dir)
        rendered: dict[int, Path] = {}
        for size in SIZES:
            output = temp / f"app-{size}.png"
            cairosvg.svg2png(
                url=str(source),
                write_to=str(output),
                output_width=size,
                output_height=size,
            )
            rendered[size] = output

        shutil.copyfile(rendered[256], ICONS / "app-256.png")
        with Image.open(rendered[256]) as image:
            image.save(ICONS / "app.ico", format="ICO", sizes=[(size, size) for size in SIZES])

    with Image.open(ICONS / "app.ico") as icon:
        actual_sizes = sorted({width for width, _height in icon.ico.sizes()})
    if actual_sizes != list(SIZES):
        raise RuntimeError(f"unexpected ICO sizes: {actual_sizes}")
    print(f"Generated {ICONS / 'app.ico'} with sizes: {actual_sizes}")


if __name__ == "__main__":
    main()
