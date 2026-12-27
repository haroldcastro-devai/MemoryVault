# Seguridad de MemoryVault

## Modelo de amenazas

MemoryVault protege los datos en reposo (disco local, copias de seguridad y archivos subidos a la nube) frente a quien pueda leer esos archivos sin conocer la contraseña maestra. No pretende proteger contra un atacante con control del equipo mientras la app está desbloqueada.

| Escenario | Protección |
|---|---|
| Robo o lectura de `vault.bin` o de una copia en `backups/` | Cifrado AES-256-GCM; sin la contraseña maestra no se obtiene el contenido (registros ni marcadores) |
| Lectura de los archivos en la nube (Google Drive, OneDrive, WebDAV o el proveedor) | Solo viaja el `vault.bin` cifrado; los secretos de acceso van aparte con DPAPI |
| Alteración de la cabecera o del archivo cifrado | El tag GCM y el AAD (`MVLT1\0`) hacen fallar el descifrado |
| Acceso a la configuración de sincronización | Tokens y contraseñas cifrados con DPAPI del usuario de Windows |
| Lectura de marcadores de navegadores | Solo se leen marcadores en modo solo lectura; no se tocan contraseñas, cookies, historial ni caché |
| Proceso abierto con el vault desbloqueado | **Fuera de alcance**: la base está en memoria y puede volcarse |
| Contraseña maestra débil o comprometida | **Fuera de alcance**: la seguridad depende de su fortaleza |
| Archivos antiguos en texto plano (`.db`, `.sql`, `.db-shm`, `.db-wal`) | Deben moverse o eliminarse; la app no los protege |

## Cifrado del vault

- **KDF**: Scrypt con `N=2^15` (32768), `r=8`, `p=1`, longitud de clave 32 bytes y salt aleatorio de 16 bytes por vault (`os.urandom`).
- **Cifrado**: AES-256-GCM con nonce aleatorio de 12 bytes por guardado. El texto asociado (AAD) es la cabecera mágica `MVLT1\0`.
- **Formato**: `MAGIC (6) || SALT (16) || NONCE (12) || CIPHERTEXT+TAG`.
- **Integridad**: cualquier modificación del archivo o de la cabecera provoca `InvalidTag` → «Contraseña incorrecta o archivo dañado».
- **Base de datos**: SQLite se mantiene en memoria (`sqlite3.Connection.serialize()` / `deserialize()`); en disco solo se escribe el blob cifrado, mediante archivo temporal + reemplazo atómico. Los registros y los marcadores comparten esa misma base.
- **Contraseña**: mínimo 8 caracteres; no se almacena ni se deriva nada reversible de ella más allá de la clave de sesión en memoria.

### Limitaciones conocidas del cifrado

- Si se pierde la contraseña maestra, **no hay recuperación posible**: ni la app ni las copias en la nube pueden descifrarse.
- Python no borra necesariamente la clave ni el texto plano de la memoria del proceso; un volcado de memoria con la app abierta puede exponer los datos.
- La app no bloquea automáticamente por inactividad; si cierras sesión o cierras la app, el vault vuelve a quedar cifrado en disco.
- Para la contraseña de un registro, el botón **Copiar** la deja en el portapapeles de Windows, que es visible para otras aplicaciones. Lo mismo ocurre con **Copiar URL** en marcadores.

## Marcadores de navegadores

- La importación lee únicamente marcadores (título, URL, carpeta, fecha de alta y GUID) de los perfiles detectados. No accede a contraseñas guardadas, cookies, historial ni caché.
- **Chromium y derivados**: se lee el archivo `Bookmarks` en modo solo lectura; el archivo del navegador no se modifica.
- **Firefox**: se copia `places.sqlite` (y, si existen, `-wal` y `-shm`) a un directorio temporal para no bloquear ni tocar la base del navegador. El directorio temporal se elimina al terminar la lectura.
- Los marcadores importados se guardan en la base SQLite en memoria y se cifran dentro de `vault.bin` igual que los registros. Antes de mostrar la lista, la app valida que una URL solo se abra si usa `http` o `https`.
- Reimportar una fuente retira del vault local los marcadores que ya no existen en esa fuente, pero no borra nada en la nube: las copias anteriores siguen protegidas en `backups/` y la nube solo recibe crear/actualizar.

## Secretos de sincronización

- Los tokens de actualización (Google/Microsoft) y la contraseña de WebDAV se guardan en `sync_config.json`, junto al vault, con el prefijo `dpapi:v1:` y el blob de `CryptProtectData` en base64.
- DPAPI cifra con la identidad del usuario de Windows actual; otro usuario del equipo no puede descifrarlos. No se usa entropía adicional.
- `client_id`, `client_secret` y `refresh_token` de Google se solicitan al registrar una app OAuth propia; no hay credenciales embebidas en el código.
- Los secretos de nube **no** forman parte del vault ni se suben a la nube.

## Qué ve el proveedor de nube

- El contenido de `vault.bin` y de las copias: bytes cifrados, indescifrables sin la contraseña maestra. Esto incluye tanto los registros como los marcadores.
- Metadatos: nombres de archivo (`vault.bin`, `vault_AAAAMMDD_HHMMSS.bin`), tamaño, fechas, estructura de carpetas (`MemoryVault/`, `MemoryVault/backups/`) y la cuenta utilizada.
- En Google Drive y OneDrive, el proveedor ve la identidad de la cuenta que autorizó la app.

## Reglas de sincronización que evitan pérdida de datos

- **No existe borrado remoto**: los proveedores no implementan `DELETE`; solo crear, actualizar, consultar y descargar.
- **Las copias nunca se sobrescriben**: `upload_backup()` comprueba si el nombre existe antes de subir y las copias locales se crean con modo exclusivo (`open(..., "xb")`).
- **Copia previa en cada acceso**: antes de mostrar la ventana principal se guarda una copia local cifrada del vault tal como estaba antes de entrar; si la nube está activa, también se sube.
- **Preservación de una versión remota distinta**: si al sincronizar un acceso el `vault.bin` de la nube difiere del local, primero se guarda como copia nueva en `backups/`.
- **Fallos no destructivos**: si la nube falla, el guardado local ya se completó y los accesos pendientes se reintentan después.

## Prácticas recomendadas

- Usa una contraseña maestra larga y única (frase de contraseña) y no la reutilices.
- Activa 2FA en la cuenta de Google/Microsoft y usa contraseña de aplicación en WebDAV.
- No subas `vault.bin`, `sync_config.json`, `backups/` ni bases de datos al repositorio: ya están en `.gitignore`.
- Elimina o mueve las copias antiguas en texto plano (`.db`, `.sql`, `.db-shm`, `.db-wal`) cuando confirmes que el vault cifrado funciona.
- Para restaurar, hazlo con la app cerrada y conservando el archivo actual: copia una copia de `backups/` como `vault.bin` y ábrela con la contraseña maestra que corresponda a esa copia.

## Reportar vulnerabilidades

No abras un issue público con detalles explotables. Sigue la [política de seguridad](../SECURITY.md).

---

Desarrollado por: hcastro
Revisado por: Sistema automático
