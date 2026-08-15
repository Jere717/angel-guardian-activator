## Guía mejorada y más clara

### 1. Activa el perfil `Maestros` en NetSetMan
- Abre NetSetMan.
- Selecciona el perfil `Maestros`.
- Haz clic en `Activate` / `Aplicar`.
- Espera la confirmación de que se aplicó.

> Si no aparece confirmación, el perfil no se aplicó y no debes continuar.

---

### 2. Comprueba la IP actual del adaptador
Después de aplicar el perfil:

- Abre CMD.
- Ejecuta:
  - `ipconfig /all`

Busca el adaptador Wi-Fi que está usando la red `Maestros` y verifica:
- Dirección IPv4
- Máscara de subred
- Puerta de enlace
- DNS
- Si aparece una dirección `169.254.x.x`
- Si la IP es distinta de la que esperas (p. ej. 192.x.x.x en lugar de 10.x.x.x)

> Si la IP actual no es el rango 10.x.x.x que configuraste, puede ser porque no se aplicó el perfil al adaptador correcto, estás conectado a otro AP/SSID, o Windows está usando otra red.

---

### 3. Si ves `169.254.x.x`, esto es lo que debes hacer
`169.254.x.x` significa que Windows no pudo usar la configuración de red válida.

- En NetSetMan, desactiva el perfil actual.
- Vuelve a seleccionar `Maestros`.
- Actívalo otra vez.
- Si el problema persiste, cambia temporalmente a modo DHCP automático:
  - En NetSetMan o en Windows, pon la red en `Obtener IP automáticamente`.
  - Aplica el cambio.
  - Revisa `ipconfig /all` otra vez.

> Esto te dice si la red puede dar IP automáticamente; si sí, el problema está en la IP fija configurada.

---

### 4. Qué significa “usar DHCP momentáneo”
- “DHCP momentáneo” = cambiar la conexión para que obtenga la IP automáticamente desde la red.
- No es un comando, es una prueba:
  - si con DHCP el PC recibe una IP válida, entonces la red funciona y la IP fija estaba mal.
  - si sigue sin IP válida, el problema es la red o el adaptador.

---

### 5. Comprueba también el celular
En el celular conectado a `Maestros`, verifica:
- SSID exacto
- IP asignada
- Máscara/gateway

Debe estar en el mismo rango LAN que la PC del servidor:
- Ejemplo válido:
  - PC: `10.0.20.240`
  - Móvil: `10.0.20.150`

Si el móvil tiene IP de otra subred, no funcionará.

---

### 6. Prueba la conexión desde el PC
Si la PC tiene IP `10.0.20.240`, abre un navegador y visita:
- `http://10.0.20.240:8000`

Si carga, la IP es correcta y el servidor está accesible en la red.

---

### 7. Qué hacer si no carga
- Revisa que el servidor esté corriendo.
- Usa la IP LAN real del PC, NO `127.0.0.1`.
- Asegúrate de que el móvil también esté en `Maestros` y en la misma subred.
- Si falla, repite:
  - aplicar perfil `Maestros`
  - verificar `ipconfig`
  - verificar móvil

---

## Resumen final

1. Aplica `Maestros` en NetSetMan.
2. Comprueba IP con `ipconfig /all`.
3. Si aparece `169.254.x.x`, vuelve a aplicar el perfil y prueba DHCP automático.
4. Verifica que el móvil esté en la misma red y rango.
5. Usa esa IP real en el activador.
6. Si el problema sigue, el fallo es de red/segmentación, no solo de la app.

> Esta versión es más clara: si no se aplica la IP fija, prueba activarlo de nuevo y, si hace falta, cambia a DHCP temporal para saber si el adaptador puede conectarse bien.