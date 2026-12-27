"""Detección de navegadores instalados y lectura (solo lectura) de sus marcadores.

- Chromium y derivados (Chrome, Edge, Brave, Chromium, Vivaldi, Yandex, Opera): archivo
  `Bookmarks` en formato JSON dentro de cada perfil.
- Firefox: base `places.sqlite` (se copia a un directorio temporal para no bloquear ni
  tocar la base del navegador; nunca se escribe en los archivos del navegador).
"""

from __future__ import annotations

import configparser
import json
import os
import re
import shutil
import sqlite3
import tempfile
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path


class BookmarkReadError(Exception):
    """No se pudieron leer los marcadores de un navegador."""


@dataclass
class BrowserSource:
    key: str
    browser: str
    profile: str
    kind: str  # "chromium" | "firefox"
    path: Path


CHROMIUM_BROWSERS: tuple[tuple[str, str, str, tuple[str, ...]], ...] = (
    ("chrome", "Google Chrome", "LOCALAPPDATA", ("Google", "Chrome", "User Data")),
    ("edge", "Microsoft Edge", "LOCALAPPDATA", ("Microsoft", "Edge", "User Data")),
    ("brave", "Brave", "LOCALAPPDATA", ("BraveSoftware", "Brave-Browser", "User Data")),
    ("chromium", "Chromium", "LOCALAPPDATA", ("Chromium", "User Data")),
    ("vivaldi", "Vivaldi", "LOCALAPPDATA", ("Vivaldi", "User Data")),
    ("yandex", "Yandex Browser", "LOCALAPPDATA", ("Yandex", "YandexBrowser", "User Data")),
    ("opera", "Opera", "APPDATA", ("Opera Software", "Opera Stable")),
    ("opera_gx", "Opera GX", "APPDATA", ("Opera Software", "Opera GX Stable")),
)

CHROMIUM_ROOT_NAMES = {
    "bookmark_bar": "Barra de marcadores",
    "other": "Otros marcadores",
    "synced": "Marcadores móviles",
    "mobile": "Marcadores móviles",
}

FIREFOX_ROOT_NAMES = {
    1: "",  # raíz interna
    2: "Menú de marcadores",
    3: "Barra de herramientas de marcadores",
    4: "Etiquetas",
    5: "Otros marcadores",
    6: "Marcadores móviles",
}
FIREFOX_TAGS_ID = 4


def _chromium_profile_display(dir_name: str, single_root: bool) -> str:
    if single_root:
        return "Principal"
    if dir_name == "Default":
        return "Principal"
    match = re.fullmatch(r"Profile (\d+)", dir_name)
    if match:
        return f"Perfil {match.group(1)}"
    return dir_name


def _parse_firefox_profiles(root: Path) -> list[tuple[Path, str]]:
    """Devuelve (directorio_del_perfil, nombre_visible) según profiles.ini y la carpeta Profiles."""
    found: list[tuple[Path, str]] = []
    seen: set[str] = set()
    ini = root / "profiles.ini"
    if ini.is_file():
        try:
            parser = configparser.ConfigParser(interpolation=None)
            parser.read(ini, encoding="utf-8")
            for section in parser.sections():
                if not section.startswith("Profile"):
                    continue
                raw_path = parser.get(section, "Path", fallback="").strip()
                name = parser.get(section, "Name", fallback="").strip()
                if not raw_path:
                    continue
                is_relative = parser.get(section, "IsRelative", fallback="1").strip().lower() in ("1", "true", "yes")
                prof_dir = (root / raw_path) if is_relative else Path(raw_path)
                try:
                    if not prof_dir.is_dir():
                        continue
                    resolved = str(prof_dir.resolve())
                except OSError:
                    continue
                if resolved in seen:
                    continue
                seen.add(resolved)
                found.append((prof_dir, name or prof_dir.name))
        except (configparser.Error, OSError, UnicodeError):
            pass
    profiles_dir = root / "Profiles"
    if profiles_dir.is_dir():
        try:
            for prof_dir in sorted(profiles_dir.iterdir(), key=lambda p: p.name.lower()):
                if not prof_dir.is_dir():
                    continue
                try:
                    resolved = str(prof_dir.resolve())
                except OSError:
                    continue
                if resolved in seen:
                    continue
                seen.add(resolved)
                found.append((prof_dir, prof_dir.name))
        except OSError:
            pass
    return [(p, name) for p, name in found if (p / "places.sqlite").is_file()]


