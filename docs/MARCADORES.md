# Marcadores de navegadores

MemoryVault detecta los navegadores instalados en Windows, lee sus marcadores **en modo solo lectura** y los guarda cifrados dentro de `vault.bin`. La funcionalidad está integrada en la ventana principal: pestaña **Marcadores**, botón **Importar…**, búsqueda, detalle, apertura y copia de URL. La sincronización con la nube no necesita un canal aparte porque los marcadores viajan dentro del mismo vault cifrado.

Alcance:

- **Sí**: marcadores (títulos, URL, carpeta, fecha de alta y GUID) de navegadores Chromium y Firefox, por perfil.
- **No**: contraseñas guardadas, cookies, historial ni caché.

Los archivos del navegador nunca se modifican ni se bloquean.

## Navegadores detectados

| Navegador | Variable | Ruta relativa |
|---|---|---|
| Google Chrome | `LOCALAPPDATA` | `Google\Chrome\User Data` |
| Microsoft Edge | `LOCALAPPDATA` | `Microsoft\Edge\User Data` |
| Brave | `LOCALAPPDATA` | `BraveSoftware\Brave-Browser\User Data` |
| Chromium | `LOCALAPPDATA` | `Chromium\User Data` |
| Vivaldi | `LOCALAPPDATA` | `Vivaldi\User Data` |
| Yandex Browser | `LOCALAPPDATA` | `Yandex\YandexBrowser\User Data` |
| Opera | `APPDATA` | `Opera Software\Opera Stable` |
| Opera GX | `APPDATA` | `Opera Software\Opera GX Stable` |
| Mozilla Firefox | `APPDATA` | `Mozilla\Firefox` (perfiles según `profiles.ini` y carpeta `Profiles`) |

### Chromium y derivados

- En cada directorio de datos se busca `Bookmarks` directamente (perfiles únicos como Opera) o dentro de cada subcarpeta de perfil que contenga `Bookmarks` (`Default`, `Profile 1`, etc.).
- El archivo es JSON; se recorren las raíces `bookmark_bar`, `other`, `synced`/`mobile` y cualquier raíz adicional tipo carpeta.
- La carpeta se expresa como ruta legible separada por ` / ` (por ejemplo `Barra de marcadores / Dev`).
- Los elementos sin URL se omiten; si un marcador no tiene título se usa la URL.
- `date_added` se convierte de microsegundos desde el 1 de enero de 1601 (UTC) a texto `YYYY-MM-DD HH:MM:SS` UTC.

### Firefox

- Los perfiles se obtienen de `profiles.ini` (respetando `IsRelative` y `Path`) y, además, de la carpeta `Profiles`; se deduplican por ruta resuelta y solo se incluyen los que tienen `places.sqlite`.
- `read_firefox_bookmarks()` copia `places.sqlite` y, si existen, sus archivos `-wal` y `-shm` a un directorio temporal antes de abrir SQLite, para no bloquear ni tocar la base del navegador. El directorio temporal se elimina al terminar la lectura.
- Se leen los marcadores (`moz_bookmarks.type = 1`) unidos a `moz_places` por `fk`.
- La carpeta se construye subiendo por los padres; los nombres de las raíces conocidas se traducen (`Menú de marcadores`, `Barra de herramientas de marcadores`, `Otros marcadores`, `Marcadores móviles`).
- Los marcadores dentro de **Etiquetas** (nodo 4) se excluyen para no duplicar entradas.
- `date_added` se convierte de microsegundos Unix a texto `YYYY-MM-DD HH:MM:SS` UTC.

## Uso desde la interfaz

1. Inicia sesión y pulsa la pestaña **Marcadores** en el panel izquierdo.
2. Pulsa **Importar…**. Se abre un diálogo sin barra de título, arrastrable, que lista los navegadores y perfiles detectados junto con la cantidad de marcadores ya importados de cada fuente.
3. Selecciona una fuente y pulsa **Importar** (o haz doble clic sobre la fila).
4. El diálogo muestra el resumen: nuevos, actualizados, retirados y total de la fuente. Si el archivo del navegador no se puede leer, el error se muestra en el diálogo y el vault no se modifica.
5. La lista de marcadores se actualiza y queda disponible para buscar por título, carpeta, URL o navegador. En el panel derecho se muestra el detalle del marcador seleccionado.

Acciones disponibles:

- **Abrir en navegador**: abre la URL en el navegador predeterminado. Solo se permiten direcciones `http` y `https`.
- **Copiar URL**: copia la dirección del marcador seleccionado al portapapeles.
- **Importar…**: vuelve a abrir el diálogo para importar otra fuente o actualizar la misma.

Después de importar, la aplicación:

