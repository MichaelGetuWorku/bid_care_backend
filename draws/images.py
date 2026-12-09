"""Photo clean-up for uploads. No Django imports."""
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageOps

MAX_SIDE = 1280  # Telegram shows photos small; this keeps files light and well under its size limit


def optimize_image(file) -> tuple[bytes, str]:
    """Return (jpeg_bytes, new_filename): auto-rotated, resized to <=1280px, flattened to RGB."""
    if hasattr(file, "seek"):
        file.seek(0)
    img = ImageOps.exif_transpose(Image.open(file))
    if img.mode in ("RGBA", "LA", "P"):
        rgba = img.convert("RGBA")
        flat = Image.new("RGB", rgba.size, (255, 255, 255))
        flat.paste(rgba, mask=rgba.split()[-1])
        img = flat
    else:
        img = img.convert("RGB")
    img.thumbnail((MAX_SIDE, MAX_SIDE), Image.LANCZOS)
    buf = BytesIO()
    img.save(buf, "JPEG", quality=85, optimize=True)
    return buf.getvalue(), Path(getattr(file, "name", "") or "photo").stem + ".jpg"
