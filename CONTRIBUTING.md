# Contribución

Gracias por querer mejorar MemoryVault. El proyecto es una app de escritorio Windows en Python (Tkinter) con pruebas unitarias en `unittest`.

## Entorno de desarrollo

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python main.py
```

## Pruebas

Antes de abrir un pull request, ejecuta toda la suite:

```powershell
python -m unittest discover -s tests -v
```

o:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\test.ps1
```

- Las pruebas no deben depender de credenciales reales, de internet ni de los archivos reales del usuario.
- Los datos de prueba se crean en directorios temporales.
- Si añades un módulo o comportamiento nuevo, añade o ajusta pruebas en `tests/`.

## Estilo de código

- Python 3.11+ con `from __future__ import annotations`.
- Biblioteca estándar + `cryptography`; no añadas dependencias nuevas sin justificarlo en el PR.
- La interfaz y los mensajes al usuario están en español.
- Respeta el estilo existente: 4 espacios, líneas claras, nombres descriptivos en inglés para APIs internas y textos de UI en español.
- No reescribas archivos completos si el cambio es puntual.
- En documentos y código, mantén la autoría indicada por el proyecto.

## Qué no subir nunca

- `vault.bin`, copias en `backups/`, `sync_config.json` ni bases de datos (`.db`, `.sql`).
- Tokens, contraseñas, secretos OAuth, capturas con datos reales ni rutas personales con contenido.
- Artefactos de compilación (`build/`, `dist/`, `*.exe`).

Todo ello ya está cubierto por `.gitignore`; si detectas un hueco, avísalo en el PR.

## Ramas y commits

- Ramas cortas y con prefijo: `feat/…`, `fix/…`, `docs/…`, `chore/…`.
- Un PR por cambio lógico y revisable.
- Mensajes de commit en formato convencional abreviado en español (`feat:`, `fix:`, `docs:`, `chore:`, `ci:`).
- Evita mezclar refactorizaciones grandes con cambios funcionales.

## Pull requests

Abre un PR por cambio lógico y cuenta con tus palabras qué problema resuelve y cómo lo probaste. No hace falta que el texto sea formal; con que se entienda el cambio es suficiente.

El mantenedor revisa y hace los merges manualmente, uno a uno, así que deja el PR abierto cuando termines.

## Seguridad

Si encuentras una vulnerabilidad, **no** abras un issue público ni un PR con detalles explotables: sigue [SECURITY.md](SECURITY.md).

---

Desarrollado por: hcastro
Revisado por: Sistema automático
