import json
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from vault.bookmarks import BrowserSource, import_source_into_vault  # noqa: E402
from vault.store import Vault  # noqa: E402


def chrome_stamp(year: int = 2026) -> str:
    dt = datetime(year, 3, 4, 5, 6, 7, tzinfo=timezone.utc)
    epoch = datetime(1601, 1, 1, tzinfo=timezone.utc)
    return str(int((dt - epoch).total_seconds() * 1_000_000))


def chromium_file(path: Path, entries: list[dict]) -> BrowserSource:
    payload = {
        "roots": {
            "bookmark_bar": {
                "type": "folder",
                "name": "Barra de marcadores",
                "children": entries,
            }
        }
    }
    path.write_text(json.dumps(payload), encoding="utf-8")
    return BrowserSource("chromium:chrome:Default", "Google Chrome", "Principal", "chromium", path)


class BookmarkStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.path = Path(self.tmp.name) / "vault.bin"
        self.vault = Vault(self.path)
        self.vault.create("demo", "Persona de prueba", "clave-segura-123")

    def tearDown(self) -> None:
        if self.vault.conn is not None:
            self.vault.conn.close()
            self.vault.conn = None
        self.tmp.cleanup()

    def test_import_snapshot_update_search_and_persistence(self) -> None:
        source = chromium_file(
            Path(self.tmp.name) / "Bookmarks",
            [
                {"type": "url", "name": "Python", "url": "https://python.org", "guid": "g-py", "date_added": chrome_stamp()},
                {
                    "type": "folder",
                    "name": "Dev",
                    "children": [
                        {"type": "url", "name": "Documentación", "url": "https://docs.python.org", "guid": "g-docs"},
                    ],
                },
                {"type": "url", "name": "", "url": "https://example.test/sin-titulo", "guid": "g-example"},
                {"type": "url", "name": "Vacío", "url": "  ", "guid": "g-vacio"},
            ],
        )
        result = import_source_into_vault(self.vault, source)
        self.assertEqual((result.added, result.updated, result.removed), (3, 0, 0))
        self.assertEqual(result.total, 3)
        self.assertEqual(self.vault.count_bookmarks(), 3)

        rows = self.vault.bookmarks()
        self.assertEqual({row.guid for row in rows}, {"g-py", "g-docs", "g-example"})
        by_guid = {row.guid: row for row in rows}
        self.assertEqual(by_guid["g-py"].folder, "Barra de marcadores")
        self.assertEqual(by_guid["g-docs"].folder, "Barra de marcadores / Dev")
        self.assertEqual(by_guid["g-example"].title, "https://example.test/sin-titulo")
        self.assertNotEqual(by_guid["g-py"].date_added, "")

        self.assertEqual([b.title for b in self.vault.bookmarks("documentación")], ["Documentación"])
        self.assertEqual([b.guid for b in self.vault.bookmarks("docs.python")], ["g-docs"])
        self.assertEqual([b.guid for b in self.vault.bookmarks("Dev")], ["g-docs"])
        self.assertEqual(len(self.vault.bookmarks("Google Chrome")), 3)

        sources = self.vault.bookmark_sources()
        self.assertEqual(len(sources), 1)
        self.assertEqual(sources[0]["source"], source.key)
        self.assertEqual(sources[0]["count"], 3)
        self.assertEqual(sources[0]["browser"], "Google Chrome")
        self.assertEqual(sources[0]["profile"], "Principal")

        # Segunda instantánea: se actualiza Python, se conserva Documentación,
        # se retira g-example y se añade g-new.
        source = chromium_file(
            Path(self.tmp.name) / "Bookmarks",
            [
                {"type": "url", "name": "Python 3", "url": "https://python.org", "guid": "g-py"},
                {"type": "url", "name": "Documentación", "url": "https://docs.python.org", "guid": "g-docs"},
                {"type": "url", "name": "Nuevo", "url": "https://nuevo.test", "guid": "g-new"},
            ],
        )
        result = import_source_into_vault(self.vault, source)
        self.assertEqual((result.added, result.updated, result.removed), (1, 2, 1))
        self.assertEqual(self.vault.count_bookmarks(), 3)
        self.assertEqual([b.title for b in self.vault.bookmarks("Python 3")], ["Python 3"])
        self.assertEqual(self.vault.bookmarks("example.test"), [])
        self.assertEqual(self.vault.bookmark_sources()[0]["count"], 3)

        first_id = self.vault.bookmarks("Python 3")[0].id
        self.assertEqual(self.vault.get_bookmark(first_id).url, "https://python.org")
        self.assertIsNone(self.vault.get_bookmark(999999))

        # El vault se guarda cifrado: los marcadores sobreviven al cierre y no
        # aparecen en texto plano dentro de vault.bin.
        self.vault.close()
        self.vault.conn = None
        raw = self.path.read_bytes()
        self.assertNotIn(b"python.org", raw)
        self.assertNotIn(b"Documentaci", raw)
        reopened = Vault(self.path)
        reopened.unlock("clave-segura-123")
        self.assertEqual(reopened.count_bookmarks(), 3)
        self.assertEqual([b.guid for b in reopened.bookmarks("nuevo.test")], ["g-new"])
        reopened.close()

    def test_sources_are_independent_and_fallback_guid_is_stable(self) -> None:
        shared = {
            "type": "url",
            "name": "Compartido",
            "url": "https://compartido.test",
            "guid": "g-same",
        }
        source_a = chromium_file(
            Path(self.tmp.name) / "Bookmarks A",
            [shared, {"type": "url", "name": "Solo A", "url": "https://a.test"}],
        )
        source_a.key = "chromium:chrome:Default"
        source_b = chromium_file(
            Path(self.tmp.name) / "Bookmarks B",
            [shared, {"type": "url", "name": "Solo B", "url": "https://b.test", "guid": "g-b"}],
        )
        source_b.key = "chromium:edge:Default"
        source_b.browser = "Microsoft Edge"

        result_a = import_source_into_vault(self.vault, source_a)
        result_b = import_source_into_vault(self.vault, source_b)
        self.assertEqual(result_a.added, 2)
        self.assertEqual(result_b.added, 2)
        self.assertEqual(self.vault.count_bookmarks(), 4)

        # Reimportar sin GUID debe actualizar el mismo marcador, no duplicarlo,
        # y retirar solo los de esa fuente.
        source_a = chromium_file(
            Path(self.tmp.name) / "Bookmarks A",
            [{"type": "url", "name": "Solo A", "url": "https://a.test"}],
        )
        source_a.key = "chromium:chrome:Default"
        result = import_source_into_vault(self.vault, source_a)
        self.assertEqual((result.added, result.updated, result.removed), (0, 1, 1))
        self.assertEqual(len(self.vault.bookmarks(source=source_a.key)), 1)
        self.assertEqual(len(self.vault.bookmarks(source=source_b.key)), 2)
        self.assertEqual(self.vault.count_bookmarks(), 3)
        self.assertEqual({b.browser for b in self.vault.bookmarks(source=source_b.key)}, {"Microsoft Edge"})

    def test_duplicate_guid_and_empty_url_are_handled(self) -> None:
        added, updated, removed = self.vault.replace_bookmarks(
            "chromium:brave:Default",
            "Brave",
            "Principal",
            [
                {"guid": "dup", "title": "Uno", "url": "https://uno.test"},
                {"guid": "dup", "title": "Dos", "url": "https://dos.test"},
                {"guid": "vacio", "title": "Sin URL", "url": ""},
                {"guid": "", "title": "Sin GUID", "url": "https://tres.test"},
            ],
        )
        self.assertEqual((added, updated, removed), (3, 0, 0))
        rows = self.vault.bookmarks()
        self.assertEqual({row.guid for row in rows}, {"dup", "dup#1", self.vault.bookmarks("Sin GUID")[0].guid})
        self.assertEqual(self.vault.count_bookmarks(), 3)


if __name__ == "__main__":
    unittest.main()
