import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from vault.crypto import VaultCryptoError, decrypt_blob  # noqa: E402
from vault.store import Record, Vault, default_vault_path  # noqa: E402


class VaultTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.path = Path(self.tmp.name) / "vault.bin"
        self.vault = Vault(self.path)

    def tearDown(self) -> None:
        if self.vault.conn is not None:
            self.vault.conn.close()
            self.vault.conn = None
        self.tmp.cleanup()

    def _make_legacy_db(self) -> Path:
        legacy = Path(self.tmp.name) / "legacy.db"
        conn = sqlite3.connect(str(legacy))
        try:
            conn.execute(
                "CREATE TABLE records ("
                "title TEXT, username TEXT, url TEXT, password TEXT, "
                "notes TEXT, created_at TEXT, updated_at TEXT)"
            )
            conn.executemany(
                "INSERT INTO records VALUES (?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        "Correo de prueba",
                        "demo@example.test",
                        "https://mail.example.test",
                        "secreta-1",
                        "nota",
                        "2026-01-02 03:04:05",
                        "2026-01-02 03:04:05",
                    ),
                    (
                        "Foro de prueba",
                        "demo",
                        "https://foro.example.test",
                        "secreta-2",
                        "",
                        "",
                        "",
                    ),
                ],
            )
            conn.commit()
        finally:
            conn.close()
        return legacy

    def test_roundtrip_and_legacy_import(self) -> None:
        self.vault.create("demo", "Persona de prueba", "clave-segura-123")
        self.assertTrue(self.path.exists())
        header = self.path.read_bytes()[:6]
        self.assertEqual(header, b"MVLT1\0")
        probe = sqlite3.connect(str(self.path))
        try:
            with self.assertRaises(sqlite3.DatabaseError):
                probe.execute("SELECT 1")
        finally:
            probe.close()

        legacy = self._make_legacy_db()
        n = self.vault.import_legacy_sqlite(legacy)
        self.assertEqual(n, 2)

        rec_id = self.vault.upsert(Record(id=None, title="Prueba local", username="u", password="p"))
        self.vault.close()

        other = Vault(self.path)
        with self.assertRaises(VaultCryptoError):
            other.unlock("incorrecta")
        other.unlock("clave-segura-123")
        owner = other.owner()
        self.assertEqual(owner["username"], "demo")
        titles = [r.title for r in other.search("Prueba local")]
        self.assertIn("Prueba local", titles)
        self.assertEqual([r.title for r in other.search("Correo de prueba")], ["Correo de prueba"])
        self.assertGreaterEqual(len(other.search("")), n + 1)
        other.delete(rec_id)
        self.assertEqual(other.search("Prueba local"), [])
        other.close()

        blob = self.path.read_bytes()
        with self.assertRaises(VaultCryptoError):
            decrypt_blob(blob, "otra")

    def test_default_vault_path_uses_env_home(self) -> None:
        home = Path(self.tmp.name) / "datos"
        with mock.patch.dict(os.environ, {"MEMORYVAULT_HOME": str(home)}):
            resolved = default_vault_path()
        self.assertEqual(resolved, home / "vault.bin")
        self.assertTrue(home.is_dir())

    def test_default_vault_path_falls_back_to_localappdata(self) -> None:
        local = Path(self.tmp.name) / "local"
        fake_store = Path(self.tmp.name) / "app" / "vault" / "store.py"
        env = {"LOCALAPPDATA": str(local)}
        with mock.patch.dict(os.environ, env, clear=False):
            os.environ.pop("MEMORYVAULT_HOME", None)
            with mock.patch("vault.store.__file__", str(fake_store)):
                resolved = default_vault_path()
        expected = local / "MemoryVault" / "vault.bin"
        self.assertEqual(resolved, expected)
        self.assertTrue(expected.parent.is_dir())


if __name__ == "__main__":
    unittest.main()
