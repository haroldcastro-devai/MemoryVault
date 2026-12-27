# Arquitectura de MemoryVault

## Visión general

MemoryVault es una aplicación de escritorio Windows (Tkinter) con un único usuario. Toda la información (registros y marcadores) vive en una base SQLite **en memoria** mientras la app está abierta; al guardar se serializa, se cifra y se escribe como un único archivo `vault.bin`. La sincronización con la nube es opcional y replica ese mismo archivo cifrado.

```text
┌────────────────────────────── vault/app.py ──────────────────────────────┐
│  Interfaz Tkinter (ventana sin barra de título, paneles redondeados)     │
│  · Acceso   · Registros   · Marcadores   · Diálogos de importar y nube  │
└───────────────┬──────────────────────────────┬───────────────────────────┘
                │                              │
                ▼                              ▼
      ┌──────────────────┐          ┌──────────────────────┐
      │  vault/store.py  │          │    vault/sync.py     │
      │  Vault (SQLite   │◄─────────│  SyncManager         │
      │  en memoria)     │  bytes   │  GoogleDriveProvider │
      │  records         │  cifrados│  OneDriveProvider    │
      │  bookmarks       │          │  WebDavProvider      │
      └────────┬─────────┘          └──────────┬───────────┘
               │                               │ HTTPS (solo datos cifrados)
               ▼                               ▼
      ┌──────────────────┐          ┌──────────────────────┐
      │  vault/crypto.py │          │  Nube del usuario    │
      │  Scrypt + AES-GCM│          │  MemoryVault/        │
      └────────┬─────────┘          │    vault.bin         │
               ▼                    │    backups/*.bin     │
         vault.bin (cifrado)        └──────────────────────┘
               ▲
      ┌────────┴──────────┐
      │ vault/bookmarks.py│  Detección y lectura en solo lectura de marcadores
      │ navegadores       │  (Chrome, Edge, Brave, Firefox, …)
      └───────────────────┘
```

## Módulos

| Módulo | Responsabilidad |
|---|---|
| `main.py` | Punto de entrada: lanza `vault.app.main()`. |
| `vault/crypto.py` | Derivación de clave con Scrypt y cifrado/descifrado AES-256-GCM. |
| `vault/store.py` | `Vault`: base SQLite en memoria, carga/guardado cifrado, registros, marcadores y bloqueo de permisos del archivo. |
| `vault/bookmarks.py` | Detección de navegadores instalados, lectura de marcadores en solo lectura e importación de una fuente al vault. |
| `vault/sync.py` | Configuración de nube con secretos DPAPI, copias locales, proveedores y `SyncManager` en segundo plano. |
| `vault/app.py` | Toda la interfaz Tkinter: acceso, ventana principal con Registros y Marcadores, formulario, detalle de marcador y diálogos de importación y sincronización. |

## Formato de `vault.bin`

```text
┌──────────┬──────────────┬──────────────┬───────────────────────────────┐
│ MAGIC    │ SALT         │ NONCE        │ CIPHERTEXT + TAG              │
│ 6 bytes  │ 16 bytes     │ 12 bytes     │ variable                      │
│ "MVLT1\0"│ aleatorio    │ aleatorio    │ AES-256-GCM(imagen SQLite)    │
└──────────┴──────────────┴──────────────┴───────────────────────────────┘
```

- Clave: `Scrypt(password, salt, N=2^15, r=8, p=1, len=32)`.
- Cifrado: AES-256-GCM con `MAGIC` como dato asociado (AAD), de modo que una cabecera alterada invalida el descifrado.
- El texto plano es la serialización completa de la base SQLite en memoria (`conn.serialize()`); al abrir se descifra y se carga con `sqlite3.deserialize()`.
- El archivo no es un `.db` válido: SQLite no puede abrirlo.

## Modelo de datos

