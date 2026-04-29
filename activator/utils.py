"""
Utilidades para el Activador de Angel Guardian.
"""
from __future__ import annotations

import ipaddress
import logging
import socket
from typing import Optional

logger = logging.getLogger(__name__)


def _is_usable_ipv4(ip: str | None) -> bool:
    """Verifica si una IP es un dirección IPv4 v\u00e1lida y \u00fatil."""
    if not ip:
        return False
    try:
        parsed = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return (
        parsed.version == 4
        and not parsed.is_loopback
        and not parsed.is_link_local
        and not parsed.is_multicast
        and not parsed.is_unspecified
    )


def _is_virtual_interface(iface_name: str) -> bool:
    """
    Detecta si una interfaz de red es virtual (VMware, VirtualBox, Docker, VPN, etc.)
    
    Args:
        iface_name: Nombre de la interfaz de red
        
    Returns:
        True si es virtual, False si es f\u00edsica
    """
    virtual_patterns = {
        'vmware', 'virtualbox', 'vbox', 'docker', 'br-', 'veth',
        'tap', 'tun', 'vlan', 'vpn', 'tappan', 'wg', 'utun',
        'lo', 'localhost', 'virt', 'hyperv'
    }
    iface_lower = iface_name.lower()
    return any(pattern in iface_lower for pattern in virtual_patterns)


def get_local_ip() -> Optional[str]:
    """
    Obtiene la direcci\u00f3n IP local del activador de forma robusta y multiplataforma.
    \u00d3ptimo para descubrir la IP de la interfaz con salida a internet.
    
    M\u00e9todo: Consulta al stack de red del SO (Linux/Windows) qu\u00e9 IP usar\u00eda para 
    conectarse a internet, evitando interfaces virtuales.
    
    Returns:
        IP local v\u00e1lida (ej: \"10.0.20.232\") o None si no se encuentra
    \"\"\"\n    # M\u00e9todo: Socket UDP (ROBUSTO - Funciona igual en Linux/Windows)\n    # Consulta la tabla de ruteo del SO sin enviar datos reales\n    try:\n        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)\n        try:\n            # Conecta a una IP externa para forzar al OS a elegir la interfaz\n            # con salida a internet. No env\u00eda datos reales.\n            sock.connect((\"8.8.8.8\", 80))\n            ip = sock.getsockname()[0]\n            if _is_usable_ipv4(ip):\n                logger.debug(\"Local IP detected via UDP socket method: %s\", ip)\n                return ip\n        finally:\n            sock.close()\n    except Exception as e:\n        logger.debug(\"UDP socket method failed: %s\", e)\n    \n    logger.warning(\"Could not determine local IP address\")\n    return None


def detect_server_ip_from_qr_or_url(url: str) -> Optional[str]:\n    \"\"\"\n    Extrae la IP o hostname del servidor desde una URL.\n    \n    Args:\n        url: URL del servidor (ej: \"http://10.0.20.232:8000\")\n        \n    Returns:\n        La IP o hostname del servidor (ej: \"10.0.20.232\") o None si no se puede extraer\n    \"\"\"\n    if not url:\n        return None\n    \n    try:\n        # Remover protocolo\n        if \"://\" in url:\n            url = url.split(\"://\", 1)[1]\n        \n        # Remover puerto y path\n        url = url.split(\"/\")[0]\n        url = url.split(\":\")[0]\n        \n        # Validar que sea una IP o hostname v\u00e1lido\n        if url and url != \"localhost\":\n            return url\n    except Exception as e:\n        logger.debug(\"Failed to extract server IP from URL: %s\", e)\n    \n    return None
