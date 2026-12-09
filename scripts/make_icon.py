"""
Render the launcher icon from the seahorse: the seahorse in the installer banner's ice-blue to teal gradient on a
dark rounded tile, as icon.png (256 px) and icon.ico (16 to 256 px) in the package's assets/images.

    python scripts/make_icon.py
"""

from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

DIR_IMAGES = Path(__file__).resolve().parents[1] / "src/imgui_lab4_interface/assets/images"
SIZE = 1024
SIZE_PNG = 256
SIZES_ICO = [16, 24, 32, 48, 64, 128, 256]
RADIUS_TILE = 0.22
HEIGHT_SEAHORSE = 0.80
# the installer banner's gradient (pml_envs scripts/banner.py)
RGB_SEAHORSE_TOP = np.array([214, 232, 255])
RGB_SEAHORSE_BOTTOM = np.array([64, 156, 196])
RGB_TILE_TOP = np.array([22, 44, 66])
RGB_TILE_BOTTOM = np.array([8, 18, 30])


def gradient(rgb_top: np.ndarray, rgb_bottom: np.ndarray, height: int, width: int) -> np.ndarray:
    """A top-to-bottom gradient. Shape (height, width, 3), uint8."""
    weight = np.linspace(0.0, 1.0, height)[:, None, None]
    rows = rgb_top * (1.0 - weight) + rgb_bottom * weight  ## (height, 1, 3)
    return np.broadcast_to(rows, (height, width, 3)).astype(np.uint8)


def render_icon(filepath_seahorse: Path, size: int) -> Image.Image:
    """The seahorse's alpha filled with its gradient, centred on the tile. RGBA, size by size."""
    mask_tile = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask_tile).rounded_rectangle((0, 0, size - 1, size - 1), radius=RADIUS_TILE * size, fill=255)
    icon = Image.fromarray(gradient(RGB_TILE_TOP, RGB_TILE_BOTTOM, size, size)).convert("RGBA")
    icon.putalpha(mask_tile)

    alpha = Image.open(filepath_seahorse).convert("RGBA").getchannel("A")
    alpha = alpha.crop(alpha.getbbox())
    height = round(HEIGHT_SEAHORSE * size)
    width = round(alpha.width * height / alpha.height)
    alpha = alpha.resize((width, height), Image.LANCZOS)
    seahorse = Image.fromarray(gradient(RGB_SEAHORSE_TOP, RGB_SEAHORSE_BOTTOM, height, width)).convert("RGBA")
    seahorse.putalpha(alpha)
    icon.alpha_composite(seahorse, ((size - width) // 2, (size - height) // 2))
    return icon


def main() -> None:
    icon = render_icon(DIR_IMAGES / "pml_seahorse.png", SIZE)
    icon.resize((SIZE_PNG, SIZE_PNG), Image.LANCZOS).save(DIR_IMAGES / "icon.png")
    icon.save(DIR_IMAGES / "icon.ico", sizes=[(s, s) for s in SIZES_ICO])


if __name__ == "__main__":
    main()