- `owner(id=1, username, display_name, created_at)`: usuario único.
- `records(id, title, username, url, password, notes, created_at, updated_at)`: credenciales.
- `bookmarks(id, source, browser, profile, guid, folder, title, url, position, date_added, imported_at)` con `UNIQUE(source, guid)`.
- `bookmark_sources(source, browser, profile, imported_at, count)`: última importación por fuente (navegador + perfil).

Los registros y los marcadores comparten la misma imagen SQLite; por eso ambos quedan cifrados en `vault.bin` y viajan juntos en cada copia o sincronización.

## Flujos principales

### Primer acceso

1. La UI pide usuario, nombre visible y contraseña (mínimo 8 caracteres), sin valores personales precargados.
2. `Vault.create()` crea el esquema en memoria y guarda el vault cifrado.
3. Si se definió `MEMORYVAULT_LEGACY_DB` con una base heredada compatible, se importan sus registros con `import_legacy_sqlite()`.
4. Se registra el acceso (copia de seguridad) y se muestra la ventana principal.

### Ubicación del vault

`default_vault_path()` resuelve la ruta sin rutas fijas de usuario:

1. Si `MEMORYVAULT_HOME` está definida, usa esa carpeta (la crea si no existe).
2. Si no, reutiliza un `vault.bin` existente junto a la aplicación o en `%LOCALAPPDATA%\MemoryVault`.
3. Si no existe ninguno, lo crea en `%LOCALAPPDATA%\MemoryVault\vault.bin`.

### Inicio de sesión y copia previa

1. `Vault.unlock()` descifra el vault y carga SQLite en memoria.
2. `SyncManager.on_access()` crea siempre una copia local cifrada en `backups/vault_AAAAMMDD_HHMMSS.bin` (sin sobrescribir nunca) y, si la nube está activa, encola su subida.
3. La ventana principal muestra el estado de la nube en la barra superior (consulta periódica cada 600 ms; el hilo de trabajo no toca Tk).

### Guardado, edición y borrado de registros

- `Vault.upsert()`, `delete()` y `delete_older_than()` actualizan SQLite en memoria y llaman a `Vault.save()`, que cifra y escribe el archivo local de forma atómica (temporal + reemplazo).
- La UI llama a `SyncManager.notify_change()`; el hilo trabajador sube el `vault.bin` actual a la nube.

### Importación de marcadores

1. La pestaña **Marcadores** abre el diálogo **Importar…**; la UI llama a `detect_sources()` y lista navegadores y perfiles disponibles junto con el conteo ya importado por fuente.
2. Al confirmar una fuente, `import_source_into_vault(vault, source)` lee primero todos los marcadores con `read_source_bookmarks(source)`. Si la lectura falla, el vault no se modifica.
3. Si la lectura funciona, `Vault.replace_bookmarks(source.key, browser, profile, items)` reemplaza la instantánea de esa fuente en SQLite y llama a `Vault.save()`.
4. La UI llama a `SyncManager.notify_change()`: el hilo trabajador sube el `vault.bin` actualizado, que ya contiene los marcadores cifrados. No hay un canal de sincronización específico para marcadores.

### Sincronización en la nube

- `SyncManager` usa un hilo daemon con variables de condición y coalescencia: varias peticiones seguidas se agrupan en una sola subida.
- Orden de un trabajo con accesos pendientes:
  1. `provider.ensure_structure()` crea (o localiza) `MemoryVault/` y `MemoryVault/backups/`.
  2. Descarga el `vault.bin` remoto actual; si difiere del local y de las copias que se van a subir, lo guarda primero como copia nueva en `backups/`.
  3. Sube cada copia de acceso a `backups/` (solo si el nombre no existe).
  4. Sube `vault.bin` actual (crear o actualizar).
- Si falla cualquier paso, el estado pasa a error y los accesos pendientes se conservan para reintentar en el siguiente cambio, acceso o cierre.
- Al cerrar la app se solicita una última subida y se espera hasta 5 s al hilo.

