from __future__ import annotations

import logging
import sys
import tkinter as tk
from collections.abc import Callable

from PIL import Image, ImageDraw

logger = logging.getLogger(__name__)

pystray = None
if sys.platform == "win32":
    try:
        import pystray
    except Exception:
        logger.warning("No se pudo importar pystray; la bandeja no estará disponible.", exc_info=True)
        pystray = None


class SystemTray:
    def __init__(
        self,
        root: tk.Tk,
        *,
        on_open: Callable[[], None],
        on_refresh: Callable[[], None],
        on_connection_status: Callable[[], None],
        on_exit: Callable[[], None],
    ) -> None:
        self.root = root
        self._icon: pystray.Icon | None = None
        self._ready = False
        if sys.platform != "win32" or pystray is None:
            logger.info("La bandeja está habilitada solo en Windows 10/11.")
            return
        menu = pystray.Menu(
            pystray.MenuItem("🎛️ Abrir Programa Activador", self._dispatch(on_open), default=True),
            pystray.MenuItem("👥 Actualizar Padrón de Usuarios", self._dispatch(on_refresh)),
            pystray.MenuItem("🌐 Verificar Conexión con Servidor", self._dispatch(on_connection_status)),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("🚪 Salir del Activador", self._dispatch(on_exit)),
        )
        try:
            self._icon = pystray.Icon(
                "angel_guardian_activator",
                self._create_image(),
                "Ángel Guardián · Activador",
                menu,
            )
            self._icon.run_detached(setup=self._mark_ready)
        except Exception:
            logger.warning(
                "No se pudo iniciar el icono de bandeja; la ventana seguirá disponible.",
                exc_info=True,
            )
            self._icon = None

    @property
    def available(self) -> bool:
        return self._icon is not None and self._ready

    def stop(self) -> None:
        icon, self._icon = self._icon, None
        self._ready = False
        if icon is not None:
            try:
                icon.stop()
            except Exception:
                logger.warning("No se pudo detener correctamente el icono de bandeja.", exc_info=True)

    def _mark_ready(self, icon: pystray.Icon) -> None:
        try:
            icon.visible = True
        except Exception:
            logger.warning("No se pudo hacer visible el icono de bandeja.", exc_info=True)
            return
        self._ready = True

    def _dispatch(self, callback: Callable[[], None]) -> Callable[..., None]:
        def dispatch(_icon: object, _item: object) -> None:
            try:
                self.root.after(0, callback)
            except (tk.TclError, RuntimeError):
                logger.debug("Se ignoró una acción de bandeja durante el cierre.")

        return dispatch

    @staticmethod
    def _create_image() -> Image.Image:
        image = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        draw = ImageDraw.Draw(image)
        draw.rounded_rectangle((4, 4, 60, 60), radius=14, fill="#14532D")
        draw.ellipse((17, 15, 47, 45), outline="#F0FDF4", width=4)
        draw.line((24, 31, 29, 36, 41, 23), fill="#F0FDF4", width=4)
        draw.ellipse((27, 45, 37, 55), fill="#86EFAC")
        return image
