"""SQLite en memoria + persistencia cifrada. Un solo usuario. Sin .db en disco."""

from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from .crypto import DerivedKey, VaultCryptoError, decrypt_blob, derive_key, encrypt_blob

SCHEMA = """
PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS owner (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    username TEXT NOT NULL UNIQUE,
    display_name TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS records (
    id INTEGER PRIMARY KEY,
    title TEXT NOT NULL,
    username TEXT DEFAULT '',
    url TEXT DEFAULT '',
    password TEXT DEFAULT '',
    notes TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_records_title ON records(title COLLATE NOCASE);
CREATE INDEX IF NOT EXISTS idx_records_updated_at ON records(updated_at DESC);
CREATE TABLE IF NOT EXISTS bookmarks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT NOT NULL,
    browser TEXT NOT NULL,
    profile TEXT NOT NULL DEFAULT '',
    guid TEXT NOT NULL,
    folder TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL,
    url TEXT NOT NULL,
    position INTEGER NOT NULL DEFAULT 0,
    date_added TEXT NOT NULL DEFAULT '',
    imported_at TEXT NOT NULL,
    UNIQUE(source, guid)
);
CREATE INDEX IF NOT EXISTS idx_bookmarks_title ON bookmarks(title COLLATE NOCASE);
CREATE INDEX IF NOT EXISTS idx_bookmarks_source ON bookmarks(source);
CREATE TABLE IF NOT EXISTS bookmark_sources (
    source TEXT PRIMARY KEY,
    browser TEXT NOT NULL,
    profile TEXT NOT NULL DEFAULT '',
    imported_at TEXT NOT NULL,
    count INTEGER NOT NULL DEFAULT 0
);
"""


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def default_vault_path() -> Path:
    """Devuelve la ruta del vault sin rutas fijas de usuario.

    Prioridad:
    1. Carpeta indicada en ``MEMORYVAULT_HOME`` (se crea si no existe).
    2. Un ``vault.bin`` existente junto a la aplicación o en ``%LOCALAPPDATA%\\MemoryVault``.
    3. Se crea en ``%LOCALAPPDATA%\\MemoryVault\\vault.bin``.
    """
    if getattr(sys, "frozen", False):
        base = Path(sys.executable).resolve().parent
    else:
        base = Path(__file__).resolve().parents[1]
    local = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "MemoryVault"
    env_home = os.environ.get("MEMORYVAULT_HOME", "").strip()
    if env_home:
        home = Path(env_home).expanduser()
        try:
            home.mkdir(parents=True, exist_ok=True)
            return home / "vault.bin"
        except OSError:
            pass
    for path in (base / "vault.bin", local / "vault.bin"):
        if path.exists():
            return path
    local.mkdir(parents=True, exist_ok=True)
    return local / "vault.bin"


def lock_file_acl(path: Path) -> None:
    """Quita herencia y deja solo al usuario actual (Windows)."""
    if os.name != "nt" or not path.exists():
        return
    tmp = Path(tempfile.gettempdir()).resolve()
    try:
        if tmp in path.resolve().parents:
            return
    except OSError:
        return
    user = os.environ.get("USERNAME", "")
    if not user:
        return
    flags = subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0
    subprocess.run(
        ["icacls", str(path), "/inheritance:r"],
        check=False,
        capture_output=True,
        creationflags=flags,
    )
    subprocess.run(
        ["icacls", str(path), "/grant:r", f"{user}:(M)"],
        check=False,
        capture_output=True,
        creationflags=flags,
    )


@dataclass
class Record:
    id: int | None
    title: str
    username: str = ""
    url: str = ""
    password: str = ""
    notes: str = ""
    created_at: str = ""
    updated_at: str = ""


@dataclass
class Bookmark:
    id: int | None
    source: str
    browser: str
    profile: str
    guid: str
    folder: str
    title: str
    url: str
    position: int = 0
    date_added: str = ""
    imported_at: str = ""


def bookmark_fallback_guid(item: dict) -> str:
    """Identificador estable para navegadores sin GUID (o con GUID vacío)."""
    import hashlib

    raw = "\x1f".join(
        [
            str(item.get("url") or ""),
            str(item.get("folder") or ""),
            str(item.get("title") or ""),
            str(item.get("date_added") or ""),
        ]
    )
    return "h_" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:24]


