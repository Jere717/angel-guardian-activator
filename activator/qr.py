from __future__ import annotations

import qrcode
from PIL import Image, ImageTk

from activator.constants import QR_SIZE


def build_qr_photo(qr_data: str) -> ImageTk.PhotoImage:
    qr = qrcode.QRCode(box_size=6, border=2)
    qr.add_data(qr_data)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white").convert("RGB")
    img = img.resize((QR_SIZE, QR_SIZE), Image.LANCZOS)
    return ImageTk.PhotoImage(img)
