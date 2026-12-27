import json
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from vault import sync  # noqa: E402
from vault.bookmarks import BrowserSource, import_source_into_vault  # noqa: E402
from vault.store import Vault  # noqa: E402


class FakeWebDavState:
    def __init__(self) -> None:
        self.dirs = {"/dav/"}
        self.files: dict[str, bytes] = {}
        self.methods: list[tuple[str, str]] = []
        self.backup_overwrites = 0
        self.current_overwrites = 0


class FakeWebDavHandler(BaseHTTPRequestHandler):
    state: FakeWebDavState

    def log_message(self, *_args):
        return

    def _record(self) -> str:
        path = urlsplit(self.path).path
        self.state.methods.append((self.command, path))
        return path

    def _reply(self, status: int, body: bytes = b"") -> None:
        self.send_response(status)
        if body:
            self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if body:
            self.wfile.write(body)

    def do_MKCOL(self):  # noqa: N802
        path = self._record()
        if not path.endswith("/"):
            path += "/"
        if path in self.state.dirs:
            self._reply(405)
            return
        parent = path.rsplit("/", 2)[0] + "/"
        if parent not in self.state.dirs:
            self._reply(409)
            return
        self.state.dirs.add(path)
        self._reply(201)

    def do_PUT(self):  # noqa: N802
        path = self._record()
        length = int(self.headers.get("Content-Length") or 0)
        data = self.rfile.read(length)
        parent = path.rsplit("/", 1)[0] + "/"
        if parent not in self.state.dirs:
            self._reply(409)
            return
        existed = path in self.state.files
        if "/backups/" in path and existed:
            self.state.backup_overwrites += 1
        if path.endswith("/vault.bin") and existed:
            self.state.current_overwrites += 1
        self.state.files[path] = data
        self._reply(204 if existed else 201)

    def do_HEAD(self):  # noqa: N802
        path = self._record()
        if path in self.state.files:
            self.send_response(200)
            self.send_header("Content-Length", str(len(self.state.files[path])))
            self.end_headers()
        else:
            self._reply(404)

    def do_GET(self):  # noqa: N802
        path = self._record()
        if path in self.state.files:
            self._reply(200, self.state.files[path])
        else:
            self._reply(404)

    def do_PROPFIND(self):  # noqa: N802
        path = self._record()
        self._reply(207 if (path in self.state.files or path in self.state.dirs) else 404)

    def do_DELETE(self):  # noqa: N802
        self._record()
        self._reply(405)


class FakeWebDavServer:
    def __init__(self) -> None:
        self.state = FakeWebDavState()

        class Handler(FakeWebDavHandler):
            state = self.state

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.httpd.server_address[1]}/dav/"

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)


class SyncCoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.dir = Path(self.tmp.name)
        self.vault_path = self.dir / "vault.bin"
        self.vault_path.write_bytes(b"encrypted-version-1")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_secret_and_config(self) -> None:
        protected = sync.protect_secret("clave-super-secreta")
        self.assertNotIn("clave-super-secreta", protected)
        self.assertEqual(sync.unprotect_secret(protected), "clave-super-secreta")

        cfg = sync.default_config()
        cfg["enabled"] = True
        cfg["provider"] = "webdav"
        cfg["webdav"]["url"] = "https://example.invalid/dav/"
        cfg["webdav"]["username"] = "usuario"
        cfg["webdav"]["password"] = protected
        sync.save_config(self.vault_path, cfg)
        raw = sync.config_path_for(self.vault_path).read_text(encoding="utf-8")
        self.assertNotIn("clave-super-secreta", raw)
        loaded = sync.load_config(self.vault_path)
        self.assertTrue(loaded["enabled"])
        self.assertEqual(loaded["webdav"]["username"], "usuario")
        self.assertEqual(sync.unprotect_secret(loaded["webdav"]["password"]), "clave-super-secreta")

    def test_local_backups_never_overwrite(self) -> None:
        first = sync.create_local_backup(self.vault_path)
        self.assertEqual(first.read_bytes(), b"encrypted-version-1")
        self.vault_path.write_bytes(b"encrypted-version-2")
        second = sync.create_local_backup(self.vault_path)
        self.assertNotEqual(first, second)
        self.assertEqual(first.read_bytes(), b"encrypted-version-1")
        self.assertEqual(second.read_bytes(), b"encrypted-version-2")
        self.assertEqual(sync.latest_local_backup(self.vault_path), second)
        self.assertEqual(len(sync.list_local_backups(self.vault_path)), 2)

    def test_folder_name_validation(self) -> None:
        self.assertEqual(sync.validate_folder_name("  MemoryVault  "), "MemoryVault")
        for bad in ("", "   ", "a/b", "a:b", "..", ".oculta"):
            with self.assertRaises(sync.SyncSetupError):
                sync.validate_folder_name(bad)

    def test_build_provider_validation(self) -> None:
        cfg = sync.default_config()
        with self.assertRaises(sync.SyncSetupError):
            sync.build_provider(cfg)
        cfg["enabled"] = True
        cfg["provider"] = "gdrive"
        with self.assertRaises(sync.SyncSetupError):
            sync.build_provider(cfg)
        cfg["provider"] = "webdav"
        with self.assertRaises(sync.SyncSetupError):
            sync.build_provider(cfg)
        cfg["provider"] = "otro"
        with self.assertRaises(sync.SyncSetupError):
            sync.build_provider(cfg)


class WebDavSyncTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.dir = Path(self.tmp.name)
        self.vault_path = self.dir / "vault.bin"
        self.vault_path.write_bytes(b"ENCRYPTED-V1")
        self.server = FakeWebDavServer()
        cfg = sync.default_config()
        cfg["enabled"] = True
        cfg["provider"] = "webdav"
        cfg["folder"] = "MemoryVault"
        cfg["webdav"]["url"] = self.server.url
        cfg["webdav"]["username"] = "usuario"
        cfg["webdav"]["password"] = sync.protect_secret("app-password")
        sync.save_config(self.vault_path, cfg)
        self.manager = sync.SyncManager(self.vault_path)
        self.manager.reload()

    def tearDown(self) -> None:
        self.manager.shutdown(timeout=5)
        self.server.close()
        self.tmp.cleanup()

    def _backups(self) -> dict[str, bytes]:
        return {
            path: data
            for path, data in self.server.state.files.items()
            if "/MemoryVault/backups/" in path
        }

    def test_access_backup_upload_and_update_only(self) -> None:
        backup = self.manager.on_access()
        self.assertTrue(backup.exists())
        self.assertTrue(self.manager.wait_idle(15), self.manager.status_text())
        text, is_error = self.manager.status()
        self.assertFalse(is_error, text)
        self.assertIn("al día", text)

        base = "/dav/MemoryVault"
        self.assertIn(base + "/", self.server.state.dirs)
        self.assertIn(base + "/backups/", self.server.state.dirs)
        self.assertEqual(self.server.state.files[base + "/vault.bin"], b"ENCRYPTED-V1")
        backups = self._backups()
        self.assertEqual(len(backups), 1)
        self.assertEqual(next(iter(backups.values())), b"ENCRYPTED-V1")
        self.assertTrue(next(iter(backups)).endswith(backup.name))

        # Cambio local: se actualiza la base remota, sin crear ni borrar copias.
        self.vault_path.write_bytes(b"ENCRYPTED-V2")
        self.manager.notify_change()
        self.assertTrue(self.manager.wait_idle(15), self.manager.status_text())
        self.assertEqual(self.server.state.files[base + "/vault.bin"], b"ENCRYPTED-V2")
        self.assertEqual(len(self._backups()), 1)
        self.assertGreaterEqual(self.server.state.current_overwrites, 1)

        # Segundo acceso: nueva copia de la versión previa al ingreso.
        second = self.manager.on_access()
        self.assertTrue(self.manager.wait_idle(15), self.manager.status_text())
        backups = self._backups()
        self.assertEqual(len(backups), 2)
        self.assertEqual(backups["/dav/MemoryVault/backups/" + second.name], b"ENCRYPTED-V2")

        # Si la nube tiene otra versión distinta, se preserva como copia antes de actualizar.
        self.server.state.files[base + "/vault.bin"] = b"REMOTE-DIFFERENT"
        third = self.manager.on_access()  # copia local de ENCRYPTED-V2
        self.assertTrue(self.manager.wait_idle(15), self.manager.status_text())
        backups = self._backups()
        self.assertIn("/dav/MemoryVault/backups/" + third.name, backups)
        self.assertIn(b"REMOTE-DIFFERENT", backups.values())
        self.assertEqual(self.server.state.files[base + "/vault.bin"], b"ENCRYPTED-V2")

        # Invariantes de seguridad: nunca DELETE, nunca sobrescribir copias.
        methods = [m for m, _ in self.server.state.methods]
        self.assertNotIn("DELETE", methods)
        self.assertEqual(self.server.state.backup_overwrites, 0)
        self.assertEqual(self.manager.status()[1], False)

    def test_backup_exists_is_not_overwritten(self) -> None:
        provider = sync.WebDavProvider(
            self.server.url, "usuario", "app-password", "MemoryVault", http=sync.HttpTransport()
        )
        provider.ensure_structure()
        self.assertTrue(provider.upload_backup("copia_unica.bin", b"AAA"))
        self.assertFalse(provider.upload_backup("copia_unica.bin", b"BBB"))
        self.assertEqual(
            self.server.state.files["/dav/MemoryVault/backups/copia_unica.bin"], b"AAA"
        )

    def test_sync_failure_reports_error_without_deleting(self) -> None:
        cfg = sync.load_config(self.vault_path)
        cfg["webdav"]["url"] = "http://127.0.0.1:1/dav/"
        sync.save_config(self.vault_path, cfg)
        self.manager.on_access()
        self.assertTrue(self.manager.wait_idle(15), self.manager.status_text())
        text, is_error = self.manager.status()
        self.assertTrue(is_error)
        self.assertIn("Nube: error", text)
        self.assertTrue(list(sync.list_local_backups(self.vault_path)))
        self.assertNotIn("DELETE", [m for m, _ in self.server.state.methods])