### Proveedores

Todos implementan `CloudProvider`:

- `ensure_structure()`
- `upload_current(data)`
- `upload_backup(filename, data) -> bool` (no sobrescribe copias existentes)
- `download_current() -> bytes | None`
- `test_connection()`

**No existe ningún método de borrado remoto.** Las operaciones son crear, consultar y actualizar.

| Proveedor | Autenticación | Notas |
|---|---|---|
| Google Drive | OAuth2 app de escritorio: PKCE + redirección loopback en `127.0.0.1` | Crear archivo con `POST`, actualizar con `PATCH` (API v3) |
| Microsoft OneDrive | Flujo de código de dispositivo de Entra ID | Microsoft Graph sobre `/me/drive/root:/...` |
| WebDAV | Basic auth (usuario + contraseña o contraseña de aplicación) | `MKCOL`, `PUT`, `HEAD`/`PROPFIND`, `GET` |

### Interfaz

- Ventana principal sin barra de título (`overrideredirect(True)`), con presencia en barra de tareas, arrastre manual y esquinas redondeadas nativas (DWM) con respaldo de región.
- Los paneles, campos, botones y la tarjeta de acceso son widgets `Canvas` que dibujan rectángulos redondeados reales (`_round_rect_points`).
- El panel izquierdo tiene dos pestañas: **Registros** (búsqueda, lista y botones de alta, eliminación y limpieza) y **Marcadores** (búsqueda, lista por título y navegador, e importación, apertura y copia de URL).
- El panel derecho muestra el formulario del registro en la pestaña Registros y el detalle del marcador seleccionado en la pestaña Marcadores.
- La ventana de sincronización es un `Toplevel` también sin barra de título, arrastrable, con logo propio (nube con flechas de sincronización), botón de cierre y tecla `Escape`.
- El diálogo **Importar marcadores** sigue el mismo estilo: `Toplevel` sin barra de título, arrastrable, redondeado, con logo de marcador, lista de fuentes detectadas, mensaje de estado, resumen y cierre con `Escape`.
- El `Treeview` usa un estilo sin marco ni borde blanco de foco.

### Marcadores de navegadores

- `detect_sources()` recorre las rutas conocidas de navegadores Chromium y los perfiles de Firefox (`profiles.ini` y carpeta `Profiles`).
- `read_source_bookmarks()` devuelve diccionarios homogéneos: `guid`, `title`, `url`, `folder`, `date_added`.
- `import_source_into_vault()` lee primero la fuente y luego llama a `Vault.replace_bookmarks()`, que guarda una instantánea por fuente (navegador + perfil): añade nuevos, actualiza existentes y retira los desaparecidos solo en el vault local.
- Las acciones de la interfaz permiten abrir solo URLs `http`/`https` y copiar la URL; no se importan contraseñas, cookies, historial ni caché.
- Los archivos del navegador nunca se modifican; para Firefox se copia `places.sqlite` y sus `-wal`/`-shm` a un directorio temporal que se elimina al terminar la lectura.

## Decisiones de diseño

- **Crear/actualizar únicamente**: evita pérdida de datos en la nube por errores o condiciones de carrera.
- **Copia previa en cada acceso**: siempre existe una versión anterior al último inicio de sesión, tanto local como remota.
- **Sin credenciales OAuth embebidas**: cada usuario registra su propia app de Google o Microsoft.
- **Secretos fuera del vault**: los tokens y contraseñas de nube se guardan en `sync_config.json` protegidos con DPAPI; nunca se suben.
- **Sin dependencias HTTP externas**: solo `cryptography` y la biblioteca estándar.
- **Marcadores dentro del vault**: se reutiliza el mismo cifrado, las mismas copias y la misma sincronización, sin añadir archivos ni protocolos nuevos.

---

Desarrollado por: hcastro
Revisado por: Sistema automático