def detect_sources(environ: dict[str, str] | None = None) -> list[BrowserSource]:
    """Lista los navegadores con marcadores detectados en el sistema (perfil por perfil)."""
    env = dict(os.environ if environ is None else environ)
    sources: list[BrowserSource] = []

    for browser_id, label, env_key, parts in CHROMIUM_BROWSERS:
        base = env.get(env_key)
        if not base:
            continue
        user_data = Path(base).joinpath(*parts)
        if not user_data.is_dir():
            continue
        profiles: list[tuple[str, Path, str]] = []  # (dir_name, Bookmarks path, display)
        direct = user_data / "Bookmarks"
        if direct.is_file():
            profiles.append((user_data.name, direct, "Principal"))
        else:
            try:
                children = sorted(user_data.iterdir(), key=lambda p: p.name.lower())
            except OSError:
                children = []
            for child in children:
                bookmark_file = child / "Bookmarks"
                if child.is_dir() and bookmark_file.is_file():
                    profiles.append(
                        (child.name, bookmark_file, _chromium_profile_display(child.name, False))
                    )
            profiles.sort(
                key=lambda t: (
                    0 if t[0] == "Default" else 1 if t[0].startswith("Profile ") else 2,
                    t[0].lower(),
                )
            )
        for dir_name, bookmark_file, display in profiles:
            sources.append(
                BrowserSource(
                    key=f"chromium:{browser_id}:{dir_name}",
                    browser=label,
                    profile=display,
                    kind="chromium",
                    path=bookmark_file,
                )
            )

    ff_base = env.get("APPDATA")
    if ff_base:
        ff_root = Path(ff_base) / "Mozilla" / "Firefox"
        if ff_root.is_dir():
            for prof_dir, display in _parse_firefox_profiles(ff_root):
                sources.append(
                    BrowserSource(
                        key=f"firefox:{prof_dir.name}",
                        browser="Mozilla Firefox",
                        profile=display,
                        kind="firefox",
                        path=prof_dir / "places.sqlite",
                    )
                )
    return sources


def _chrome_time_to_text(value) -> str:
    try:
        micros = int(value)
    except (TypeError, ValueError):
        return ""
    if micros <= 0:
        return ""
    try:
        dt = datetime(1601, 1, 1, tzinfo=timezone.utc) + timedelta(microseconds=micros)
    except (OverflowError, ValueError):
        return ""
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def _firefox_time_to_text(value) -> str:
    try:
        micros = int(value)
    except (TypeError, ValueError):
        return ""
    if micros <= 0:
        return ""
    try:
        dt = datetime.fromtimestamp(micros / 1_000_000, tz=timezone.utc)
    except (OverflowError, OSError, ValueError):
        return ""
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def _walk_chromium(node, folder: str, items: list[dict]) -> None:
    if not isinstance(node, dict):
        return
    children = node.get("children")
    if not isinstance(children, list):
        return
    for child in children:
        if not isinstance(child, dict):
            continue
        ctype = child.get("type")
        name = str(child.get("name") or "").strip()
        if ctype == "folder" or (ctype is None and isinstance(child.get("children"), list)):
            sub = f"{folder} / {name}" if (folder and name) else (folder or name or "Carpeta")
            _walk_chromium(child, sub, items)
        elif ctype == "url":
            url = str(child.get("url") or "").strip()
            if not url:
                continue
            items.append(
                {
                    "guid": str(child.get("guid") or "").strip(),
                    "title": name or url,
                    "url": url,
                    "folder": folder,
                    "date_added": _chrome_time_to_text(child.get("date_added")),
                }
            )


def read_chromium_bookmarks(path: Path) -> list[dict]:
    path = Path(path)
    try:
        raw = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        raise BookmarkReadError(f"No se pudo leer el archivo de marcadores: {exc}") from exc
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise BookmarkReadError("El archivo de marcadores no es JSON válido.") from exc
    if not isinstance(data, dict):
        raise BookmarkReadError("Formato de marcadores no reconocido.")
    roots = data.get("roots")
    items: list[dict] = []
    if isinstance(roots, dict):
        known = [k for k in CHROMIUM_ROOT_NAMES if isinstance(roots.get(k), dict)]
        extra = [k for k in roots if k not in CHROMIUM_ROOT_NAMES and isinstance(roots[k], dict)]
        for root_key in known + extra:
            root_name = CHROMIUM_ROOT_NAMES.get(root_key, str(root_key))
            _walk_chromium(roots.get(root_key), root_name, items)
    return items