class BookmarkCloudSyncTests(unittest.TestCase):
    """Los marcadores viajan cifrados dentro de vault.bin, sin canal aparte."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.dir = Path(self.tmp.name)
        self.vault_path = self.dir / "vault.bin"
        self.server = FakeWebDavServer()
        self.vault = Vault(self.vault_path)
        self.vault.create("demo", "Persona de prueba", "clave-segura-123")
        cfg = sync.default_config()
        cfg["enabled"] = True
        cfg["provider"] = "webdav"
        cfg["folder"] = "MemoryVault"
        cfg["webdav"]["url"] = self.server.url
        cfg["webdav"]["username"] = "usuario"
        cfg["webdav"]["password"] = sync.protect_secret("app-password")
        sync.save_config(self.vault_path, cfg)
        self.manager = sync.SyncManager(self.vault_path)
        self.manager.reload()
        self.bookmarks_file = self.dir / "Bookmarks"
        self.source = BrowserSource(
            "chromium:chrome:Default", "Google Chrome", "Principal", "chromium", self.bookmarks_file
        )

    def tearDown(self) -> None:
        self.manager.shutdown(timeout=5)
        if self.vault.conn is not None:
            self.vault.conn.close()
        self.server.close()
        self.tmp.cleanup()

    def _write_bookmarks(self, entries: list[dict]) -> None:
        import json

        self.bookmarks_file.write_text(
            json.dumps(
                {
                    "roots": {
                        "bookmark_bar": {
                            "type": "folder",
                            "name": "Barra de marcadores",
                            "children": entries,
                        }
                    }
                }
            ),
            encoding="utf-8",
        )

    def test_imported_bookmarks_travel_inside_encrypted_vault(self) -> None:
        self._write_bookmarks(
            [{"type": "url", "name": "Python", "url": "https://python.org", "guid": "g-py"}]
        )
        result = import_source_into_vault(self.vault, self.source)
        self.assertEqual(result.added, 1)
        self.manager.on_access()
        self.assertTrue(self.manager.wait_idle(15), self.manager.status_text())
        remote_url = "/dav/MemoryVault/vault.bin"
        first = self.server.state.files[remote_url]
        self.assertEqual(first, self.vault_path.read_bytes())
        self.assertNotIn(b"python.org", first)

        # Un segundo marcador actualiza vault.bin y la nube recibe la nueva versión.
        self._write_bookmarks(
            [
                {"type": "url", "name": "Python", "url": "https://python.org", "guid": "g-py"},
                {"type": "url", "name": "Nuevo", "url": "https://nuevo.test", "guid": "g-new"},
            ]
        )
        result = import_source_into_vault(self.vault, self.source)
        self.assertEqual((result.added, result.updated, result.removed), (1, 1, 0))
        self.manager.notify_change()
        self.assertTrue(self.manager.wait_idle(15), self.manager.status_text())
        second = self.server.state.files[remote_url]
        self.assertNotEqual(second, first)
        self.assertEqual(second, self.vault_path.read_bytes())
        self.assertNotIn(b"nuevo.test", second)
        self.assertNotIn("DELETE", [m for m, _ in self.server.state.methods])

        # La copia remota se puede descifrar con la contraseña maestra y contiene ambos marcadores.
        check_path = self.dir / "restaurado.bin"
        check_path.write_bytes(second)
        restored = Vault(check_path)
        try:
            restored.unlock("clave-segura-123")
            self.assertEqual(restored.count_bookmarks(), 2)
            self.assertEqual([b.title for b in restored.bookmarks("nuevo")], ["Nuevo"])
        finally:
            restored.close()


class FakeHttp:
    def __init__(self, handler) -> None:
        self.handler = handler
        self.requests: list[tuple[str, str, dict, bytes | None]] = []

    def request(self, method, url, headers=None, data=None, timeout=30):
        self.requests.append((method, url, dict(headers or {}), data))
        return self.handler(method, url, dict(headers or {}), data)


def _multipart_parts(content_type: str, body: bytes) -> tuple[dict, bytes]:
    boundary = content_type.split("boundary=", 1)[1].strip().encode("ascii")
    chunks = body.split(b"--" + boundary)
    meta_raw = chunks[1].split(b"\r\n\r\n", 1)[1].rstrip(b"\r\n")
    data = chunks[2].split(b"\r\n\r\n", 1)[1]
    if data.endswith(b"\r\n"):
        data = data[:-2]
    return json.loads(meta_raw.decode("utf-8")), data


class GoogleProviderTests(unittest.TestCase):
    def test_google_provider_create_update_only(self) -> None:
        from urllib.parse import parse_qs, urlsplit

        state = {"seq": 0, "items": {}, "refreshes": 0}

        def new_id(prefix: str) -> str:
            state["seq"] += 1
            return f"{prefix}{state['seq']}"

        def handler(method, url, headers, data):
            parsed = urlsplit(url)
            if parsed.netloc == "oauth2.googleapis.com" and parsed.path == "/token":
                state["refreshes"] += 1
                body = json.dumps({"access_token": "ACCESS", "expires_in": 3600}).encode()
                return sync.HttpResponse(200, {"content-type": "application/json"}, body)
            self.assertEqual(headers.get("Authorization"), "Bearer ACCESS")
            items = state["items"]
            if parsed.netloc == "www.googleapis.com" and parsed.path == "/drive/v3/files":
                if method == "GET":
                    params = parse_qs(parsed.query)
                    q = params["q"][0]
                    import re

                    name = re.search(r"name = '([^']+)'", q).group(1)
                    parent = re.search(r"'([^']+)' in parents", q).group(1)
                    folder_only = "mimeType = " in q
                    found = []
                    for item_id, item in items.items():
                        if item["name"] != name or item["parent"] != parent:
                            continue
                        if folder_only and not item["is_folder"]:
                            continue
                        if not folder_only and item["is_folder"]:
                            continue
                        found.append({"id": item_id, "name": item["name"], "mimeType": item["mime"]})
                    return sync.HttpResponse(200, {}, json.dumps({"files": found}).encode())
                if method == "POST":
                    meta = json.loads(data.decode("utf-8"))
                    parent = (meta.get("parents") or ["root"])[0]
                    item_id = new_id("f")
                    items[item_id] = {
                        "name": meta["name"],
                        "parent": parent,
                        "is_folder": True,
                        "mime": meta.get("mimeType", sync.GOOGLE_FOLDER_MIME),
                        "data": b"",
                    }
                    return sync.HttpResponse(200, {}, json.dumps({"id": item_id, "name": meta["name"]}).encode())
            if parsed.netloc == "www.googleapis.com" and parsed.path.startswith("/upload/drive/v3/files"):
                meta, payload = _multipart_parts(headers["Content-Type"], data)
                if parsed.path == "/upload/drive/v3/files":
                    if method != "POST":
                        return sync.HttpResponse(405, {}, b'{"error":{"message":"method not allowed"}}')
                    meta_parent = meta["parents"][0]
                    item_id = new_id("d")
                    items[item_id] = {
                        "name": meta["name"],
                        "parent": meta_parent,
                        "is_folder": False,
                        "mime": "application/octet-stream",
                        "data": payload,
                    }
                else:
                    # Igual que la API real: para actualizar solo vale PATCH; POST da 404.
                    if method != "PATCH":
                        return sync.HttpResponse(404, {}, b"Not Found")
                    item_id = parsed.path.rsplit("/", 1)[1]
                    items[item_id]["name"] = meta.get("name", items[item_id]["name"])
                    items[item_id]["data"] = payload
                return sync.HttpResponse(200, {}, json.dumps({"id": item_id, "name": items[item_id]["name"]}).encode())
            if parsed.netloc == "www.googleapis.com" and parsed.path.startswith("/drive/v3/files/"):
                file_id = parsed.path.split("/drive/v3/files/", 1)[1]
                if "alt=media" in parsed.query:
                    if file_id not in items:
                        return sync.HttpResponse(404, {}, b"{}")
                    return sync.HttpResponse(200, {}, items[file_id]["data"])
            return sync.HttpResponse(404, {}, b'{"error":{"message":"not found"}}')

        http = FakeHttp(handler)
        provider = sync.GoogleDriveProvider("cid", "csecret", "refresh", "MemoryVault", http=http)
        provider.ensure_structure()
        folder_ids = [i for i, it in state["items"].items() if it["name"] == "MemoryVault" and it["is_folder"]]
        backup_ids = [i for i, it in state["items"].items() if it["name"] == "backups" and it["is_folder"]]
        self.assertEqual(len(folder_ids), 1)
        self.assertEqual(len(backup_ids), 1)
        self.assertEqual(state["items"][backup_ids[0]]["parent"], folder_ids[0])

        provider.upload_current(b"V1")
        provider.upload_current(b"V2")
        current_items = [it for it in state["items"].values() if it["name"] == "vault.bin" and not it["is_folder"]]
        self.assertEqual(len(current_items), 1)
        self.assertEqual(current_items[0]["data"], b"V2")
        self.assertEqual(current_items[0]["parent"], folder_ids[0])
        self.assertEqual(provider.download_current(), b"V2")

        self.assertTrue(provider.upload_backup("copia.bin", b"BACKUP-1"))
        self.assertFalse(provider.upload_backup("copia.bin", b"BACKUP-2"))
        backups = [it for it in state["items"].values() if it["name"] == "copia.bin"]
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0]["data"], b"BACKUP-1")
        self.assertEqual(backups[0]["parent"], backup_ids[0])
        self.assertNotIn("DELETE", [m for m, *_ in http.requests])
        upload_calls = [(m, u) for m, u, _h, _d in http.requests if "/upload/drive/v3/" in u]
        self.assertEqual([m for m, _u in upload_calls], ["POST", "PATCH", "POST"])
        self.assertEqual(state["refreshes"], 1)


class OneDriveProviderTests(unittest.TestCase):
    def test_onedrive_provider_create_update_only(self) -> None:
        from urllib.parse import unquote, urlsplit

        state = {"folders": {}, "files": {}, "seq": 0, "token_calls": 0}

        def folder_json(fid, name):
            return {"id": fid, "name": name, "folder": {}}

        def handler(method, url, headers, data):
            parsed = urlsplit(url)
            if parsed.netloc == "login.microsoftonline.com" and parsed.path.endswith("/oauth2/v2.0/token"):
                state["token_calls"] += 1
                body = json.dumps({"access_token": "MS-ACCESS", "expires_in": 3600, "refresh_token": "MS-REFRESH"}).encode()
                return sync.HttpResponse(200, {}, body)
            self.assertEqual(headers.get("Authorization"), "Bearer MS-ACCESS")
            base = "/v1.0/me/drive"
            path = parsed.path
            if method == "GET" and path.startswith(base + "/root:/"):
                rel = unquote(path[len(base + "/root:/") :])
                if rel in ("MemoryVault", "MemoryVault/backups"):
                    fid = state["folders"].get(rel)
                    if fid:
                        return sync.HttpResponse(200, {}, json.dumps(folder_json(fid, "MemoryVault" if rel == "MemoryVault" else "backups")).encode())
                    return sync.HttpResponse(404, {}, b'{"error":{"message":"not found"}}')
                prefix = "MemoryVault/backups/"
                if rel.startswith(prefix):
                    name = rel[len(prefix) :]
                    if name in state["files"].get("backups", {}):
                        return sync.HttpResponse(200, {}, json.dumps({"id": "id-" + name, "name": name}).encode())
                    return sync.HttpResponse(404, {}, b'{"error":{"message":"not found"}}')
            if method == "POST" and path == base + "/root/children":
                meta = json.loads(data.decode("utf-8"))
                state["seq"] += 1
                fid = f"folder{state['seq']}"
                state["folders"][meta["name"]] = fid
                return sync.HttpResponse(201, {}, json.dumps(folder_json(fid, "MemoryVault")).encode())
            if method == "POST" and path.startswith(base + "/items/") and path.endswith("/children"):
                meta = json.loads(data.decode("utf-8"))
                state["seq"] += 1
                fid = f"folder{state['seq']}"
                state["folders"]["MemoryVault/" + meta["name"]] = fid
                return sync.HttpResponse(201, {}, json.dumps(folder_json(fid, "backups")).encode())
            if method == "PUT" and path.startswith(base + "/root:/") and path.endswith(":/content"):
                rel = unquote(path[len(base + "/root:/") : -len(":/content")])
                if rel == "MemoryVault/vault.bin":
                    existed = "current" in state["files"]
                    state["files"]["current"] = data
                    return sync.HttpResponse(200 if existed else 201, {}, json.dumps({"id": "vault-id"}).encode())
                if rel.startswith("MemoryVault/backups/"):
                    name = rel[len("MemoryVault/backups/") :]
                    existed = name in state["files"].get("backups", {})
                    state["files"].setdefault("backups", {})[name] = data
                    return sync.HttpResponse(200 if existed else 201, {}, json.dumps({"id": "b-" + name}).encode())
            if method == "GET" and path.startswith(base + "/root:/") and path.endswith(":/content"):
                rel = unquote(path[len(base + "/root:/") : -len(":/content")])
                if rel == "MemoryVault/vault.bin":
                    if "current" not in state["files"]:
                        return sync.HttpResponse(404, {}, b"")
                    return sync.HttpResponse(200, {}, state["files"]["current"])
            return sync.HttpResponse(404, {}, b'{"error":{"message":"not found"}}')

        http = FakeHttp(handler)
        provider = sync.OneDriveProvider("client-id", "common", "refresh-token", "MemoryVault", http=http)
        provider.ensure_structure()
        self.assertIn("MemoryVault", state["folders"])
        self.assertIn("MemoryVault/backups", state["folders"])
        provider.ensure_structure()
        self.assertEqual(len(state["folders"]), 2)

        provider.upload_current(b"MS-V1")
        provider.upload_current(b"MS-V2")
        self.assertEqual(state["files"]["current"], b"MS-V2")
        self.assertEqual(provider.download_current(), b"MS-V2")

        self.assertTrue(provider.upload_backup("bk.bin", b"BK1"))
        self.assertFalse(provider.upload_backup("bk.bin", b"BK2"))
        self.assertEqual(state["files"]["backups"]["bk.bin"], b"BK1")
        self.assertNotIn("DELETE", [m for m, *_ in http.requests])
        self.assertEqual(state["token_calls"], 1)


class MicrosoftDeviceFlowTests(unittest.TestCase):
    def test_device_start_and_poll(self) -> None:
        def handler(method, url, headers, data):
            if url.endswith("/devicecode"):
                return sync.HttpResponse(
                    200,
                    {},
                    json.dumps(
                        {
                            "device_code": "DEV",
                            "user_code": "ABCD",
                            "verification_uri": "https://microsoft.com/devicelogin",
                            "expires_in": 900,
                            "interval": 1,
                        }
                    ).encode(),
                )
            if url.endswith("/token"):
                return sync.HttpResponse(
                    200,
                    {},
                    json.dumps({"access_token": "A", "refresh_token": "R", "expires_in": 3600}).encode(),
                )
            return sync.HttpResponse(404, {}, b"{}")

        http = FakeHttp(handler)
        flow = sync.microsoft_device_start("client-id", "common", http=http)
        self.assertEqual(flow["user_code"], "ABCD")
        tokens = sync.microsoft_device_poll("client-id", "common", flow, http=http)
        self.assertEqual(tokens["refresh_token"], "R")
        with self.assertRaises(sync.SyncSetupError):
            sync.microsoft_device_start("", "common", http=http)


if __name__ == "__main__":
    unittest.main()
