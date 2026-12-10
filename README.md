# Angel Guardian - Programa Activador

Aplicación de escritorio para **crear usuarios** y **generar códigos QR** de activación.
Se comunica con el servidor FastAPI; las conexiones remotas requieren HTTPS.

---

## Requisitos

- Python 3.12 de 64 bits recomendado (la suite se desarrolla en Linux; Windows no se ha ejecutado en este entorno)
- Acceso a la red local donde corre el servidor

---

## Instalación

### Windows 10/11 (64 bits)

Instala Python 3.12 de 64 bits desde python.org, incluyendo Tcl/Tk. En PowerShell, desde la
carpeta del proyecto:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe main.py
```

Permite el acceso en el Firewall de Windows solo en redes privadas; para el descubrimiento
automático se necesita UDP 5008 entrante. La conexión remota requiere HTTPS con certificado
confiable; HTTP solo funciona en localhost. No instales la aplicación dentro de `C:\Program Files`
si ejecutas desde el código fuente, porque sus ajustes se guardan junto al proyecto.
El icono de bandeja de Windows permite abrir/ocultar la ventana, actualizar usuarios, consultar
conexión y salir. Cerrar la ventana la oculta; para cerrar el programa usa «Salir» en la bandeja.
La bandeja no se habilita en Ubuntu; allí el cierre de ventana conserva el comportamiento normal.
El modo de bajo consumo configura la autoactualización de usuarios a 30 segundos y aplica el
cambio inmediatamente si está activa. No limita la memoria del proceso ni cambia los timeouts de
red; en equipos de 4 GB se debe medir el consumo en Windows antes de producción.

### Linux

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### Empaquetar como ejecutable Windows

**Herramienta recomendada: PyInstaller en modo `onedir`.** Ya está configurado en
`activator.spec` y `build_windows.ps1`. Se distribuye toda la carpeta, no solo el `.exe`.
Este formato evita la extracción temporal propia del modo de un solo archivo y es más sencillo
de diagnosticar. Compila en Windows con Python 3.12 de 64 bits (Ubuntu no genera este ejecutable).
Desde PowerShell:

```powershell
powershell -ExecutionPolicy Bypass -File .\build_windows.ps1
```

La carpeta `dist\AngelGuardianActivador\` es el paquete que debe copiarse completo. Los ajustes
y el historial se guardan bajo `%LOCALAPPDATA%\AngelGuardian\Activador\`; los logs rotativos
están en `logs`. Un `settings.json` existente junto al ejecutable se conserva como configuración
legada, y `AG_ACTIVATOR_SETTINGS_PATH` permite indicar una ruta explícita.

La compilación no consulta la API. Antes de producción, valida en Windows la apertura, bandeja,
impresión/exportación y conexión de forma controlada, además del instalador y el antivirus del
equipo objetivo.

### Publicar una actualización

1. Cierra el Activador y conserva como respaldo `%LOCALAPPDATA%\AngelGuardian\Activador\`,
   que contiene los ajustes y el historial local de códigos.
2. Compila la nueva versión con el mismo script y prueba su carpeta completa en una PC de ensayo.
   Comprueba apertura, conexión al servidor de ensayo, bandeja, exportación e impresión.
3. Reemplaza la carpeta del programa por la nueva; no borres la carpeta de datos del usuario.
   Revisa el diagnóstico de conexión después de iniciar.

El Activador no actualiza la base de datos. No hay actualizador automático: publica cada carpeta
de forma controlada. Para repetir builds en el tiempo, registra las versiones exactas de Python
y dependencias usadas en cada publicación; el proyecto aún no tiene un archivo de bloqueo.

---

## Configuración del servidor

El activador usa `settings.json` para recordar la URL. Si no existe, usa por defecto:

```
http://localhost:8717
```

### Mismo PC (servidor + activador)
Usá:
```
http://localhost:8717
```

### PCs separadas (misma red)
Configurar una URL HTTPS con certificado confiable, por ejemplo:
```
https://servidor-escuela.example
```

El servidor FastAPI iniciado directamente por `main.py` no configura TLS. Para usar el Activador
desde otra PC, publicar la API detrás de un proxy inverso con TLS y apuntar `settings.json` a su
URL HTTPS. El Activador rechaza HTTP para direcciones remotas para no exponer credenciales de
autenticación; HTTP solo está permitido en `localhost`/loopback.

## Diagnóstico y recuperación

La portada mantiene visible el diagnóstico de conexión. Ante TLS, timeout, conexión rechazada o
rechazo HTTP indica qué revisar (certificado/reloj, URL/puerto/Firewall o token, respectivamente).
Los errores de operaciones también se escriben en el registro del Activador y quedan en el panel
de estado. Comprueba el resultado de una operación sensible en el servidor antes de repetirla si
se perdió la conexión durante la respuesta.

Si `settings.json` contiene JSON inválido, intervalos fuera de rango o booleanos mal escritos, el
programa muestra el problema y utiliza solo los valores predeterminados documentados para ese
ajuste. Si falta `auth_token`, lo advierte porque el servidor puede rechazar las operaciones
protegidas. Corrige la configuración indicada en lugar de desactivar la validación TLS.

## Estado real de preparación para producción

**Todavía no se puede certificar como listo para producción.** Las pruebas locales no sustituyen
el build y la prueba funcional en Windows 10/11 en los equipos de la escuela, con el servidor de
ensayo y las políticas de Firewall/antivirus reales. No se requieren cambios de base de datos por
el Activador: consulta la guía del servidor antes de actualizar PostgreSQL o la API PHP.

---

## Uso básico

1. Abrir el programa:

```bash
python3 main.py
```

2. Completar campos:
- **DNI**
- **Nombre**
- **Apellido**
- **Rol** (student | staff)
- **Año inicial** (solo student, 1–7)

3. Crear usuario y generar QR.

4. El usuario escanea el QR en la app móvil.

---

## Qué muestra la tabla

- ID
- DNI
- Nombre
- Apellido
- Rol
- Año inicial
- Activado
- Device ID
- Fecha de activación

---

## Notas

- El campo **Año inicial** se oculta automáticamente si el rol es `staff`.
- Si el usuario ya está activado, el QR se limpia y se solicita confirmación para generar uno nuevo.
