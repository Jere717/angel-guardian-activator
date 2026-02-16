# Angel Guardian - Programa Activador

Aplicación de escritorio para **crear usuarios** y **generar códigos QR** de activación.
Se comunica con el servidor FastAPI por red local.

---

## Requisitos

- Python 3.10+ (probado con 3.12)
- Acceso a la red local donde corre el servidor

---

## Instalación

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

---

## Configuración del servidor

El activador usa `settings.json` para recordar la URL. Si no existe, usa por defecto:

```
http://localhost:8000
```

### Mismo PC (servidor + activador)
Usá:
```
http://localhost:8000
```

### PCs separadas (misma red)
Usá la IP del servidor, por ejemplo:
```
http://192.168.1.106:8000
```

Para obtener la IP del servidor (Ubuntu):
```bash
ip a | rg "inet "
```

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

