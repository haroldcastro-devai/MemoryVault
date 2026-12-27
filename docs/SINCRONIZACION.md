# Sincronización en la nube

MemoryVault puede respaldar el vault cifrado en **Google Drive**, **Microsoft OneDrive** o **WebDAV** (Nextcloud, ownCloud u otro servidor compatible). La sincronización se configura desde el botón **Sincronización** de la ventana principal.

Todo lo que viaja a la nube es el archivo `vault.bin` cifrado (AES-256-GCM + Scrypt). Los tokens y contraseñas de acceso se guardan aparte, protegidos con Windows DPAPI. Los marcadores de navegador también viajan dentro de `vault.bin`, por lo que se sincronizan sin archivos ni canales adicionales.

## Comportamiento

| Momento | Acción |
|---|---|
| Iniciar sesión o crear el vault | Copia local en `backups\vault_AAAAMMDD_HHMMSS.bin` (nunca se sobrescribe) y, si la nube está activa, subida a `MemoryVault/backups/` y actualización de `MemoryVault/vault.bin` |
| Guardar, editar o eliminar registros | Subida de `MemoryVault/vault.bin` en segundo plano |
| Importar o reimportar marcadores | Subida de `MemoryVault/vault.bin` en segundo plano, con los marcadores cifrados dentro del vault |
| Guardar la configuración de nube | Subida de la última copia local y del vault actual |
| Cerrar la app | Intento final de subida con espera máxima de 5 s |
| Fallo de red o del proveedor | El guardado local sigue siendo válido; la barra muestra el error y se reintenta en el siguiente cambio, acceso o cierre |

Reglas:

- La app **solo crea o actualiza**; no existe ninguna operación para borrar archivos en la nube.
- Las copias de `backups/` nunca se sobrescriben: si el nombre ya existe, no se sube de nuevo.
- Si antes de actualizar `vault.bin` la versión remota es distinta de la local, se preserva primero como copia nueva en `backups/`.
- El nombre de la carpeta remota es configurable (por defecto `MemoryVault`) y debe ser un nombre simple, sin `/ \ : * ? " < > |` ni empezar por punto.

## Estructura remota

```text
<nube>
└─ MemoryVault/                 (nombre configurable)
   ├─ vault.bin                 (última versión cifrada; crear/actualizar)
   └─ backups/
      ├─ vault_20261224_211826.bin
      ├─ vault_20261225_090000.bin
      └─ vault_remoto_20261225_101500_a1b2c3.bin   (versión remota divergente preservada)
```

En local, junto al `vault.bin`:

```text
<carpeta del vault>\
├─ vault.bin
├─ sync_config.json     (configuración; secretos cifrados con DPAPI)
└─ backups\
   └─ vault_AAAAMMDD_HHMMSS.bin
```

La ubicación local se resuelve automáticamente. Si no hay una ruta de trabajo previa, el vault se crea en `%LOCALAPPDATA%\MemoryVault\vault.bin`. Para usar otra carpeta, define `MEMORYVAULT_HOME` antes de iniciar la aplicación; `sync_config.json` y `backups/` se guardan junto al `vault.bin`.

## Configuración en la app

1. Abre MemoryVault e inicia sesión.
2. Pulsa **Sincronización** en la barra superior.
3. Activa **Sincronización: ON**.
4. Elige proveedor, escribe la carpeta y completa sus datos.
5. Pulsa **Conectar** (en Google/Microsoft) o **Probar conexión**; luego **Guardar**.

Estados que se muestran en la barra superior: `Nube: desactivada`, `Nube: pendiente`, `Nube: sincronizando…`, `Nube: al día HH:MM` o `Nube: error — detalle`.

## Google Drive

Google exige que cada usuario registre su propia app OAuth; no hay credenciales embebidas en el ejecutable.

1. Abre la consola de Google Cloud (`https://console.cloud.google.com/apis/credentials`) con el mismo enlace que ofrece el diálogo.
2. Habilita **Google Drive API** en el proyecto.
3. En **Pantalla de consentimiento OAuth**, configura la app (tipo *Externo* y tu usuario como usuario de prueba si queda en estado *Testing*).
4. Crea una credencial **ID de cliente OAuth** de tipo **App de escritorio**.
5. Pega en MemoryVault el **ID de cliente** y el **secreto del cliente**, pulsa **Conectar con Google** y autoriza en el navegador.
6. Pulsa **Guardar**.