- Guarda el vault cifrado en disco (`vault.bin`).
- Llama a `SyncManager.notify_change()` para que la nube reciba la nueva versión en segundo plano, si la sincronización está activa.
- Mantiene la regla de nube de solo crear o actualizar; nunca borra archivos remotos. Las versiones anteriores quedan protegidas por las copias de `backups/`.

## Uso desde código

```python
from vault.bookmarks import detect_sources, import_source_into_vault
from vault.store import Vault

vault = Vault(vault_path)
vault.unlock(master_password)
try:
    for source in detect_sources():
        result = import_source_into_vault(vault, source)
        print(source.browser, source.profile, result.added, result.updated, result.removed)

    # En la app, cada importación llama a SyncManager.notify_change().
    # Si la nube está activa, la próxima subida incluye el vault actualizado.
finally:
    vault.close()
```

`import_source_into_vault()` lee primero la fuente completa. Si el archivo del navegador está dañado o no se puede leer, lanza `BookmarkReadError` antes de tocar el vault. Si la lectura funciona, llama a `Vault.replace_bookmarks()`, que actualiza la instantánea y guarda el vault cifrado.

## Almacenamiento en el vault

Tablas creadas en `vault/store.py`:

- `bookmarks`: `id`, `source`, `browser`, `profile`, `guid`, `folder`, `title`, `url`, `position`, `date_added`, `imported_at`, con `UNIQUE(source, guid)` e índices por título y por fuente.
- `bookmark_sources`: última importación por fuente (`source`, `browser`, `profile`, `imported_at`, `count`).

Métodos de `Vault`:

| Método | Descripción |
|---|---|
| `replace_bookmarks(source, browser, profile, items)` | Sustituye la instantánea de una fuente. Devuelve `(nuevos, actualizados, retirados)`. Solo afecta a los marcadores de esa fuente y guarda el vault cifrado. |
| `bookmarks(query="", source=None)` | Lista o busca por título, carpeta, URL o navegador. |
| `get_bookmark(bookmark_id)` | Obtiene un marcador por id. |
| `count_bookmarks()` | Total de marcadores almacenados. |
| `bookmark_sources()` | Fuentes importadas con su fecha y cantidad. |

En `vault/bookmarks.py`:

| Elemento | Descripción |
|---|---|
| `BrowserSource` | Fuente detectada: clave, navegador, perfil, tipo y ruta. |
| `detect_sources()` | Devuelve las fuentes de navegadores y perfiles instalados. |
| `read_source_bookmarks(source)` | Lee los marcadores de una fuente sin modificar el navegador. |
| `ImportResult` | Resultado de la importación: fuente, nuevos, actualizados, retirados y total. |
| `import_source_into_vault(vault, source)` | Lee la fuente y reemplaza su instantánea en el vault. |

Detalles:

- Si un elemento no trae GUID se genera uno estable con `bookmark_fallback_guid(item)` (hash de URL, carpeta, título y fecha).
- Los GUID duplicados dentro de la misma instantánea se desambiguan con un sufijo posicional.
- La fuente es `chromium:<navegador>:<perfil>` o `firefox:<perfil>`.
- Al ser parte de la base SQLite del vault, los marcadores quedan cifrados dentro de `vault.bin`.
- La búsqueda hace coincidencias parciales sobre título, carpeta, URL y navegador y usa `COLLATE NOCASE` de SQLite (no distingue mayúsculas y minúsculas ASCII).

## Integración y pruebas

- **Interfaz (`vault/app.py`)**: pestaña **Marcadores**, lista con búsqueda, panel de detalle, acciones de abrir y copiar URL, y diálogo **Importar marcadores** con logo propio, arrastre manual, cierre con `Escape` y resumen de la importación.
- **Almacenamiento (`vault/store.py`)**: instantánea por fuente dentro de la base SQLite en memoria, cifrada al guardar.
- **Sincronización (`vault/sync.py`)**: sin cambios de protocolo; el vault completo, con los marcadores, se sube como `vault.bin` y la nube sigue siendo solo crear/actualizar.
- **Pruebas**:
  - `tests/test_bookmarks.py`: detección y lectura de Chromium y Firefox.
  - `tests/test_bookmark_store.py`: importación, búsqueda, actualización por instantánea, independencia entre fuentes, GUID de respaldo, persistencia cifrada y ausencia de texto plano en `vault.bin`.
  - `tests/test_sync.py` (`BookmarkCloudSyncTests`): los marcadores viajan cifrados dentro de `vault.bin` por WebDAV, la segunda importación actualiza la copia remota y no se usa `DELETE`.

---

Desarrollado por: hcastro
Revisado por: Sistema automático