def _firefox_folder_path(nodes: dict[int, tuple[int, str, int]], parent_id: int) -> str | None:
    """Ruta legible subiendo por los padres; None si el marcador está dentro de Etiquetas."""
    parts: list[str] = []
    seen: set[int] = set()
    current = parent_id
    while current and current not in seen:
        seen.add(current)
        node = nodes.get(current)
        if node is None:
            break
        parent, title, _node_type = node
        if current == FIREFOX_TAGS_ID:
            return None
        if current in FIREFOX_ROOT_NAMES:
            title = FIREFOX_ROOT_NAMES[current]
        if title:
            parts.append(title)
        current = parent
    parts.reverse()
    return " / ".join(parts)


def read_firefox_bookmarks(places_path: Path) -> list[dict]:
    places_path = Path(places_path)
    if not places_path.is_file():
        raise BookmarkReadError(f"No existe la base de marcadores de Firefox: {places_path}")
    with tempfile.TemporaryDirectory(prefix="mv_ff_") as tmp:
        tmp_dir = Path(tmp)
        dest = tmp_dir / "places.sqlite"
        try:
            shutil.copy2(places_path, dest)
            for suffix in ("-wal", "-shm"):
                side = Path(str(places_path) + suffix)
                if side.exists():
                    try:
                        shutil.copy2(side, Path(str(dest) + suffix))
                    except OSError:
                        pass
        except OSError as exc:
            raise BookmarkReadError(f"No se pudo copiar places.sqlite: {exc}") from exc
        conn = None
        try:
            conn = sqlite3.connect(str(dest))
            conn.row_factory = sqlite3.Row
            node_rows = conn.execute("SELECT id, parent, title, type FROM moz_bookmarks").fetchall()
            nodes: dict[int, tuple[int, str, int]] = {}
            for row in node_rows:
                try:
                    nodes[int(row["id"])] = (
                        int(row["parent"] or 0),
                        str(row["title"] or "").strip(),
                        int(row["type"] or 0),
                    )
                except (TypeError, ValueError):
                    continue
            bookmark_rows = conn.execute(
                """
                SELECT b.guid AS guid, b.title AS btitle, b.parent AS parent,
                       b.position AS position, b.dateAdded AS date_added, p.url AS url
                FROM moz_bookmarks b
                JOIN moz_places p ON p.id = b.fk
                WHERE b.type = 1
                ORDER BY b.parent, b.position, b.id
                """
            ).fetchall()
        except sqlite3.Error as exc:
            raise BookmarkReadError(f"No se pudieron leer los marcadores de Firefox: {exc}") from exc
        finally:
            if conn is not None:
                conn.close()
        items: list[dict] = []
        for row in bookmark_rows:
            url = str(row["url"] or "").strip()
            if not url:
                continue
            try:
                parent_id = int(row["parent"] or 0)
            except (TypeError, ValueError):
                continue
            folder = _firefox_folder_path(nodes, parent_id)
            if folder is None:
                continue
            title = str(row["btitle"] or "").strip() or url
            items.append(
                {
                    "guid": str(row["guid"] or "").strip(),
                    "title": title,
                    "url": url,
                    "folder": folder,
                    "date_added": _firefox_time_to_text(row["date_added"]),
                }
            )
        return items


def read_source_bookmarks(source: BrowserSource) -> list[dict]:
    if source.kind == "chromium":
        return read_chromium_bookmarks(source.path)
    if source.kind == "firefox":
        return read_firefox_bookmarks(source.path)
    raise BookmarkReadError(f"Tipo de navegador no soportado: {source.kind}")


@dataclass
class ImportResult:
    """Resultado de importar una instantánea de marcadores al vault."""

    source: BrowserSource
    added: int
    updated: int
    removed: int

    @property
    def total(self) -> int:
        return self.added + self.updated


def import_source_into_vault(vault, source: BrowserSource) -> ImportResult:
    """Lee los marcadores de una fuente y los guarda en el vault.

    La lectura se hace primero completa para no modificar el vault si el archivo del
    navegador está dañado o no se puede leer. ``replace_bookmarks`` guarda el vault
    cifrado en disco; el llamador es responsable de avisar a ``SyncManager.notify_change``
    cuando corresponda para subir el vault actualizado a la nube.
    """
    items = read_source_bookmarks(source)
    added, updated, removed = vault.replace_bookmarks(
        source.key, source.browser, source.profile, items
    )
    return ImportResult(source=source, added=added, updated=updated, removed=removed)
