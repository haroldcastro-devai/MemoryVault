# Registro de cambios

Todos los cambios notables de MemoryVault se documentan en este archivo. El formato sigue las ideas de *Keep a Changelog*; el proyecto todavía no usa versionado semántico estricto.

## [No publicado]

### Añadido

- Vault cifrado de un solo usuario: Scrypt (`N=2^15, r=8, p=1`) + AES-256-GCM sobre una imagen SQLite mantenida en memoria, con cabecera `MVLT1\0`.
- Gestión de registros: alta, edición, búsqueda, copia de contraseña, eliminación y limpieza de registros antiguos.
- Importación inicial opcional de los registros de una base heredada configurada con `MEMORYVAULT_LEGACY_DB`.
- Interfaz Tkinter oscura con acento amarillo: ventana sin barra de título, arrastrable, con presencia en la barra de tareas y esquinas redondeadas nativas (DWM + respaldo de región).
- Paneles, campos, botones y tarjeta de acceso con esquinas realmente redondeadas dibujadas en `Canvas`; `Treeview` sin marco blanco de foco.
- Sincronización opcional con la nube desde el botón **Sincronización**:
  - Google Drive con OAuth2 de app de escritorio (PKCE + loopback).
  - Microsoft OneDrive con flujo de código de dispositivo de Entra ID.
  - WebDAV (Nextcloud, ownCloud u otros) con usuario y contraseña de aplicación.
- Copias de seguridad cifradas automáticas en cada acceso, locales (`backups/`) y remotas (`MemoryVault/backups/`), sin sobrescribir copias existentes.
- Regla de solo crear/actualizar en la nube: no existe operación de borrado remoto.
- Secretos de sincronización (tokens y contraseñas) protegidos con Windows DPAPI en `sync_config.json`.
- Proveedores con transporte HTTP propio sobre la biblioteca estándar (`urllib`), sin dependencias HTTP externas.
- Diálogo de sincronización sin barra de título, arrastrable, con logo de nube y flechas, botón de cierre (`✕`) y cierre con `Escape`.
- Módulo de marcadores (`vault/bookmarks.py`): detección de Chrome, Edge, Brave, Chromium, Vivaldi, Yandex, Opera, Opera GX y Firefox por perfil; lectura en modo solo lectura.
- Almacenamiento de marcadores en el vault (`bookmarks`, `bookmark_sources`) con instantánea por fuente y búsqueda.
- Pestaña **Marcadores** en la ventana principal: búsqueda por título, carpeta, URL o navegador, contador, panel de detalle, apertura en navegador (solo `http`/`https`) y copia de URL.
- Diálogo **Importar marcadores**: elige navegador o perfil detectado, muestra cuántos marcadores hay importados por fuente, importa solo marcadores y presenta el resumen de nuevos, actualizados y retirados.
- Importación de marcadores a la nube: al guardar el vault cifrado, `SyncManager.notify_change()` sube `vault.bin` con los marcadores incluidos, sin canal adicional y sin borrado remoto.
- Función `import_source_into_vault()` y resultado `ImportResult` para importar una fuente desde código y desde la interfaz.
- Pruebas unitarias para cifrado, vault, sincronización (incluido servidor WebDAV falso local y transporte simulado de Google/OneDrive), lectura de marcadores, almacenamiento/importación de marcadores y sincronización cifrada de marcadores.

### Cambiado

- La ubicación del vault se puede configurar con `MEMORYVAULT_HOME`; por defecto se usa `%LOCALAPPDATA%\MemoryVault\vault.bin`.
- La importación opcional de una base heredada se activa con `MEMORYVAULT_LEGACY_DB`; las pruebas crean sus propias bases SQLite temporales.

### Corregido

- Google Drive: la actualización de `vault.bin` usaba `POST` y la API v3 devolvía `HTTP 404`; ahora crear usa `POST` y actualizar usa `PATCH` sobre `/upload/drive/v3/files/{id}?uploadType=multipart`.
- El campo de entrada redondeado (`RoundedEntry.delete`) ya no sombrea el borrado de formas del `Canvas`.
- Eliminado el marco rectangular de foco del `Treeview` mediante estilo propio sin borde.

### Notas

- Las copias antiguas en texto plano (`.db`, `.sql`, `.db-shm`, `.db-wal`) no se eliminan automáticamente; conviene moverlas o borrarlas cuando el vault cifrado esté verificado.

---

Desarrollado por: hcastro
Revisado por: Sistema automático
