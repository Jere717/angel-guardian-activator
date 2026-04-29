# Fix: Reconexión Automática al Servidor (Reinicio Servidor)

## 🔴 Problema Original

Cuando reiniciabas el servidor:
```
[Servidor corriendo] → [Activador conectado] ✅
[Cierras servidor] → [Abres servidor de nuevo]
[Activador intenta conectar] → "Beacon not found, using fallback IP: 192.168.1.250"
[Error] No route to host ❌
```

**Causa**: 
- El servidor NO envía beacons UDP
- El activador escucha beacons durante 15 segundos y si no encuentra nada, cae al fallback IP hardcodeado (`192.168.1.250`)
- Ese fallback IP no es válido para tu red

---

## ✅ Solución Implementada

### Cambio 1: Guardar Última IP Exitosa

```python
@dataclass
class AppSettings:
    last_known_ip: str = ""  # ← NUEVO: última IP que funcionó
```

### Cambio 2: Usar Última IP en Lugar del Fallback Hardcodeado

**Antes:**
```
Beacon not found → Fallback a 192.168.1.250 (FIJO, inválido)
```

**Ahora:**
```
Beacon not found → Usar última IP conocida (ej: 10.0.20.232)
```

### Cambio 3: Guardar IP Cuando la Conexión es Exitosa

Cuando el activador se conecta correctamente al servidor, guarda esa IP en `last_known_ip` dentro de `settings.json`.

---

## 🎯 Flujo Ahora

### Primera Vez (sin last_known_ip):
```
1. Activador intenta descubrir beacon (15 seg)
2. No encuentra beacon
3. Cae al fallback IP: 192.168.1.250
4. Intenta conectar (probablemente falla si no está configurado manualmente)
5. Usuario edita base_url manualmente: "http://10.0.20.150:8000"
6. Se conecta exitosamente → GUARDA IP en last_known_ip
```

### Segunda Vez (servidor reinicia):
```
1. Activador intenta descubrir beacon (15 seg)
2. No encuentra beacon
3. Usa last_known_ip: "10.0.20.150" (guardada antes)
4. Intenta conectar a http://10.0.20.150:8000
5. ¡Funciona! ✅ Servidor se reconecta automáticamente
```

---

## 📝 Archivo: `settings.json` del Activador

**Antes (sin IP guardada):**
```json
{
  "base_url": "http://127.0.0.1:8000",
  "auth_token": "...",
  "auto_refresh": false,
  "discovered_ip": ""
}
```

**Después de primera conexión exitosa:**
```json
{
  "base_url": "http://10.0.20.150:8000",
  "auth_token": "...",
  "auto_refresh": false,
  "discovered_ip": "",
  "last_known_ip": "10.0.20.150"  ← NUEVA
}
```

---

## 🔍 Qué Cambió en el Código

### `activator/settings.py`
```python
@dataclass
class AppSettings:
    # ... otros campos ...
    last_known_ip: str = ""  # ← NUEVO
```

### `activator/ui.py`

**Método `_apply_beacon_fallback()`:**
- Ahora intenta usar `last_known_ip` en lugar del fallback hardcodeado
- Solo si no hay `last_known_ip`, cae al fallback `192.168.1.250`

**Método `_save_successful_ip()`:**
- Se llama cuando la conexión es exitosa
- Extrae la IP del `base_url` y la guarda en `last_known_ip`

**Método `_test_connection()`:**
- Ahora llama a `_save_successful_ip()` después de conectarse exitosamente

---

## ✨ Ventajas de Esta Solución

✅ **Funciona sin cambios en el servidor** - El servidor no envía beacons, pero el activador ahora es inteligente  
✅ **Reconexión automática tras reinicio** - Si el servidor se reinicia, el activador se reconecta automáticamente  
✅ **Reutiliza la última IP conocida** - No depende de un fallback IP hardcodeado  
✅ **Se adapta a cambios de red** - Si cambias de red, el usuario edita manualmente y se guarda la nueva IP  

---

## 🧪 Cómo Probar

### 1️⃣ Primera vez (inicial):
```bash
# Abre el activador
python main.py  # En Activation Programa

# Intenta descubrir (fallará el beacon, usa fallback)
# Edita manualmente base_url en la UI: "http://10.0.20.150:8000"
# Haz clic en "Probar"
# Se conecta exitosamente ✅
# La IP se guarda automáticamente en last_known_ip
```

### 2️⃣ Segunda vez (servidor reinicia):
```bash
# Servidor se reinicia
python main.py  # En PanelAlertasEscolares

# En el activador (ya abierto):
# Se intenta reconectar automáticamente
# Usa la última IP conocida
# ¡Funciona! ✅
```

---

## 📌 Nota Importante

Si cambias de red (de "Maestros" a "Estudiantes"):
- La IP será diferente
- El activador seguirá intentando la última IP (que ya no funciona)
- **Solución**: Edita manualmente la base_url en la UI con la nueva IP
- Se guardará la nueva IP

Para evitar esto, **usa IP FIJA** en el servidor (ver CONFIGURACION_GENERAL.md sección "6.5) IP FIJA").

