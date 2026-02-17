from __future__ import annotations

import qrcode
from PIL import Image, ImageTk

from activator.constants import QR_SIZE


def build_qr_photo(qr_data: str, *, size: int = QR_SIZE) -> ImageTk.PhotoImage:
    data = str(qr_data or "").strip()
    if not data:
        raise ValueError("QR data vacia.")

    qr = qrcode.QRCode(
        error_correction=qrcode.constants.ERROR_CORRECT_Q,
        border=4,
    )
    qr.add_data(data)
    qr.make(fit=True)

    total_modules = qr.modules_count + (qr.border * 2)
    box_size = max(1, size // total_modules)
    qr.box_size = box_size

    img = qr.make_image(fill_color="black", back_color="white").convert("RGB")
    if img.size[0] < size:
        canvas = Image.new("RGB", (size, size), "white")
        offset = ((size - img.size[0]) // 2, (size - img.size[1]) // 2)
        canvas.paste(img, offset)
        img = canvas
    elif img.size[0] > size:
        img = img.resize((size, size), Image.NEAREST)
    return ImageTk.PhotoImage(img)