Detalles:

- Se usa el alcance `https://www.googleapis.com/auth/drive.file`, que solo da acceso a los archivos y carpetas creados por la propia app.
- El flujo usa PKCE y redirección loopback (`http://127.0.0.1:<puerto aleatorio>`), sin servidor intermedio.
- La subida usa `POST` al crear y `PATCH` al actualizar (`/upload/drive/v3/files/{id}?uploadType=multipart`).
- Si la app OAuth queda en estado *Testing*, Google caduca el refresh token a los ~7 días y hay que volver a conectar. Para uso permanente, publícala o vuelve a conectar cuando caduque.
- Si recibes un error `HTTP 404` al subir, asegúrate de usar una versión de MemoryVault con la corrección de `PATCH` (las versiones anteriores usaban `POST` al actualizar).

## Microsoft OneDrive

Microsoft Entra ID también requiere una app registrada por el usuario:

1. Abre el portal de registro de apps (`https://portal.azure.com/#view/Microsoft_AAD_RegisteredApps/ApplicationsListBlade`) desde el botón del diálogo.
2. **Nuevo registro**: elige las cuentas admitidas (personales y/o de trabajo) y registra la app.
3. En **Autenticación**, activa **Permitir flujos de cliente público**.
4. Copia el **ID de aplicación (cliente)** y pégalo en MemoryVault.
5. Inquilino: `common` (personal y trabajo), `consumers` (solo personal) o el ID de tu inquilino.
6. Pulsa **Conectar con Microsoft**: se pide un código de dispositivo; ábrelo en la página de Microsoft, ingresa el código (se copia automáticamente al portapapeles) y autoriza.
7. Pulsa **Guardar**.

Detalles:

- Se usa Microsoft Graph (`/me/drive/...`) con permisos `Files.ReadWrite offline_access`.
- El flujo es de código de dispositivo (cliente público), sin `client_secret`.
- El guardado de `vault.bin` usa `PUT` sobre `:/content`; las copias se suben solo si no existen.

## WebDAV (Nextcloud, ownCloud, otros)

No requiere registrar ninguna app:

- **URL raíz WebDAV**: por ejemplo `https://nube.ejemplo.com/remote.php/dav/files/usuario/` (Nextcloud) o la equivalente de ownCloud.
- **Usuario** y **contraseña o contraseña de aplicación** (recomendado usar contraseña de aplicación).
- La app crea con `MKCOL` las carpetas `MemoryVault/` y `MemoryVault/backups/` dentro de esa URL raíz (si ya existen, el servidor devuelve `405` y se continúa).
- Antes de crear una copia comprueba su existencia con `HEAD` (o `PROPFIND Depth: 0` si el servidor no soporta `HEAD`).

## Restaurar una copia

La app todavía no tiene botón de restauración. El procedimiento manual es:

1. Cierra MemoryVault.
2. Conserva el `vault.bin` actual (renómbralo, no lo borres).
3. Copia la copia elegida (de `backups/` local o de `MemoryVault/backups/` en la nube) como `vault.bin` en la carpeta del vault (por ejemplo, `%LOCALAPPDATA%\MemoryVault\`).
4. Abre MemoryVault con la contraseña maestra que correspondía a esa copia.

## Notas de seguridad

- A la nube solo viaja el contenido cifrado; el proveedor ve metadatos (nombres, tamaños, fechas).
- `sync_config.json` guarda tokens y contraseñas con `DPAPI` (`dpapi:v1:`); no lo compartas ni lo subas al repositorio.
- La app nunca borra archivos remotos ni sobrescribe copias.
- Los marcadores no tienen un archivo remoto propio: quedan cifrados dentro de `vault.bin` y siguen las mismas reglas de copia y sincronización.

---

Desarrollado por: hcastro
Revisado por: Sistema automático