class Vault:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or default_vault_path()
        self.conn: sqlite3.Connection | None = None
        self._derived: DerivedKey | None = None

    @property
    def exists(self) -> bool:
        return self.path.exists() and self.path.stat().st_size > 0

    def _require(self) -> sqlite3.Connection:
        if self.conn is None:
            raise VaultCryptoError("El vault no está abierto.")
        return self.conn

    def create(self, username: str, display_name: str, password: str) -> None:
        if self.exists:
            raise VaultCryptoError("Ya existe un vault. Solo se permite un usuario.")
        username = username.strip()
        display_name = display_name.strip() or username
        if not username:
            raise VaultCryptoError("El usuario es obligatorio.")
        if len(password) < 8:
            raise VaultCryptoError("La contraseña debe tener al menos 8 caracteres.")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self.conn.execute(
            "INSERT INTO owner (id, username, display_name, created_at) VALUES (1, ?, ?, ?)",
            (username, display_name, utc_now()),
        )
        self.conn.commit()
        self._derived = derive_key(password)
        self.save()

    def unlock(self, password: str) -> None:
        blob = self.path.read_bytes()
        plaintext, derived = decrypt_blob(blob, password)
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.conn.deserialize(plaintext)
        self.conn.executescript(SCHEMA)
        self._derived = derived
        owners = self.conn.execute("SELECT COUNT(*) FROM owner").fetchone()[0]
        if owners != 1:
            raise VaultCryptoError("El vault no tiene un único usuario.")

    def save(self) -> None:
        conn = self._require()
        if self._derived is None:
            raise VaultCryptoError("No hay clave de cifrado.")
        conn.commit()
        payload = conn.serialize()
        blob = encrypt_blob(payload, self._derived.key, self._derived.salt)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix="vault_", suffix=".tmp", dir=str(self.path.parent))
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(blob)
                handle.flush()
                os.fsync(handle.fileno())
            try:
                os.replace(tmp_name, self.path)
            except PermissionError:
                self.path.write_bytes(Path(tmp_name).read_bytes())
                os.remove(tmp_name)
        except Exception:
            if os.path.exists(tmp_name):
                try:
                    os.remove(tmp_name)
                except OSError:
                    pass
            raise
        lock_file_acl(self.path)

    def close(self) -> None:
        if self.conn is not None:
            try:
                self.save()
            finally:
                self.conn.close()
                self.conn = None
                self._derived = None

    def owner(self) -> dict:
        row = self._require().execute(
            "SELECT username, display_name, created_at FROM owner WHERE id = 1"
        ).fetchone()
        return dict(row) if row else {}

    def search(self, query: str = "") -> list[Record]:
        q = f"%{query.strip()}%" if query.strip() else "%"
        rows = self._require().execute(
            """
            SELECT id, title, username, url, password, notes, created_at, updated_at
            FROM records
            WHERE title LIKE ? COLLATE NOCASE
               OR username LIKE ? COLLATE NOCASE
               OR url LIKE ? COLLATE NOCASE
               OR notes LIKE ? COLLATE NOCASE
            ORDER BY updated_at DESC, title COLLATE NOCASE
            """,
            (q, q, q, q),
        ).fetchall()
        return [Record(**dict(r)) for r in rows]

    def get(self, record_id: int) -> Record | None:
        row = self._require().execute(
            """
            SELECT id, title, username, url, password, notes, created_at, updated_at
            FROM records WHERE id = ?
            """,
            (record_id,),
        ).fetchone()
        return Record(**dict(row)) if row else None

    def upsert(self, record: Record) -> int:
        conn = self._require()
        now = utc_now()
        title = record.title.strip()
        if not title:
            raise VaultCryptoError("El título es obligatorio.")
        if record.id is None:
            cur = conn.execute(
                """
                INSERT INTO records (title, username, url, password, notes, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    title,
                    record.username.strip(),
                    record.url.strip(),
                    record.password,
                    record.notes,
                    now,
                    now,
                ),
            )
            conn.commit()
            self.save()
            return int(cur.lastrowid)
        conn.execute(
            """
            UPDATE records
            SET title = ?, username = ?, url = ?, password = ?, notes = ?, updated_at = ?
            WHERE id = ?
            """,
            (
                title,
                record.username.strip(),
                record.url.strip(),
                record.password,
                record.notes,
                now,
                record.id,
            ),
        )
        conn.commit()
        self.save()
        return record.id

    def delete(self, record_id: int) -> None:
        self._require().execute("DELETE FROM records WHERE id = ?", (record_id,))
        self._require().commit()
        self._require().execute("VACUUM")
        self.save()

    def delete_older_than(self, days: int) -> int:
        cutoff = datetime.now(timezone.utc).timestamp() - days * 86400
        cutoff_str = datetime.fromtimestamp(cutoff, timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        cur = self._require().execute(
            "DELETE FROM records WHERE updated_at < ?",
            (cutoff_str,),
        )
        deleted = cur.rowcount
        self._require().commit()
        if deleted:
            self._require().execute("VACUUM")
        self.save()
        return deleted

    def import_legacy_sqlite(self, source: Path) -> int:
        if not source.exists():
            raise VaultCryptoError(f"No existe {source}")
        src = sqlite3.connect(f"file:{source.as_posix()}?mode=ro", uri=True)
        src.row_factory = sqlite3.Row
        try:
            tables = {
                r[0]
                for r in src.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
            if "records" not in tables:
                raise VaultCryptoError("La base origen no tiene tabla records.")
            rows = src.execute(
                """
                SELECT title, username, url, password, notes, created_at, updated_at
                FROM records
                """
            ).fetchall()
        finally:
            src.close()
        conn = self._require()
        count = 0
        for row in rows:
            conn.execute(
                """
                INSERT INTO records (title, username, url, password, notes, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    row["title"] or "",
                    row["username"] or "",
                    row["url"] or "",
                    row["password"] or "",
                    row["notes"] or "",
                    row["created_at"] or utc_now(),
                    row["updated_at"] or utc_now(),
                ),
            )
            count += 1
        conn.commit()
        self.save()
        return count

    # ------------------------------------------------------------------
    # Marcadores importados de navegadores
    # ------------------------------------------------------------------

    def replace_bookmarks(self, source: str, browser: str, profile: str, items: list[dict]) -> tuple[int, int, int]:
        """Sustituye la instantánea de marcadores de una fuente (navegador + perfil).

        Devuelve (nuevos, actualizados, retirados). Solo afecta a los marcadores de esa
        fuente dentro del vault local; las copias en la nube siguen siendo crear/actualizar.
        """
        conn = self._require()
        now = utc_now()
        existing = {
            row["guid"]: int(row["id"])
            for row in conn.execute("SELECT id, guid FROM bookmarks WHERE source = ?", (source,))
        }
        added = updated = 0
        seen: set[str] = set()
        with conn:
            for pos, item in enumerate(items):
                url = str(item.get("url") or "").strip()
                if not url:
                    continue
                guid = str(item.get("guid") or "").strip() or bookmark_fallback_guid(item)
                if guid in seen:
                    guid = f"{guid}#{pos}"
                seen.add(guid)
                title = str(item.get("title") or "").strip() or url
                folder = str(item.get("folder") or "").strip()
                date_added = str(item.get("date_added") or "").strip()
                if guid in existing:
                    conn.execute(
                        """
                        UPDATE bookmarks
                        SET browser = ?, profile = ?, folder = ?, title = ?, url = ?,
                            position = ?, date_added = ?, imported_at = ?
                        WHERE source = ? AND guid = ?
                        """,
                        (browser, profile, folder, title, url, pos, date_added, now, source, guid),
                    )
                    updated += 1
                else:
                    conn.execute(
                        """
                        INSERT INTO bookmarks
                            (source, browser, profile, guid, folder, title, url, position, date_added, imported_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (source, browser, profile, guid, folder, title, url, pos, date_added, now),
                    )
                    added += 1
            stale = [guid for guid in existing if guid not in seen]
            for guid in stale:
                conn.execute("DELETE FROM bookmarks WHERE source = ? AND guid = ?", (source, guid))
            conn.execute(
                """
                INSERT INTO bookmark_sources (source, browser, profile, imported_at, count)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(source) DO UPDATE SET
                    browser = excluded.browser,
                    profile = excluded.profile,
                    imported_at = excluded.imported_at,
                    count = excluded.count
                """,
                (source, browser, profile, now, added + updated),
            )
        self.save()
        return added, updated, len(stale)

    def bookmarks(self, query: str = "", source: str | None = None) -> list[Bookmark]:
        q = f"%{query.strip()}%" if query.strip() else "%"
        params: list[object] = [q, q, q, q]
        sql = (
            "SELECT id, source, browser, profile, guid, folder, title, url, position, date_added, imported_at "
            "FROM bookmarks WHERE (title LIKE ? COLLATE NOCASE OR folder LIKE ? COLLATE NOCASE "
            "OR url LIKE ? COLLATE NOCASE OR browser LIKE ? COLLATE NOCASE)"
        )
        if source:
            sql += " AND source = ?"
            params.append(source)
        sql += " ORDER BY browser COLLATE NOCASE, profile COLLATE NOCASE, folder COLLATE NOCASE, position, title COLLATE NOCASE"
        rows = self._require().execute(sql, params).fetchall()
        return [Bookmark(**dict(r)) for r in rows]

    def get_bookmark(self, bookmark_id: int) -> Bookmark | None:
        row = self._require().execute(
            "SELECT id, source, browser, profile, guid, folder, title, url, position, date_added, imported_at "
            "FROM bookmarks WHERE id = ?",
            (bookmark_id,),
        ).fetchone()
        return Bookmark(**dict(row)) if row else None

    def count_bookmarks(self) -> int:
        return int(self._require().execute("SELECT COUNT(*) FROM bookmarks").fetchone()[0])

    def bookmark_sources(self) -> list[dict]:
        rows = self._require().execute(
            "SELECT source, browser, profile, imported_at, count FROM bookmark_sources ORDER BY browser COLLATE NOCASE, profile COLLATE NOCASE"
        ).fetchall()
        return [dict(r) for r in rows]
