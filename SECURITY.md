# Política de seguridad

MemoryVault almacena credenciales y respalda la base cifrada en servicios de nube, por lo que los informes de seguridad se tratan con prioridad.

## Versiones soportadas

Solo recibe correcciones la rama `main` con las últimas mejoras aplicadas.

| Versión | Soporte |
|---|---|
| `main` (última) | Sí |
| Anterior | No |

## Cómo reportar una vulnerabilidad

- Usa **GitHub Security Advisories**: pestaña *Security* → *Report a vulnerability* del repositorio. El informe es privado entre tú y el mantenedor.
- No abras un issue público, una discusión ni un pull request con detalles explotables antes de que exista una corrección.
- Incluye, si es posible: versión o commit, pasos para reproducir, impacto, archivos afectados (`vault/crypto.py`, `vault/store.py`, `vault/sync.py`, `vault/app.py`, `vault/bookmarks.py`) y una prueba de concepto mínima sin datos reales.

## Alcance

Dentro del alcance:

- Debilidades del cifrado del vault (Scrypt, AES-256-GCM, formato `MVLT1\0`, manejo de la contraseña).
- Fugas de secretos de sincronización (tokens, contraseñas, DPAPI) o de datos del vault a la nube, registros o archivos temporales.
- Escritura o borrado no intencional de archivos del navegador o de la nube (debe ser siempre crear/actualizar y solo lectura en navegadores).
- Acceso a archivos del navegador más allá de los marcadores (contraseñas, cookies, historial o caché) o apertura de URLs con esquemas distintos de `http`/`https` desde la interfaz.
- Ejecución de código, inyección o corrupción de datos a través de marcadores, respuestas HTTP o configuración.

Fuera del alcance:

- Un atacante con control del equipo mientras la app está desbloqueada o un volcado de memoria del proceso.
- Contraseñas maestras débiles o comprometidas por el usuario.
- Compromiso de la cuenta de Google, Microsoft o WebDAV del usuario.
- Archivos antiguos en texto plano (`.db`, `.sql`, `.db-shm`, `.db-wal`); se recomienda moverlos o eliminarlos.

## Manejo de secretos en el repositorio

El repositorio no contiene credenciales reales. No publiques en issues, PRs ni capturas: `vault.bin`, copias en `backups/`, `sync_config.json`, tokens OAuth, contraseñas maestras ni datos personales de registros o marcadores.

Más detalles del modelo de protección en [docs/SEGURIDAD.md](docs/SEGURIDAD.md).

---

Desarrollado por: hcastro
Revisado por: Sistema automático
