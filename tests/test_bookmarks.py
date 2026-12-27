import json
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from vault.bookmarks import (  # noqa: E402
    BookmarkReadError,
    BrowserSource,
    detect_sources,
    read_chromium_bookmarks,
    read_firefox_bookmarks,
    read_source_bookmarks,
)


def chrome_micros(dt: datetime) -> str:
    epoch = datetime(1601, 1, 1, tzinfo=timezone.utc)
    return str(int((dt - epoch).total_seconds() * 1_000_000))


def chromium_payload() -> dict:
    stamp = chrome_micros(datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc))
    return {
        "roots": {
            "bookmark_bar": {
                "type": "folder",
                "name": "Barra de marcadores",
                "children": [
                    {
                        "type": "url",
                        "name": "Python",
                        "url": "https://python.org",
                        "guid": "g-python",
                        "date_added": stamp,
                    },
                    {
                        "type": "folder",
                        "name": "Dev",
                        "children": [
                            {
                                "type": "url",
                                "name": "Documentación",
                                "url": "https://docs.python.org",
                                "guid": "g-docs",
                                "date_added": "0",
                            },
                            {"type": "url", "name": "", "url": "https://example.com", "guid": "g-sin-titulo"},
                            {"type": "url", "name": "Sin URL", "url": ""},
                        ],
                    },
                ],
            },
            "other": {
                "type": "folder",
                "name": "Otros marcadores",
                "children": [
                    {"type": "url", "name": "Notas", "url": "https://notas.example", "guid": "g-notas"}
                ],
            },
            "synced": {"type": "folder", "name": "Marcadores móviles", "children": []},
        }
    }


def write_firefox_places(path: Path) -> None:
    conn = sqlite3.connect(str(path))
    try:
        conn.executescript(
            """
            CREATE TABLE moz_places (id INTEGER PRIMARY KEY, url TEXT, title TEXT);
            CREATE TABLE moz_bookmarks (
                id INTEGER PRIMARY KEY,
                type INTEGER,
                fk INTEGER,
                parent INTEGER,
                position INTEGER,
                title TEXT,
                dateAdded INTEGER,
                guid TEXT
            );
            """
        )
        roots = [
            (1, 2, None, 0, 0, "", 0, "root"),
            (2, 2, None, 1, 0, "Menú de marcadores", 0, "menu"),
            (3, 2, None, 1, 1, "Barra de herramientas de marcadores", 0, "toolbar"),
            (4, 2, None, 1, 2, "Etiquetas", 0, "tags"),
            (5, 2, None, 1, 3, "Otros marcadores", 0, "unfiled"),
            (10, 2, None, 3, 0, "Dev", 0, "folder-dev"),
        ]
        conn.executemany(
            "INSERT INTO moz_bookmarks (id, type, fk, parent, position, title, dateAdded, guid) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            roots,
        )
        conn.executemany(
            "INSERT INTO moz_places (id, url, title) VALUES (?, ?, ?)",
            [
                (1, "https://python.org", "Python"),
                (2, "https://tagged.example", "Etiquetado"),
                (3, "https://example.com", ""),
            ],
        )
        added = int(datetime(2026, 2, 3, 4, 5, 6, tzinfo=timezone.utc).timestamp() * 1_000_000)
        conn.executemany(
            "INSERT INTO moz_bookmarks (id, type, fk, parent, position, title, dateAdded, guid) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (100, 1, 1, 10, 0, "Python", added, "guid-python"),
                (101, 1, 2, 4, 0, "Etiquetado", added, "guid-tagged"),
                (102, 1, 3, 3, 1, "", added, "guid-sin-titulo"),
            ],
        )
        conn.commit()
    finally:
        conn.close()


class ChromiumBookmarkTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.dir = Path(self.tmp.name)
        self.path = self.dir / "Bookmarks"
        self.path.write_text(json.dumps(chromium_payload()), encoding="utf-8")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_reads_roots_folders_and_dates(self) -> None:
        items = read_chromium_bookmarks(self.path)
        by_guid = {item["guid"]: item for item in items}
        self.assertEqual(set(by_guid), {"g-python", "g-docs", "g-sin-titulo", "g-notas"})

        self.assertEqual(by_guid["g-python"]["title"], "Python")
        self.assertEqual(by_guid["g-python"]["folder"], "Barra de marcadores")
        self.assertEqual(by_guid["g-python"]["url"], "https://python.org")
        self.assertEqual(by_guid["g-python"]["date_added"], "2026-01-02 03:04:05")

        self.assertEqual(by_guid["g-docs"]["folder"], "Barra de marcadores / Dev")
        self.assertEqual(by_guid["g-docs"]["date_added"], "")

        # Sin título usa la URL como título.
        self.assertEqual(by_guid["g-sin-titulo"]["title"], "https://example.com")
        self.assertEqual(by_guid["g-notas"]["folder"], "Otros marcadores")

    def test_invalid_or_missing_file(self) -> None:
        broken = self.dir / "roto.json"
        broken.write_text("{no es json", encoding="utf-8")
        with self.assertRaises(BookmarkReadError):
            read_chromium_bookmarks(broken)

        lista = self.dir / "lista.json"
        lista.write_text("[]", encoding="utf-8")
        with self.assertRaises(BookmarkReadError):
            read_chromium_bookmarks(lista)

        with self.assertRaises(BookmarkReadError):
            read_chromium_bookmarks(self.dir / "no-existe.json")


class FirefoxBookmarkTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.dir = Path(self.tmp.name)
        self.places = self.dir / "places.sqlite"
        write_firefox_places(self.places)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_reads_bookmarks_excludes_tags(self) -> None:
        items = read_firefox_bookmarks(self.places)
        by_guid = {item["guid"]: item for item in items}
        self.assertEqual(set(by_guid), {"guid-python", "guid-sin-titulo"})

        self.assertEqual(by_guid["guid-python"]["title"], "Python")
        self.assertEqual(by_guid["guid-python"]["folder"], "Barra de herramientas de marcadores / Dev")
        self.assertEqual(by_guid["guid-python"]["date_added"], "2026-02-03 04:05:06")

        self.assertEqual(by_guid["guid-sin-titulo"]["title"], "https://example.com")
        self.assertEqual(by_guid["guid-sin-titulo"]["folder"], "Barra de herramientas de marcadores")

    def test_missing_or_invalid_database(self) -> None:
        with self.assertRaises(BookmarkReadError):
            read_firefox_bookmarks(self.dir / "no-existe.sqlite")
        bad = self.dir / "bad.sqlite"
        bad.write_bytes(b"esto no es sqlite")
        with self.assertRaises(BookmarkReadError):
            read_firefox_bookmarks(bad)


class BrowserDetectionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.dir = Path(self.tmp.name)
        self.local = self.dir / "LocalAppData"
        self.roaming = self.dir / "AppData" / "Roaming"
        self.local.mkdir(parents=True)
        self.roaming.mkdir(parents=True)

        chrome = self.local / "Google" / "Chrome" / "User Data"
        (chrome / "Default").mkdir(parents=True)
        (chrome / "Default" / "Bookmarks").write_text(json.dumps({"roots": {}}), encoding="utf-8")
        (chrome / "Profile 1").mkdir()
        (chrome / "Profile 1" / "Bookmarks").write_text(json.dumps({"roots": {}}), encoding="utf-8")

        edge = self.local / "Microsoft" / "Edge" / "User Data"
        edge.mkdir(parents=True)
        (edge / "Bookmarks").write_text(json.dumps({"roots": {}}), encoding="utf-8")

        firefox = self.roaming / "Mozilla" / "Firefox"
        (firefox / "Profiles" / "ff1").mkdir(parents=True)
        (firefox / "Profiles" / "ff1" / "places.sqlite").write_bytes(b"")
        (firefox / "Profiles" / "ff2").mkdir()
        (firefox / "Profiles" / "ff2" / "places.sqlite").write_bytes(b"")
        (firefox / "profiles.ini").write_text(
            "[Profile0]\nName=default-release\nIsRelative=1\nPath=Profiles/ff1\n",
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_detects_installed_browsers_and_profiles(self) -> None:
        env = {"LOCALAPPDATA": str(self.local), "APPDATA": str(self.roaming)}
        sources = detect_sources(env)
        keys = [s.key for s in sources]
        self.assertEqual(
            keys,
            [
                "chromium:chrome:Default",
                "chromium:chrome:Profile 1",
                "chromium:edge:User Data",
                "firefox:ff1",
                "firefox:ff2",
            ],
        )
        by_key = {s.key: s for s in sources}
        self.assertEqual(by_key["chromium:chrome:Default"].browser, "Google Chrome")
        self.assertEqual(by_key["chromium:chrome:Default"].profile, "Principal")
        self.assertEqual(by_key["chromium:chrome:Profile 1"].profile, "Perfil 1")
        self.assertEqual(by_key["chromium:edge:User Data"].profile, "Principal")
        self.assertEqual(by_key["firefox:ff1"].profile, "default-release")
        self.assertEqual(by_key["firefox:ff1"].kind, "firefox")
        self.assertEqual(by_key["firefox:ff1"].path.name, "places.sqlite")

    def test_empty_environment_returns_no_sources(self) -> None:
        self.assertEqual(detect_sources({}), [])


class ReadSourceDispatchTests(unittest.TestCase):
    def test_dispatch_and_unknown_kind(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            path = Path(tmp) / "Bookmarks"
            path.write_text(json.dumps({"roots": {"other": {"children": [
                {"type": "url", "name": "Ejemplo", "url": "https://ejemplo.test", "guid": "g1"}
            ]}}}), encoding="utf-8")
            source = BrowserSource("chromium:chrome:Default", "Google Chrome", "Principal", "chromium", path)
            items = read_source_bookmarks(source)
            self.assertEqual(len(items), 1)
            self.assertEqual(items[0]["title"], "Ejemplo")

            unknown = BrowserSource("otro", "Otro", "Principal", "desconocido", path)
            with self.assertRaises(BookmarkReadError):
                read_source_bookmarks(unknown)


if __name__ == "__main__":
    unittest.main()
