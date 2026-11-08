from __future__ import annotations

from urllib.parse import urlencode, urlsplit

import qrcode
from PIL import Image, ImageTk

from activator.constants import BEACON_FALLBACK_IP, QR_SIZE


def build_server_qr_data(base_url: str, *, fallback_ip: str = BEACON_FALLBACK_IP, fallback_port: int = 8000) -> str:
    raw = str(base_url or "").strip()
    if raw:
        parsed = urlsplit(raw if "://" in raw else f"http://{raw}")
        host = (parsed.hostname or "").strip()
        port = parsed.port or fallback_port
        if host:
            return f"AGSERVER:{host}:{port}"
    return f"AGSERVER:{fallback_ip}:{fallback_port}"


def build_activation_qr_data(uid: str, code: str, expires_sec: int | float | None = None, auto_approve: bool = True, role: str | None = None) -> str:
    clean_uid = str(uid or "").strip()
    clean_code = str(code or "").strip()

    if not clean_uid:
        raise ValueError("UID vacio para QR de activacion.")
    if not clean_code:
        raise ValueError("Codigo vacio para QR de activacion.")

    params = [("uid", clean_uid), ("code", clean_code)]
    if role and str(role).strip():
        params.append(("role", str(role).strip()))
    if expires_sec and int(expires_sec) > 0:
        params.append(("expires", str(int(expires_sec))))

    auto_flag = "1" if auto_approve else "0"
    params.append(("auto_approve", auto_flag))
    return f"angelguardian://activate?{urlencode(params)}"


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
