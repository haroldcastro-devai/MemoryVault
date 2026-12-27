# MemoryVault

MemoryVault es una aplicación de escritorio para Windows que reúne credenciales de acceso y marcadores de navegador en un único archivo cifrado (`vault.bin`). Está pensada para una sola persona: no usa cuentas, servidores propios ni bases de datos externas.

La base SQLite se mantiene en memoria mientras la aplicación está abierta y solo se guarda en disco como un blob cifrado con AES-256-GCM. De forma opcional, MemoryVault puede respaldar ese mismo archivo en Google Drive, Microsoft OneDrive o WebDAV.

## Capturas

| Registros | Marcadores |
|---|---|
| ![Pestaña Registros de MemoryVault](docs/capturas/registros.png) | ![Pestaña Marcadores de MemoryVault](docs/capturas/marcadores.png) |

![Diálogo para importar marcadores de un navegador o perfil](docs/capturas/importar.png)

*Capturas tomadas con un vault de ejemplo y datos genéricos.*

## Qué incluye

- **Usuario único**: se registra en el primer acceso con usuario, nombre visible y contraseña maestra (mínimo 8 caracteres).
- **Cifrado en reposo**: la contraseña maestra deriva una clave con **Scrypt** (`N=2^15, r=8, p=1`) y la base SQLite completa se cifra con **AES-256-GCM**. En disco nunca queda un `.db` abierto ni datos en texto plano.
- **Registros**: alta, edición, búsqueda, copia de contraseña, eliminación y limpieza de registros antiguos.
- **Marcadores de navegador**: detecta Chrome, Edge, Brave, Chromium, Vivaldi, Yandex, Opera, Opera GX y Firefox, perfil por perfil. Desde la pestaña **Marcadores** puedes elegir un navegador o perfil, importar solo sus marcadores, buscarlos, abrir direcciones `http`/`https` y copiar su URL.
- **Interfaz propia**: ventana oscura sin barra de título, arrastrable, con esquinas y paneles redondeados. El acceso, los registros, los marcadores y la sincronización conviven en la misma ventana.
- **Sincronización opcional con la nube**:
  - Google Drive (OAuth2 de app de escritorio con PKCE y redirección loopback).
  - Microsoft OneDrive (flujo de código de dispositivo de Microsoft Entra ID).
  - WebDAV: Nextcloud, ownCloud u otro servidor compatible.
  - Solo **crea o actualiza**; no existe ninguna operación de borrado remoto.
  - En cada acceso se guarda una **copia cifrada previa al ingreso**, local y en la nube.
  - Los secretos de acceso (tokens y contraseñas) se protegen con **Windows DPAPI**.

## Seguridad en una mirada

| Aspecto | Implementación |
|---|---|
| Cifrado | AES-256-GCM con cabecera `MVLT1\0` + salt + nonce |
| Derivación de clave | Scrypt con salt aleatorio de 16 bytes |
| Almacenamiento | SQLite en memoria; en disco solo el blob cifrado |
| Marcadores | Lectura en solo lectura de los navegadores; se guardan cifrados dentro del vault |
| Copias | Locales en `backups/` y remotas en `MemoryVault/backups/`; nunca se sobrescriben |
| Secretos de nube | Cifrados con DPAPI en `sync_config.json` |
| Datos en la nube | Solo el `vault.bin` cifrado y metadatos mínimos (nombres, tamaños, fechas) |

Más detalle en [docs/SEGURIDAD.md](docs/SEGURIDAD.md) y [docs/ARQUITECTURA.md](docs/ARQUITECTURA.md).

## Estructura del repositorio

```text
MemoryVault/
├─ main.py                 # Punto de entrada
├─ vault/
│  ├─ crypto.py            # Scrypt + AES-256-GCM
│  ├─ store.py             # SQLite en memoria, registros y marcadores
│  ├─ bookmarks.py         # Detección y lectura de marcadores de navegadores
│  ├─ sync.py              # Proveedores de nube, copias y gestor en segundo plano
│  └─ app.py               # Interfaz Tkinter
├─ tests/                  # Pruebas unitarias con unittest
├─ docs/                   # Arquitectura, seguridad y guías
├─ scripts/                # Utilidades de desarrollo
├─ build.bat               # Compilación con PyInstaller
├─ LICENSE                 # Licencia propietaria (todos los derechos reservados)
└─ README.md
```

## Requisitos

- Windows 10 u 11 (la interfaz, DPAPI y la compilación asumen Windows).
- Python 3.11 o superior (probado con Python 3.14).
- Dependencias: `cryptography` y `pyinstaller` (ver `requirements.txt`).

## Inicio rápido

```powershell
python main.py
```

También puedes ejecutar el binario generado con `build.bat` (`dist\MemoryVault.exe`).

