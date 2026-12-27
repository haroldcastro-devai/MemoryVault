"""Sincronización cifrada con la nube (Google Drive, Microsoft OneDrive y WebDAV).

Reglas de diseño:
- La base local ya está cifrada (AES-256-GCM); a la nube solo viajan esos bytes cifrados.
- La app solo CREA o ACTUALIZA la base remota y las copias; no existe ninguna operación
  de borrado remoto en este módulo.
- En cada acceso se genera una copia de seguridad local (y remota si hay sincronización)
  de la versión previa al ingreso.
- Los secretos (tokens y contraseñas) se protegen con Windows DPAPI antes de escribirlos.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from dataclasses import dataclass
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable

from .store import lock_file_acl

CURRENT_NAME = "vault.bin"
BACKUPS_DIR = "backups"
DEFAULT_FOLDER = "MemoryVault"
CONFIG_NAME = "sync_config.json"
STATE_NAME = "sync_state.json"
USER_AGENT = "MemoryVault/2.0"

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_DRIVE_API = "https://www.googleapis.com/drive/v3"
GOOGLE_DRIVE_UPLOAD = "https://www.googleapis.com/upload/drive/v3"
GOOGLE_SCOPE = "https://www.googleapis.com/auth/drive.file"
GOOGLE_FOLDER_MIME = "application/vnd.google-apps.folder"

GRAPH_API = "https://graph.microsoft.com/v1.0"
MS_SCOPE = "Files.ReadWrite offline_access"

WEBDAV_STATUS_OK = {200, 201, 204}


class SyncError(Exception):
    """Error de configuración, red o del proveedor de nube."""


class SyncSetupError(SyncError):
    """Configuración incompleta o inválida."""


# ---------------------------------------------------------------------------
# Secretos (Windows DPAPI)
# ---------------------------------------------------------------------------


def _dpapi(data: bytes, protect: bool) -> bytes:
    import ctypes
    from ctypes import wintypes

    class DATA_BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_ubyte))]

    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    crypt32.CryptProtectData.argtypes = [
        ctypes.POINTER(DATA_BLOB),
        wintypes.LPCWSTR,
        ctypes.POINTER(DATA_BLOB),
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(DATA_BLOB),
    ]
    crypt32.CryptProtectData.restype = wintypes.BOOL
    crypt32.CryptUnprotectData.argtypes = [
        ctypes.POINTER(DATA_BLOB),
        ctypes.POINTER(wintypes.LPWSTR),
        ctypes.POINTER(DATA_BLOB),
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(DATA_BLOB),
    ]
    crypt32.CryptUnprotectData.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p

    buf = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    in_blob = DATA_BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte)))
    out_blob = DATA_BLOB()
    if protect:
        ok = crypt32.CryptProtectData(
            ctypes.byref(in_blob), "MemoryVault", None, None, None, 0x1, ctypes.byref(out_blob)
        )
    else:
        ok = crypt32.CryptUnprotectData(
            ctypes.byref(in_blob), None, None, None, None, 0x1, ctypes.byref(out_blob)
        )
    if not ok:
        raise OSError(ctypes.get_last_error(), "DPAPI falló")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        kernel32.LocalFree(out_blob.pbData)


def protect_secret(value: str) -> str:
    """Protege un secreto para guardarlo en disco (DPAPI en Windows)."""
    if not value:
        return ""
    data = value.encode("utf-8")
    if os.name == "nt":
        try:
            return "dpapi:v1:" + base64.b64encode(_dpapi(data, True)).decode("ascii")
        except Exception as exc:
            raise SyncError(f"No se pudo proteger el secreto con Windows DPAPI: {exc}") from exc
    # Respaldo solo para desarrollo/pruebas fuera de Windows.
    return "b64:" + base64.b64encode(data).decode("ascii")


def unprotect_secret(token: str) -> str:
    if not token:
        return ""
    if token.startswith("dpapi:v1:"):
        try:
            raw = base64.b64decode(token[len("dpapi:v1:") :])
            return _dpapi(raw, False).decode("utf-8")
        except Exception as exc:
            raise SyncError(
                "No se pudo descifrar un secreto guardado (DPAPI). Vuelve a ingresar la credencial."
            ) from exc
    if token.startswith("b64:"):
        try:
            return base64.b64decode(token[4:]).decode("utf-8")
        except Exception as exc:
            raise SyncError("Secreto guardado inválido.") from exc
    return ""


# ---------------------------------------------------------------------------
# Configuración y copias locales
# ---------------------------------------------------------------------------


def default_config() -> dict:
    return {
        "enabled": False,
        "provider": "",
        "folder": DEFAULT_FOLDER,
        "gdrive": {"client_id": "", "client_secret": "", "refresh_token": "", "account": ""},
        "onedrive": {"client_id": "", "tenant": "common", "refresh_token": "", "account": ""},
        "webdav": {"url": "", "username": "", "password": ""},
    }


def _merge_config(raw: object) -> dict:
    cfg = default_config()
    if isinstance(raw, dict):
        for key in ("enabled", "provider", "folder"):
            if key in raw:
                cfg[key] = raw[key]
        for section in ("gdrive", "onedrive", "webdav"):
            incoming = raw.get(section)
            if isinstance(incoming, dict):
                for key in cfg[section]:
                    if key in incoming:
                        cfg[section][key] = incoming[key]
    cfg["enabled"] = bool(cfg.get("enabled"))
    cfg["provider"] = str(cfg.get("provider") or "")
    cfg["folder"] = str(cfg.get("folder") or DEFAULT_FOLDER)
    for section in ("gdrive", "onedrive", "webdav"):
        for key, value in list(cfg[section].items()):
            cfg[section][key] = str(value or "")
    if not cfg["onedrive"]["tenant"]:
        cfg["onedrive"]["tenant"] = "common"
    return cfg


def config_path_for(vault_path: Path) -> Path:
    return Path(vault_path).parent / CONFIG_NAME


def load_config(vault_path: Path) -> dict:
    path = config_path_for(vault_path)
    if not path.exists():
        return default_config()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default_config()
    return _merge_config(raw)


def save_config(vault_path: Path, cfg: dict) -> None:
    path = config_path_for(vault_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(cfg, ensure_ascii=False, indent=2).encode("utf-8")
    fd, tmp_name = tempfile.mkstemp(prefix="sync_", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.replace(tmp_name, path)
        except PermissionError:
            path.write_bytes(Path(tmp_name).read_bytes())
            os.remove(tmp_name)
    except Exception:
        if os.path.exists(tmp_name):
            try:
                os.remove(tmp_name)
            except OSError:
                pass
        raise
    lock_file_acl(path)


def validate_folder_name(name: str) -> str:
    cleaned = (name or "").strip()
    if not cleaned:
        raise SyncSetupError("El nombre de la carpeta en la nube es obligatorio.")
    if len(cleaned) > 80:
        raise SyncSetupError("El nombre de la carpeta no puede superar 80 caracteres.")
    bad = set('\\/:*?"<>|')
    if any(ch in bad for ch in cleaned) or cleaned in (".", "..") or cleaned.startswith("."):
        raise SyncSetupError(
            "El nombre de la carpeta no puede contener \\ / : * ? \" < > | ni empezar por punto."
        )
    if any(ord(ch) < 32 for ch in cleaned):
        raise SyncSetupError("El nombre de la carpeta contiene caracteres de control.")
    return cleaned


def local_backups_dir(vault_path: Path) -> Path:
    return Path(vault_path).parent / BACKUPS_DIR


def list_local_backups(vault_path: Path) -> list[Path]:
    folder = local_backups_dir(vault_path)
    if not folder.is_dir():
        return []
    return sorted((p for p in folder.iterdir() if p.is_file() and p.suffix.lower() == ".bin"), key=lambda p: p.name)


def latest_local_backup(vault_path: Path) -> Path | None:
    backups = list_local_backups(vault_path)
    return backups[-1] if backups else None


def create_local_backup(vault_path: Path, data: bytes | None = None, prefix: str = "vault") -> Path:
    """Crea una copia cifrada nueva; nunca sobrescribe una copia existente."""
    vault_path = Path(vault_path)
    if data is None:
        data = vault_path.read_bytes()
    if not data:
        raise SyncError("No hay datos del vault para respaldar.")
    folder = local_backups_dir(vault_path)
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    for idx in range(1, 1000):
        name = f"{prefix}_{stamp}.bin" if idx == 1 else f"{prefix}_{stamp}_{idx}.bin"
        dest = folder / name
        try:
            with open(dest, "xb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
        except FileExistsError:
            continue
        lock_file_acl(dest)
        return dest
    raise SyncError("No se pudo generar un nombre único para la copia de seguridad.")


def unique_remote_backup_name(prefix: str = "vault_remoto") -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    return f"{prefix}_{stamp}_{secrets.token_hex(3)}.bin"


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------


@dataclass
class HttpResponse:
    status: int
    headers: dict[str, str]
    body: bytes

    def json(self):
        try:
            return json.loads(self.body.decode("utf-8")) if self.body else {}
        except Exception as exc:
            raise SyncError("El servidor devolvió una respuesta que no es JSON válido.") from exc


class HttpTransport:
    """Cliente HTTP mínimo sobre urllib; los errores HTTP se devuelven como respuesta."""

    def request(
        self,
        method: str,
        url: str,
        headers: dict[str, str] | None = None,
        data: bytes | None = None,
        timeout: int = 30,
    ) -> HttpResponse:
        hdrs = dict(headers or {})
        hdrs.setdefault("User-Agent", USER_AGENT)
        req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                body = resp.read()
                return HttpResponse(
                    int(resp.status),
                    {str(k).lower(): str(v) for k, v in resp.headers.items()},
                    body,
                )
        except urllib.error.HTTPError as exc:
            try:
                try:
                    body = exc.read()
                except Exception:
                    body = b""
                hdrs_in = {str(k).lower(): str(v) for k, v in (exc.headers.items() if exc.headers else [])}
                return HttpResponse(int(exc.code), hdrs_in, body)
            finally:
                try:
                    exc.close()
                except Exception:
                    pass
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            raise SyncError(f"Sin conexión con el servicio: {reason}") from exc



# ---------------------------------------------------------------------------
# OAuth: Google Drive
# ---------------------------------------------------------------------------


def _oauth_error_text(resp: HttpResponse) -> str:
    try:
        data = resp.json()
    except SyncError:
        return resp.body[:240].decode("utf-8", "replace").strip()
    if isinstance(data, dict):
        desc = data.get("error_description")
        if desc:
            return str(desc)
        err = data.get("error")
        if isinstance(err, dict):
            return str(err.get("message") or err)
        if err:
            return str(err)
    return resp.body[:240].decode("utf-8", "replace").strip()


def google_authorize(
    client_id: str,
    client_secret: str,
    http: HttpTransport | None = None,
    open_browser: Callable[[str], object] | None = None,
    timeout: int = 240,
) -> dict:
    """Flujo OAuth de app de escritorio con redirección loopback y PKCE."""
    client_id = client_id.strip()
    client_secret = client_secret.strip()
    if not client_id or not client_secret:
        raise SyncSetupError("Google Drive requiere el ID de cliente y el secreto de cliente OAuth.")
    http = http or HttpTransport()
    open_browser = open_browser or webbrowser.open

    verifier = secrets.token_urlsafe(64)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest())
        .rstrip(b"=")
        .decode("ascii")
    )
    state = secrets.token_urlsafe(24)
    result: dict[str, str | bool] = {"done": False}
    result_lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            parsed = urllib.parse.urlsplit(self.path)
            params = urllib.parse.parse_qs(parsed.query)
            if "code" in params or "error" in params:
                with result_lock:
                    result["done"] = True
                    result["code"] = (params.get("code") or [""])[0]
                    result["state"] = (params.get("state") or [""])[0]
                    result["error"] = (params.get("error") or [""])[0]
                body = (
                    "<html><body style='font-family:Segoe UI,Arial;background:#1b1c24;color:#eef0f5;"
                    "padding:40px'><h2>MemoryVault</h2><p>Autorización recibida. Ya puedes cerrar "
                    "esta ventana y volver a la aplicación.</p></body></html>"
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                try:
                    self.wfile.write(body)
                except OSError:
                    pass
            else:
                self.send_response(404)
                self.end_headers()

        def log_message(self, *_args):
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    port = int(server.server_address[1])
    redirect_uri = f"http://127.0.0.1:{port}/"
    params = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": GOOGLE_SCOPE,
        "access_type": "offline",
        "prompt": "consent",
        "include_granted_scopes": "true",
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    auth_url = f"{GOOGLE_AUTH_URL}?{urllib.parse.urlencode(params)}"
    try:
        try:
            open_browser(auth_url)
        except Exception:
            pass
        deadline = time.monotonic() + timeout
        while True:
            with result_lock:
                if result.get("done"):
                    break
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise SyncError("Tiempo de espera agotado esperando la autorización de Google.")
            server.timeout = min(0.5, max(remaining, 0.05))
            server.handle_request()
    finally:
        server.server_close()

    if result.get("error"):
        raise SyncError(f"Google rechazó la autorización: {result.get('error')}")
    if result.get("state") != state:
        raise SyncError("La respuesta de autorización de Google no coincide con la solicitud.")
    code = str(result.get("code") or "")
    if not code:
        raise SyncError("Google no devolvió un código de autorización.")
    form = {
        "code": code,
        "client_id": client_id,
        "client_secret": client_secret,
        "redirect_uri": redirect_uri,
        "grant_type": "authorization_code",
        "code_verifier": verifier,
    }
    resp = http.request(
        "POST",
        GOOGLE_TOKEN_URL,
        {"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
        urllib.parse.urlencode(form).encode("ascii"),
        timeout=30,
    )
    if resp.status != 200:
        raise SyncError(f"Google Drive no entregó el token: {_oauth_error_text(resp)}")
    data = resp.json()
    if not data.get("refresh_token"):
        raise SyncError(
            "Google no devolvió un refresh_token. Revoca el acceso de MemoryVault en tu cuenta "
            "de Google e inténtalo de nuevo."
        )
    return data


# ---------------------------------------------------------------------------
# Proveedores
# ---------------------------------------------------------------------------


class CloudProvider:
    """Interfaz de proveedor. Por diseño NO existe ningún método de borrado remoto."""

    service_label = "Nube"

    def ensure_structure(self) -> None:
        raise NotImplementedError

    def upload_current(self, data: bytes) -> None:
        raise NotImplementedError

    def upload_backup(self, filename: str, data: bytes) -> bool:
        """Crea una copia nueva. Si el nombre ya existe no la sobrescribe."""
        raise NotImplementedError

    def download_current(self) -> bytes | None:
        raise NotImplementedError

    def test_connection(self) -> str:
        self.ensure_structure()
        return f"Conexión correcta con {self.service_label}; carpeta lista."


class GoogleDriveProvider(CloudProvider):
    service_label = "Google Drive"

    def __init__(
        self,
        client_id: str,
        client_secret: str,
        refresh_token: str,
        folder: str = DEFAULT_FOLDER,
        http: HttpTransport | None = None,
    ) -> None:
        if not client_id or not client_secret or not refresh_token:
            raise SyncSetupError("Google Drive no está conectado. Configura las credenciales y pulsa Conectar.")
        self.client_id = client_id
        self.client_secret = client_secret
        self.refresh_token = refresh_token
        self.folder = validate_folder_name(folder)
        self.http = http or HttpTransport()
        self._token = ""
        self._token_expiry = 0.0
        self._folder_id = ""
        self._backups_id = ""

    def _refresh_token(self) -> None:
        form = {
            "client_id": self.client_id,
            "client_secret": self.client_secret,
            "refresh_token": self.refresh_token,
            "grant_type": "refresh_token",
        }
        resp = self.http.request(
            "POST",
            GOOGLE_TOKEN_URL,
            {"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
            urllib.parse.urlencode(form).encode("ascii"),
            timeout=30,
        )
        if resp.status != 200:
            raise SyncError(
                "Google Drive: no se pudo renovar la autorización. Vuelve a conectar la cuenta. "
                f"({_oauth_error_text(resp)})"
            )
        data = resp.json()
        token = str(data.get("access_token") or "")
        if not token:
            raise SyncError("Google Drive no devolvió access_token.")
        self._token = token
        self._token_expiry = time.monotonic() + max(int(data.get("expires_in", 3600)) - 60, 30)
        if data.get("refresh_token"):
            self.refresh_token = str(data["refresh_token"])

    def _get_token(self, force: bool = False) -> str:
        if force or not self._token or time.monotonic() >= self._token_expiry:
            self._refresh_token()
        return self._token

    def _request(self, method: str, url: str, headers: dict | None = None, data: bytes | None = None) -> HttpResponse:
        for attempt in range(2):
            token = self._get_token(force=attempt > 0)
            hdrs = dict(headers or {})
            hdrs["Authorization"] = f"Bearer {token}"
            resp = self.http.request(method, url, hdrs, data, timeout=45)
            if resp.status == 401 and attempt == 0:
                continue
            return resp
        return resp

    @staticmethod
    def _check(resp: HttpResponse, action: str) -> HttpResponse:
        if 200 <= resp.status < 300:
            return resp
        detail = ""
        try:
            data = resp.json()
            err = data.get("error") if isinstance(data, dict) else None
            if isinstance(err, dict):
                detail = str(err.get("message") or "")
            elif err:
                detail = str(err)
        except SyncError:
            pass
        if not detail:
            detail = resp.body[:240].decode("utf-8", "replace").strip()
        raise SyncError(f"Google Drive ({action}): HTTP {resp.status}" + (f" - {detail}" if detail else ""))

    @staticmethod
    def _escape_query(value: str) -> str:
        return value.replace("\\", "\\\\").replace("'", "\\'")

    def _find_child(self, parent_id: str, name: str, folder_only: bool = False) -> dict | None:
        clauses = [
            f"name = '{self._escape_query(name)}'",
            "trashed = false",
            f"'{parent_id}' in parents",
        ]
        if folder_only:
            clauses.append(f"mimeType = '{GOOGLE_FOLDER_MIME}'")
        params = {
            "q": " and ".join(clauses),
            "fields": "files(id,name,mimeType)",
            "pageSize": "10",
            "supportsAllDrives": "true",
            "includeItemsFromAllDrives": "true",
        }
        resp = self._request("GET", f"{GOOGLE_DRIVE_API}/files?{urllib.parse.urlencode(params)}")
        self._check(resp, "buscar archivo")
        files = resp.json().get("files") or []
        return files[0] if files else None

    def _create_folder(self, name: str, parent_id: str | None) -> str:
        meta: dict = {"name": name, "mimeType": GOOGLE_FOLDER_MIME}
        if parent_id:
            meta["parents"] = [parent_id]
        body = json.dumps(meta).encode("utf-8")
        resp = self._request(
            "POST",
            f"{GOOGLE_DRIVE_API}/files?fields=id,name&supportsAllDrives=true",
            {"Content-Type": "application/json; charset=UTF-8"},
            body,
        )
        self._check(resp, "crear carpeta")
        folder_id = str(resp.json().get("id") or "")
        if not folder_id:
            raise SyncError("Google Drive no devolvió el ID de la carpeta creada.")
        return folder_id

    def _ensure_folder(self, name: str, parent_id: str | None) -> str:
        found = self._find_child(parent_id or "root", name, folder_only=True)
        if found and found.get("id"):
            return str(found["id"])
        return self._create_folder(name, parent_id)

    def ensure_structure(self) -> None:
        self._folder_id = self._ensure_folder(self.folder, None)
        self._backups_id = self._ensure_folder(BACKUPS_DIR, self._folder_id)

    def _upload_multipart(self, name: str, parent_id: str, data: bytes, existing_id: str | None = None) -> str:
        boundary = "mv_" + secrets.token_hex(12)
        metadata = {"name": name}
        if existing_id is None:
            metadata["parents"] = [parent_id]
        meta_bytes = json.dumps(metadata).encode("utf-8")
        body = (
            f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n".encode("ascii")
            + meta_bytes
            + f"\r\n--{boundary}\r\nContent-Type: application/octet-stream\r\n\r\n".encode("ascii")
            + data
            + f"\r\n--{boundary}--\r\n".encode("ascii")
        )
        if existing_id is None:
            url = f"{GOOGLE_DRIVE_UPLOAD}/files?uploadType=multipart&fields=id,name&supportsAllDrives=true"
        else:
            url = (
                f"{GOOGLE_DRIVE_UPLOAD}/files/{urllib.parse.quote(existing_id, safe='')}"
                "?uploadType=multipart&fields=id,name&supportsAllDrives=true"
            )
        method = "POST" if existing_id is None else "PATCH"  # Drive v3: crear=POST, actualizar=PATCH
        resp = self._request(
            method,
            url,
            {"Content-Type": f"multipart/related; boundary={boundary}"},
            body,
        )
        self._check(resp, "subir archivo")
        return str(resp.json().get("id") or "")

    def upload_current(self, data: bytes) -> None:
        if not self._folder_id:
            self.ensure_structure()
        existing = self._find_child(self._folder_id, CURRENT_NAME)
        self._upload_multipart(CURRENT_NAME, self._folder_id, data, existing.get("id") if existing else None)

    def upload_backup(self, filename: str, data: bytes) -> bool:
        if not self._backups_id:
            self.ensure_structure()
        existing = self._find_child(self._backups_id, filename)
        if existing:
            return False
        self._upload_multipart(filename, self._backups_id, data)
        return True

    def download_current(self) -> bytes | None:
        if not self._folder_id:
            self.ensure_structure()
        existing = self._find_child(self._folder_id, CURRENT_NAME)
        if not existing:
            return None
        file_id = urllib.parse.quote(str(existing.get("id") or ""), safe="")
        resp = self._request(
            "GET",
            f"{GOOGLE_DRIVE_API}/files/{file_id}?alt=media&supportsAllDrives=true",
        )
        if resp.status in (404, 410):
            return None
        self._check(resp, "descargar vault.bin")
        return resp.body


# ---------------------------------------------------------------------------
# OAuth: Microsoft OneDrive (flujo de código de dispositivo)
# ---------------------------------------------------------------------------


def _validated_tenant(tenant: str) -> str:
    cleaned = (tenant or "common").strip() or "common"
    if any(not (ch.isalnum() or ch in ".-_") for ch in cleaned):
        raise SyncSetupError("El inquilino (tenant) de Microsoft solo admite letras, números, puntos y guiones.")
    return cleaned


def microsoft_device_start(client_id: str, tenant: str, http: HttpTransport | None = None) -> dict:
    client_id = (client_id or "").strip()
    if not client_id:
        raise SyncSetupError("Microsoft OneDrive requiere el ID de aplicación (client ID).")
    http = http or HttpTransport()
    url = f"https://login.microsoftonline.com/{urllib.parse.quote(_validated_tenant(tenant))}/oauth2/v2.0/devicecode"
    form = {"client_id": client_id, "scope": MS_SCOPE}
    resp = http.request(
        "POST",
        url,
        {"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
        urllib.parse.urlencode(form).encode("ascii"),
        timeout=30,
    )
    if resp.status != 200:
        raise SyncError(f"Microsoft no inició el código de dispositivo: {_oauth_error_text(resp)}")
    data = resp.json()
    for key in ("device_code", "user_code", "verification_uri"):
        if not data.get(key):
            raise SyncError("Respuesta incompleta de Microsoft al iniciar la conexión.")
    return data


def microsoft_device_poll(
    client_id: str,
    tenant: str,
    flow: dict,
    http: HttpTransport | None = None,
    cancel_event: threading.Event | None = None,
) -> dict:
    http = http or HttpTransport()
    url = f"https://login.microsoftonline.com/{urllib.parse.quote(_validated_tenant(tenant))}/oauth2/v2.0/token"
    interval = max(int(flow.get("interval", 5) or 5), 1)
    deadline = time.monotonic() + max(int(flow.get("expires_in", 900) or 900), 30)
    while True:
        if cancel_event is not None and cancel_event.is_set():
            raise SyncError("Conexión cancelada.")
        if time.monotonic() >= deadline:
            raise SyncError("El código de dispositivo expiró. Intenta conectar de nuevo.")
        form = {
            "client_id": client_id.strip(),
            "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
            "device_code": str(flow.get("device_code") or ""),
        }
        resp = http.request(
            "POST",
            url,
            {"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
            urllib.parse.urlencode(form).encode("ascii"),
            timeout=30,
        )
        if resp.status == 200:
            data = resp.json()
            if not data.get("access_token"):
                raise SyncError("Microsoft no devolvió un token de acceso.")
            if not data.get("refresh_token"):
                raise SyncError(
                    "Microsoft no devolvió refresh_token. Verifica que la app registrada permita "
                    "flujos de cliente público y el permiso offline_access."
                )
            return data
        try:
            data = resp.json()
        except SyncError:
            data = {}
        error = str(data.get("error") or "")
        if error == "authorization_pending":
            # Espera interrumpible para poder cancelar al cerrar el diálogo.
            end_wait = time.monotonic() + interval
            while time.monotonic() < end_wait:
                if cancel_event is not None and cancel_event.is_set():
                    raise SyncError("Conexión cancelada.")
                time.sleep(min(0.25, max(end_wait - time.monotonic(), 0.0)))
            continue
        if error == "slow_down":
            interval += 5
            continue
        desc = _oauth_error_text(resp)
        if error in ("expired_token", "access_denied", "authorization_declined", "bad_verification_code"):
            raise SyncError(f"Microsoft rechazó la conexión: {desc}")
        raise SyncError(f"Microsoft no entregó el token: {desc or 'HTTP ' + str(resp.status)}")


class OneDriveProvider(CloudProvider):
    service_label = "Microsoft OneDrive"

    def __init__(
        self,
        client_id: str,
        tenant: str,
        refresh_token: str,
        folder: str = DEFAULT_FOLDER,
        http: HttpTransport | None = None,
    ) -> None:
        if not client_id or not refresh_token:
            raise SyncSetupError("Microsoft OneDrive no está conectado. Configura el ID y pulsa Conectar.")
        self.client_id = client_id.strip()
        self.tenant = _validated_tenant(tenant)
        self.refresh_token = refresh_token
        self.folder = validate_folder_name(folder)
        self.http = http or HttpTransport()
        self._token = ""
        self._token_expiry = 0.0

    def _refresh_token(self) -> None:
        url = f"https://login.microsoftonline.com/{urllib.parse.quote(self.tenant)}/oauth2/v2.0/token"
        form = {
            "client_id": self.client_id,
            "grant_type": "refresh_token",
            "refresh_token": self.refresh_token,
            "scope": MS_SCOPE,
        }
        resp = self.http.request(
            "POST",
            url,
            {"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
            urllib.parse.urlencode(form).encode("ascii"),
            timeout=30,
        )
        if resp.status != 200:
            raise SyncError(
                "Microsoft OneDrive: no se pudo renovar la autorización. Vuelve a conectar la cuenta. "
                f"({_oauth_error_text(resp)})"
            )
        data = resp.json()
        token = str(data.get("access_token") or "")
        if not token:
            raise SyncError("Microsoft no devolvió access_token.")
        self._token = token
        self._token_expiry = time.monotonic() + max(int(data.get("expires_in", 3600)) - 60, 30)
        if data.get("refresh_token"):
            self.refresh_token = str(data["refresh_token"])

    def _get_token(self, force: bool = False) -> str:
        if force or not self._token or time.monotonic() >= self._token_expiry:
            self._refresh_token()
        return self._token

    def _request(self, method: str, url: str, headers: dict | None = None, data: bytes | None = None) -> HttpResponse:
        for attempt in range(2):
            token = self._get_token(force=attempt > 0)
            hdrs = dict(headers or {})
            hdrs["Authorization"] = f"Bearer {token}"
            resp = self.http.request(method, url, hdrs, data, timeout=45)
            if resp.status == 401 and attempt == 0:
                continue
            return resp
        return resp

    @staticmethod
    def _check(resp: HttpResponse, action: str) -> HttpResponse:
        if 200 <= resp.status < 300:
            return resp
        detail = ""
        try:
            data = resp.json()
            err = data.get("error") if isinstance(data, dict) else None
            if isinstance(err, dict):
                detail = str(err.get("message") or "")
            elif err:
                detail = str(err)
        except SyncError:
            pass
        if not detail:
            detail = resp.body[:240].decode("utf-8", "replace").strip()
        raise SyncError(f"OneDrive ({action}): HTTP {resp.status}" + (f" - {detail}" if detail else ""))

    @staticmethod
    def _path(folder: str, *parts: str) -> str:
        segments = [folder, *parts]
        return "/".join(urllib.parse.quote(seg, safe="") for seg in segments)

    def _item_url(self, *parts: str) -> str:
        return f"{GRAPH_API}/me/drive/root:/{self._path(self.folder, *parts)}"

    def _content_url(self, *parts: str) -> str:
        return f"{self._item_url(*parts)}:/content"

    def _get_folder(self, parts: tuple[str, ...], parent_id: str | None) -> str:
        folder_name = parts[-1] if parts else self.folder
        url = f"{self._item_url(*parts)}?$select=id,name,folder"
        resp = self._request("GET", url)
        if resp.status == 200:
            data = resp.json()
            if "folder" not in data:
                raise SyncError(f"OneDrive: '{folder_name}' existe pero no es una carpeta.")
            return str(data.get("id") or "")
        if resp.status != 404:
            self._check(resp, "buscar carpeta")
        meta = {"name": folder_name, "folder": {}, "@microsoft.graph.conflictBehavior": "fail"}
        if parent_id is None:
            create_url = f"{GRAPH_API}/me/drive/root/children"
        else:
            create_url = f"{GRAPH_API}/me/drive/items/{urllib.parse.quote(parent_id, safe='')}/children"
        created = self._request(
            "POST",
            create_url,
            {"Content-Type": "application/json"},
            json.dumps(meta).encode("utf-8"),
        )
        if created.status in (200, 201):
            return str(created.json().get("id") or "")
        if created.status == 409:
            retry = self._request("GET", url)
            self._check(retry, "buscar carpeta")
            data = retry.json()
            if "folder" not in data:
                raise SyncError(f"OneDrive: '{folder_name}' existe pero no es una carpeta.")
            return str(data.get("id") or "")
        self._check(created, "crear carpeta")
        raise SyncError("OneDrive no devolvió la carpeta creada.")

    def ensure_structure(self) -> None:
        folder_id = self._get_folder((), None)
        self._get_folder((BACKUPS_DIR,), folder_id)

    def upload_current(self, data: bytes) -> None:
        resp = self._request(
            "PUT",
            self._content_url(CURRENT_NAME),
            {"Content-Type": "application/octet-stream"},
            data,
        )
        self._check(resp, "subir vault.bin")

    def upload_backup(self, filename: str, data: bytes) -> bool:
        check = self._request("GET", self._item_url(BACKUPS_DIR, filename) + "?$select=id,name")
        if check.status == 200:
            return False
        if check.status not in (404, 410):
            self._check(check, "verificar copia")
        resp = self._request(
            "PUT",
            self._content_url(BACKUPS_DIR, filename),
            {"Content-Type": "application/octet-stream"},
            data,
        )
        self._check(resp, "crear copia")
        return True

    def download_current(self) -> bytes | None:
        resp = self._request("GET", self._content_url(CURRENT_NAME))
        if resp.status in (404, 410):
            return None
        self._check(resp, "descargar vault.bin")
        return resp.body


# ---------------------------------------------------------------------------
# WebDAV (Nextcloud / ownCloud / otros)
# ---------------------------------------------------------------------------


class WebDavProvider(CloudProvider):
    service_label = "WebDAV"

    def __init__(
        self,
        base_url: str,
        username: str,
        password: str,
        folder: str = DEFAULT_FOLDER,
        http: HttpTransport | None = None,
    ) -> None:
        base_url = (base_url or "").strip()
        username = (username or "").strip()
        if not base_url or not username or not password:
            raise SyncSetupError("WebDAV requiere URL, usuario y contraseña o contraseña de aplicación.")
        parsed = urllib.parse.urlsplit(base_url)
        if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
            raise SyncSetupError("La URL WebDAV debe empezar por http:// o https:// e incluir el servidor.")
        if parsed.query or parsed.fragment:
            raise SyncSetupError("La URL WebDAV no debe incluir parámetros de consulta ni fragmentos.")
        self.base_url = base_url.rstrip("/")
        self.username = username
        self.password = password
        self.folder = validate_folder_name(folder)
        self.http = http or HttpTransport()
        token = base64.b64encode(f"{username}:{password}".encode("utf-8")).decode("ascii")
        self._auth = f"Basic {token}"
        self._folder_url = f"{self.base_url}/{urllib.parse.quote(self.folder, safe='')}/"
        self._backups_url = f"{self._folder_url}{BACKUPS_DIR}/"

    def _request(self, method: str, url: str, headers: dict | None = None, data: bytes | None = None) -> HttpResponse:
        hdrs = {"Authorization": self._auth}
        if headers:
            hdrs.update(headers)
        return self.http.request(method, url, hdrs, data, timeout=45)

    @staticmethod
    def _check(resp: HttpResponse, action: str) -> HttpResponse:
        if 200 <= resp.status < 300:
            return resp
        detail = resp.body[:200].decode("utf-8", "replace").strip()
        raise SyncError(f"WebDAV ({action}): HTTP {resp.status}" + (f" - {detail}" if detail else ""))

    def _mkcol(self, url: str, label: str) -> None:
        if not url.endswith("/"):
            url += "/"
        resp = self._request("MKCOL", url)
        if resp.status in (200, 201, 204):
            return
        if resp.status == 405:
            return  # Ya existe (comportamiento habitual en servidores WebDAV)
        if resp.status == 409:
            raise SyncError(f"WebDAV: no existe la ruta base para crear '{label}'. Revisa la URL raíz.")
        self._check(resp, f"crear carpeta {label}")

    def ensure_structure(self) -> None:
        self._mkcol(self._folder_url, self.folder)
        self._mkcol(self._backups_url, BACKUPS_DIR)

    def upload_current(self, data: bytes) -> None:
        resp = self._request(
            "PUT",
            f"{self._folder_url}{CURRENT_NAME}",
            {"Content-Type": "application/octet-stream"},
            data,
        )
        self._check(resp, "subir vault.bin")

    def _exists(self, url: str) -> bool:
        resp = self._request("HEAD", url)
        if resp.status in (200, 204):
            return True
        if resp.status in (404, 410):
            return False
        if resp.status == 405:
            prop = self._request("PROPFIND", url, {"Depth": "0"})
            if prop.status == 207:
                return True
            if prop.status in (404, 410):
                return False
            self._check(prop, "consultar archivo")
        self._check(resp, "consultar archivo")
        return False

    def upload_backup(self, filename: str, data: bytes) -> bool:
        url = f"{self._backups_url}{urllib.parse.quote(filename, safe='')}"
        if self._exists(url):
            return False
        resp = self._request("PUT", url, {"Content-Type": "application/octet-stream"}, data)
        self._check(resp, "crear copia")
        return True

    def download_current(self) -> bytes | None:
        resp = self._request("GET", f"{self._folder_url}{CURRENT_NAME}")
        if resp.status in (404, 410):
            return None
        self._check(resp, "descargar vault.bin")
        return resp.body


# ---------------------------------------------------------------------------
# Fábrica de proveedores
# ---------------------------------------------------------------------------


def build_provider(cfg: dict, http: HttpTransport | None = None) -> CloudProvider:
    if not cfg.get("enabled"):
        raise SyncSetupError("La sincronización está desactivada.")
    provider = (cfg.get("provider") or "").strip()
    folder = validate_folder_name(str(cfg.get("folder") or DEFAULT_FOLDER))
    if provider == "gdrive":
        section = cfg.get("gdrive") or {}
        return GoogleDriveProvider(
            str(section.get("client_id") or "").strip(),
            unprotect_secret(str(section.get("client_secret") or "")),
            unprotect_secret(str(section.get("refresh_token") or "")),
            folder,
            http=http,
        )
    if provider == "onedrive":
        section = cfg.get("onedrive") or {}
        return OneDriveProvider(
            str(section.get("client_id") or "").strip(),
            str(section.get("tenant") or "common"),
            unprotect_secret(str(section.get("refresh_token") or "")),
            folder,
            http=http,
        )
    if provider == "webdav":
        section = cfg.get("webdav") or {}
        return WebDavProvider(
            str(section.get("url") or ""),
            str(section.get("username") or ""),
            unprotect_secret(str(section.get("password") or "")),
            folder,
            http=http,
        )
    raise SyncSetupError("Selecciona un proveedor de nube (Google Drive, Microsoft OneDrive o WebDAV).")


# ---------------------------------------------------------------------------
# Gestor de sincronización en segundo plano
# ---------------------------------------------------------------------------


class SyncManager:
    """Orquesta copias locales por acceso y la subida a la nube en un hilo aparte.

    - on_access(): crea SIEMPRE una copia local de la versión previa al ingreso y,
      si la nube está activa, encola su subida y la actualización de vault.bin.
    - notify_change(): encola la subida de los cambios guardados localmente.
    - No existe ninguna operación de borrado, ni local (las copias nunca se
      sobrescriben) ni remoto.
    """

    def __init__(self, vault_path: Path, http: HttpTransport | None = None) -> None:
        self.vault_path = Path(vault_path)
        self._http = http or HttpTransport()
        self._cond = threading.Condition()
        self._pending_update = False
        self._pending_access: list[Path] = []
        self._retry_access: list[Path] = []
        self._busy = False
        self._stopped = False
        self._thread: threading.Thread | None = None
        self._state = "disabled"
        self._message = ""
        self._last_sync: datetime | None = None
        self._cfg = load_config(self.vault_path)
        if self._is_enabled(self._cfg):
            self._state = "idle"

    @staticmethod
    def _is_enabled(cfg: dict) -> bool:
        return bool(cfg.get("enabled")) and bool((cfg.get("provider") or "").strip())

    def reload(self) -> dict:
        cfg = load_config(self.vault_path)
        with self._cond:
            self._cfg = cfg
            if not self._is_enabled(cfg):
                self._state = "disabled"
                self._message = ""
            elif self._state in ("disabled", "ok", "error"):
                self._state = "idle"
        return cfg

    def _ensure_worker_locked(self) -> None:
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._worker_loop, name="MemoryVaultSync", daemon=True)
            self._thread.start()

    def _enqueue_access_locked(self, backup_path: Path) -> None:
        if self._stopped or not self._is_enabled(self._cfg):
            return
        if self._retry_access:
            self._pending_access.extend(self._retry_access)
            self._retry_access.clear()
        self._pending_access.append(Path(backup_path))
        self._ensure_worker_locked()
        self._cond.notify_all()

    def on_access(self) -> Path:
        """Crea la copia local previa al ingreso y encola la copia en nube."""
        backup_path = create_local_backup(self.vault_path)
        with self._cond:
            self._cfg = load_config(self.vault_path)
            if self._is_enabled(self._cfg) and not self._stopped:
                self._enqueue_access_locked(backup_path)
                self._pending_update = True
                self._cond.notify_all()
        return backup_path

    def notify_change(self) -> None:
        """Solicita subir el vault actual tras un cambio local."""
        with self._cond:
            if self._stopped or not self._is_enabled(self._cfg):
                return
            if self._retry_access:
                self._pending_access.extend(self._retry_access)
                self._retry_access.clear()
            self._pending_update = True
            self._ensure_worker_locked()
            self._cond.notify_all()

    def sync_after_config(self) -> None:
        """Tras guardar la configuración: sube la última copia local y el vault actual."""
        cfg = self.reload()
        if not self._is_enabled(cfg):
            return
        latest = latest_local_backup(self.vault_path)
        with self._cond:
            if self._stopped:
                return
            if self._retry_access:
                self._pending_access.extend(self._retry_access)
                self._retry_access.clear()
            if latest is not None:
                self._pending_access.append(latest)
            self._pending_update = True
            self._ensure_worker_locked()
            self._cond.notify_all()

    def wait_idle(self, timeout: float = 30.0) -> bool:
        deadline = time.monotonic() + timeout
        with self._cond:
            while self._busy or self._pending_update or self._pending_access:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self._cond.wait(min(remaining, 0.25))
            return True

    def shutdown(self, timeout: float = 5.0) -> None:
        with self._cond:
            self._stopped = True
            worker = self._thread
            self._cond.notify_all()
        if worker is not None and worker.is_alive():
            worker.join(timeout)

    def _worker_loop(self) -> None:
        while True:
            with self._cond:
                while not self._stopped and not self._pending_update and not self._pending_access:
                    self._cond.wait()
                if self._stopped and not self._pending_update and not self._pending_access:
                    self._busy = False
                    self._cond.notify_all()
                    return
                access_paths = list(self._pending_access)
                self._pending_access.clear()
                do_update = self._pending_update
                self._pending_update = False
                self._busy = True
                if self._state != "disabled":
                    self._state = "syncing"
                self._cond.notify_all()

            try:
                cfg = load_config(self.vault_path)
                with self._cond:
                    self._cfg = cfg
                if not self._is_enabled(cfg):
                    with self._cond:
                        self._state = "disabled"
                        self._busy = False
                        self._cond.notify_all()
                    continue

                provider = build_provider(cfg, http=self._http)
                provider.ensure_structure()

                current_bytes = self.vault_path.read_bytes() if self.vault_path.exists() else b""
                if access_paths:
                    do_update = True
                    remote = provider.download_current()
                    remote_saved = False
                    for path in access_paths:
                        try:
                            data = Path(path).read_bytes()
                        except OSError:
                            continue
                        provider.upload_backup(Path(path).name, data)
                        if (
                            remote is not None
                            and remote != data
                            and remote != current_bytes
                            and not remote_saved
                        ):
                            provider.upload_backup(unique_remote_backup_name(), remote)
                            remote_saved = True
                if do_update and current_bytes:
                    provider.upload_current(current_bytes)

                with self._cond:
                    self._state = "ok"
                    self._message = ""
                    self._last_sync = datetime.now()
                    self._busy = False
                    self._cond.notify_all()
            except Exception as exc:
                with self._cond:
                    self._state = "error"
                    self._message = str(exc) or exc.__class__.__name__
                    self._busy = False
                    if access_paths:
                        self._retry_access.extend(access_paths)
                    self._cond.notify_all()

    def status(self) -> tuple[str, bool]:
        """Devuelve (texto de estado, es_error) para la interfaz."""
        cfg = self._cfg
        with self._cond:
            state = self._state
            message = self._message
            last = self._last_sync
            busy = self._busy
        if not self._is_enabled(cfg):
            return "Nube: desactivada", False
        if state == "error":
            short = message if len(message) <= 68 else message[:65] + "…"
            return f"Nube: error — {short}", True
        if busy or state == "syncing":
            return "Nube: sincronizando…", False
        if state == "ok" and last is not None:
            return f"Nube: al día {last.strftime('%H:%M')}", False
        return "Nube: pendiente", False

    def status_text(self) -> str:
        return self.status()[0]
