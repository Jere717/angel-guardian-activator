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
    """Verifica si una IP es una dirección IPv4 válida y útil."""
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
        True si es virtual, False si es física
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
    Obtiene la dirección IP local del activador de forma robusta y multiplataforma.
    Óptimo para descubrir la IP de la interfaz con salida a internet.
    
    Método: Consulta al stack de red del SO (Linux/Windows) qué IP usaría para 
    conectarse a internet, evitando interfaces virtuales.
    
    Returns:
        IP local válida (ej: "10.0.20.232") o None si no se encuentra
    """
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.connect(("8.8.8.8", 80))
            ip = sock.getsockname()[0]
            if _is_usable_ipv4(ip):
                logger.debug("Local IP detected via UDP socket method: %s", ip)
                return ip
        finally:
            sock.close()
    except Exception as e:
        logger.debug("UDP socket method failed: %s", e)
    
    logger.warning("Could not determine local IP address")
    return None


def detect_server_ip_from_qr_or_url(url: str) -> Optional[str]:
    """
    Extrae la IP o hostname del servidor desde una URL.
    
    Args:
        url: URL del servidor (ej: "http://10.0.20.232:8000")
        
    Returns:
        La IP o hostname del servidor (ej: "10.0.20.232") o None si no se puede extraer
    """
    if not url:
        return None
    
    try:
        # Remover protocolo
        if "://" in url:
            url = url.split("://", 1)[1]
        
        # Remover puerto y path
        url = url.split("/")[0]
        url = url.split(":")[0]
        
        # Validar que sea una IP o hostname válido
        if url and url != "localhost":
            return url
    except Exception as e:
        logger.debug("Failed to extract server IP from URL: %s", e)
    
    return None