1. En el primer arranque la aplicación pide crear el usuario único y la contraseña maestra.
2. Si defines `MEMORYVAULT_LEGACY_DB` con una base heredada compatible, sus registros se importan al vault cifrado durante el primer acceso.
3. El vault se guarda en `vault.bin`: se reutiliza uno existente junto a la aplicación o en `%LOCALAPPDATA%\MemoryVault`; si no hay ninguno, se crea en `%LOCALAPPDATA%\MemoryVault\vault.bin`. Puedes indicar otra carpeta con la variable de entorno `MEMORYVAULT_HOME`.
4. En la ventana principal, las pestañas **Registros** y **Marcadores** cambian el contenido del panel izquierdo. El botón **Sincronización** abre la configuración de la nube.

Variables de entorno opcionales:

- `MEMORYVAULT_HOME`: carpeta donde viven `vault.bin`, `sync_config.json` y `backups/`.
- `MEMORYVAULT_LEGACY_DB`: ruta a una base heredada compatible para importar durante el primer acceso.

## Sincronización con la nube

Guía paso a paso, incluido cómo registrar la app OAuth de Google y Microsoft: [docs/SINCRONIZACION.md](docs/SINCRONIZACION.md).

Resumen:

- La configuración se guarda en `sync_config.json`, junto al `vault.bin`.
- Al iniciar sesión se crea una copia local en `backups\vault_AAAAMMDD_HHMMSS.bin`; si la nube está activa, se sube a `MemoryVault/backups/` y se actualiza `MemoryVault/vault.bin`.
- Cada guardado, eliminación o importación de marcadores actualiza `vault.bin` en la nube en segundo plano.
- Si la nube tiene una versión de `vault.bin` distinta, se conserva antes como copia en `backups/`.
- La aplicación no tiene ninguna función para borrar archivos en la nube.

## Marcadores de navegadores

Guía completa del módulo: [docs/MARCADORES.md](docs/MARCADORES.md).

En la pestaña **Marcadores** de la ventana principal:

1. Pulsa **Importar…**.
2. Elige el navegador o perfil instalado que quieres importar.
3. Confirma con **Importar**. El diálogo muestra cuántos marcadores nuevos, actualizados y retirados hubo en esa fuente.

La importación guarda una instantánea por fuente (navegador + perfil): añade los nuevos, actualiza los existentes y retira del vault local los que ya no están en el navegador. Los marcadores quedan cifrados dentro de `vault.bin` y se incluyen en la siguiente sincronización con la nube.

El alcance se limita a los marcadores:

- **Sí**: títulos, URL, carpeta, fecha de alta y GUID.
- **No**: contraseñas guardadas, cookies, historial ni caché.

Los archivos del navegador nunca se modifican:

- **Chromium y derivados**: se lee el archivo `Bookmarks` (JSON) de cada perfil.
- **Firefox**: se copia temporalmente `places.sqlite` (y sus archivos `-wal`/`-shm` si existen) para leer sin bloquear la base.

## Pruebas

```powershell
python -m unittest discover -s tests -v
```

o, en PowerShell:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\test.ps1
```

Las pruebas cubren cifrado, vault, importación y almacenamiento de marcadores y sincronización. Las pruebas de nube usan un servidor WebDAV falso local y transporte simulado para Google Drive y OneDrive; no necesitan credenciales reales ni conexión a internet.

## Compilación del ejecutable

```bat
build.bat
```

Genera `dist\MemoryVault.exe` con PyInstaller (`--onefile --windowed`).

## Documentación

- [Arquitectura](docs/ARQUITECTURA.md)
- [Seguridad](docs/SEGURIDAD.md)
- [Sincronización en la nube](docs/SINCRONIZACION.md)
- [Marcadores de navegadores](docs/MARCADORES.md)
- [Contribución](CONTRIBUTING.md)
- [Política de seguridad](SECURITY.md)
- [Registro de cambios](CHANGELOG.md)
- [Licencia](LICENSE)

## Privacidad y alcance del cifrado

- En el repositorio **no** se versionan `vault.bin`, `sync_config.json`, `backups/`, ejecutables ni bases de datos (ver `.gitignore`).
- Las copias antiguas en texto plano (`.db`, `.sql`, `.db-shm`, `.db-wal`) deben permanecer fuera del repositorio y conviene moverlas o eliminarlas cuando el vault cifrado esté verificado.
- El cifrado protege los archivos en reposo y las copias en la nube. Mientras la aplicación está abierta y desbloqueada, los datos residen en memoria y un volcado del proceso podría exponerlos. Usa una contraseña maestra fuerte y cierra la aplicación al terminar.

## Licencia

Copyright (c) 2026 hcastro. **Todos los derechos reservados.** El código y la documentación son propiedad de su autor; no se concede permiso para redistribuirlos, modificarlos ni explotarlos comercialmente sin autorización previa por escrito. Consulta [LICENSE](LICENSE).

El repositorio se publica con fines de evaluación profesional y de portafolio.

---

Desarrollado por: hcastro
Revisado por: Sistema automático
