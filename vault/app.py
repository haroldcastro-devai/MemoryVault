"""Interfaz Windows: un usuario, primer registro de contraseña, CRUD de registros."""

from __future__ import annotations

import copy
import math
import os
import queue
import sys
import threading
import tkinter as tk
import tkinter.font as tkfont
import webbrowser
from pathlib import Path
from tkinter import messagebox, simpledialog, ttk
from urllib.parse import urlparse

from . import bookmarks as bookmarks_mod
from . import sync as sync_mod
from .crypto import VaultCryptoError
from .store import Bookmark, Record, Vault, default_vault_path


def _legacy_db_path() -> Path | None:
    """Ruta opcional de una base heredada para importar en el primer acceso."""
    env = os.environ.get("MEMORYVAULT_LEGACY_DB", "").strip()
    if not env:
        return None
    return Path(env).expanduser()

# Tema oscuro con acento amarillo (estilo ajustes de Windows 11 de la captura)
BG = "#1b1c24"
PANEL = "#252733"
TREE_BG = "#20222c"
INPUT = "#2d303d"
BORDER = "#363a4b"
FG = "#eef0f5"
MUTED = "#9499ac"
ACCENT = "#f2d53c"
ACCENT_HOVER = "#ffe158"
ACCENT_FG = "#1b1c22"
SELECT = "#363a4d"
DANGER = "#ff8a93"
DANGER_HOVER = "#3d3139"

FONT = ("Segoe UI", 9)
FONT_SMALL = ("Segoe UI", 8)
FONT_BOLD = ("Segoe UI", 9, "bold")
FONT_TITLE = ("Segoe UI Semibold", 14)


def _round_rect_points(x0: float, y0: float, x1: float, y1: float, radius: float, steps: int = 8) -> list[float]:
    """Puntos de un rect?ngulo con esquinas realmente redondeadas (arcos de circunferencia)."""
    r = max(min(radius, (x1 - x0) / 2, (y1 - y0) / 2), 0.0)
    corners = [
        (x1 - r, y0 + r, -90.0, 0.0),
        (x1 - r, y1 - r, 0.0, 90.0),
        (x0 + r, y1 - r, 90.0, 180.0),
        (x0 + r, y0 + r, 180.0, 270.0),
    ]
    pts: list[float] = []
    for cx, cy, a0, a1 in corners:
        for i in range(steps + 1):
            ang = math.radians(a0 + (a1 - a0) * i / steps)
            pts.extend((cx + r * math.cos(ang), cy + r * math.sin(ang)))
    return pts


class RoundedButton(tk.Canvas):
    """Botón plano con esquinas redondeadas y hover, dibujado en Canvas."""

    VARIANTS = {
        "accent": {"fill": ACCENT, "hover": ACCENT_HOVER, "fg": ACCENT_FG, "border": ACCENT},
        "secondary": {"fill": "#2f3240", "hover": "#3b3f52", "fg": FG, "border": "#3c4053"},
        "danger": {"fill": "#2f3240", "hover": DANGER_HOVER, "fg": DANGER, "border": "#473842"},
    }

    def __init__(
        self,
        parent: tk.Misc,
        text: str,
        command=None,
        variant: str = "secondary",
        width: int | None = None,
        height: int = 30,
        radius: int = 8,
        font: tuple = FONT_BOLD,
    ) -> None:
        self._parent_bg = parent.cget("bg")
        self._font = font
        measured = tkfont.Font(font=font).measure(text)
        req_width = width if width is not None else measured + 30
        super().__init__(
            parent,
            width=req_width,
            height=height,
            bg=self._parent_bg,
            highlightthickness=0,
            bd=0,
            takefocus=1,
            cursor="hand2",
        )
        self._text = text
        self._command = command
        self._variant = self.VARIANTS.get(variant, self.VARIANTS["secondary"])
        self._height = height
        self._radius = radius
        self._hover = False
        self._pressed = False
        self.bind("<Configure>", self._redraw)
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<ButtonPress-1>", self._on_press)
        self.bind("<ButtonRelease-1>", self._on_release)
        self.bind("<Return>", lambda _e: self._invoke())
        self.bind("<space>", lambda _e: self._invoke())
        self.bind("<FocusIn>", self._redraw)
        self.bind("<FocusOut>", self._redraw)

    def set_text(self, text: str) -> None:
        self._text = text
        self._redraw()

    def set_variant(self, variant: str) -> None:
        self._variant = self.VARIANTS.get(variant, self.VARIANTS["secondary"])
        self._redraw()

    def _dimensions(self) -> tuple[int, int]:
        w = self.winfo_width()
        h = self.winfo_height()
        if w <= 1:
            w = int(self.cget("width"))
        if h <= 1:
            h = self._height
        return max(w, 2), max(h, 2)

    def _redraw(self, _event=None) -> None:
        w, h = self._dimensions()
        style = self._variant
        fill = style["hover"] if (self._hover or self._pressed) else style["fill"]
        border = ACCENT if self.focus_get() is self else style["border"]
        self.delete("all")
        pts = _round_rect_points(1, 1, w - 1, h - 1, self._radius)
        self.create_polygon(pts, fill=fill, outline=border, width=1)
        self.create_text(w / 2, h / 2, text=self._text, fill=style["fg"], font=self._font)

    def _invoke(self) -> None:
        if self._command is not None:
            self._command()

    def _on_enter(self, _event=None) -> None:
        self._hover = True
        self._redraw()

    def _on_leave(self, _event=None) -> None:
        self._hover = False
        self._pressed = False
        self._redraw()

    def _on_press(self, _event=None) -> None:
        self._pressed = True
        self.focus_set()
        self._redraw()

    def _on_release(self, event) -> None:
        was_pressed = self._pressed
        self._pressed = False
        self._redraw()
        if was_pressed and 0 <= event.x <= self.winfo_width() and 0 <= event.y <= self.winfo_height():
            self._invoke()


class RoundedPanel(tk.Canvas):
    """Panel/recuadro con esquinas redondeadas y borde; expone `.body` para su contenido."""

    def __init__(
        self,
        parent: tk.Misc,
        radius: int = 14,
        fill: str = PANEL,
        border: str = BORDER,
        outer_bg: str | None = None,
        width: int = 1,
        height: int = 1,
    ) -> None:
        outer = outer_bg if outer_bg is not None else parent.cget("bg")
        super().__init__(parent, bg=outer, highlightthickness=0, bd=0, width=width, height=height)
        self._radius = radius
        self._fill = fill
        self._border = border
        self._inset = max(int(radius * 0.4) + 1, 2)
        self.body = tk.Frame(self, bg=fill)
        self._win = self.create_window(0, 0, window=self.body, anchor="nw")
        self.bind("<Configure>", self._on_configure)

    def set_border(self, color: str) -> None:
        if color != self._border:
            self._border = color
            self._draw(self.winfo_width(), self.winfo_height())

    def fit(self) -> None:
        self.body.update_idletasks()
        w = self.body.winfo_reqwidth() + 2 * self._inset
        h = self.body.winfo_reqheight() + 2 * self._inset
        self.configure(width=w, height=h)
        self._draw(w, h)

    def _on_configure(self, event) -> None:
        self._draw(event.width, event.height)

    def _draw(self, w: int, h: int) -> None:
        if w <= 4 or h <= 4:
            return
        self.delete("shape")
        pts = _round_rect_points(1, 1, w - 1, h - 1, self._radius)
        poly = self.create_polygon(pts, fill=self._fill, outline=self._border, width=1, tags="shape")
        self.tag_lower(poly)
        inset = self._inset
        self.coords(self._win, inset, inset)
        self.itemconfigure(self._win, width=max(w - 2 * inset, 1), height=max(h - 2 * inset, 1))


class RoundedEntry(tk.Canvas):
    """Campo de texto con borde redondeado; delega get/insert/delete/bind al Entry interno."""

    def __init__(
        self,
        parent: tk.Misc,
        textvariable: tk.StringVar | None = None,
        show: str = "",
        radius: int = 9,
        height: int = 28,
    ) -> None:
        outer = parent.cget("bg")
        super().__init__(parent, bg=outer, highlightthickness=0, bd=0, width=160, height=height)
        self._radius = radius
        self._height = height
        self._border = BORDER
        self._focused = False
        self.entry = tk.Entry(
            self,
            textvariable=textvariable,
            show=show,
            bg=INPUT,
            fg=FG,
            insertbackground=FG,
            disabledbackground=INPUT,
            relief="flat",
            bd=0,
            highlightthickness=0,
            font=FONT,
        )
        self._win = self.create_window(0, 0, window=self.entry, anchor="nw")
        tk.Canvas.bind(self, "<Configure>", self._on_configure)
        tk.Canvas.bind(self, "<Button-1>", lambda _e: self.focus_set())
        self.entry.bind("<FocusIn>", self._on_focus_in, add="+")
        self.entry.bind("<FocusOut>", self._on_focus_out, add="+")

    def _on_configure(self, event) -> None:
        self._draw(event.width, event.height)

    def _draw(self, w: int, h: int) -> None:
        if w <= 4 or h <= 4:
            return
        tk.Canvas.delete(self, "shape")
        color = ACCENT if self._focused else self._border
        pts = _round_rect_points(1, 1, w - 1, h - 1, self._radius)
        poly = self.create_polygon(pts, fill=INPUT, outline=color, width=1, tags="shape")
        self.tag_lower(poly)
        self.coords(self._win, 8, 2)
        self.itemconfigure(self._win, width=max(w - 16, 1), height=max(h - 4, 1))

    def _on_focus_in(self, _event=None) -> None:
        self._focused = True
        self._draw(self.winfo_width(), self.winfo_height())

    def _on_focus_out(self, _event=None) -> None:
        self._focused = False
        self._draw(self.winfo_width(), self.winfo_height())

    def get(self) -> str:
        return self.entry.get()

    def insert(self, index, text: str) -> None:
        self.entry.insert(index, text)

    def delete(self, first, last=None) -> None:
        if last is None:
            self.entry.delete(first)
        else:
            self.entry.delete(first, last)

    def focus_set(self) -> None:
        self.entry.focus_set()

    def configure(self, **kwargs):
        show = kwargs.pop("show", None)
        if show is not None:
            self.entry.configure(show=show)
        if kwargs:
            return super().configure(**kwargs)
        return None

    def bind(self, sequence=None, func=None, add=None):
        return self.entry.bind(sequence, func, add)


class SyncLogo(tk.Canvas):
    """Logo de sincronización: insignia redondeada con una nube y flechas circulares."""

    def __init__(self, parent: tk.Misc, size: int = 46) -> None:
        bg = parent.cget("bg")
        super().__init__(parent, width=size, height=size, bg=bg, highlightthickness=0, bd=0)
        self._size = size
        self._draw()

    def _draw(self) -> None:
        s = float(self._size)
        # Insignia redondeada oscura con borde amarillo
        badge = _round_rect_points(1, 1, s - 1, s - 1, s * 0.26)
        self.create_polygon(badge, fill="#2f3240", outline=ACCENT, width=1)
        # Silueta de nube (círculos y base unidos, sin contorno)
        k = s / 46.0
        self.create_oval(9 * k, 20 * k, 23 * k, 34 * k, fill=ACCENT, outline="")
        self.create_oval(14 * k, 12 * k, 32 * k, 30 * k, fill=ACCENT, outline="")
        self.create_oval(26 * k, 19 * k, 38 * k, 32 * k, fill=ACCENT, outline="")
        base = _round_rect_points(11 * k, 23 * k, 35 * k, 34 * k, 5 * k)
        self.create_polygon(base, fill=ACCENT, outline="")
        # Flechas horizontales opuestas: subida y bajada (sincronización)
        aw = 4.6 * k
        ah = 5.4 * k
        ay = 2.2 * k
        self.create_line(
            14.5 * k, 24.4 * k, 31.0 * k, 24.4 * k,
            fill=ACCENT_FG, width=2, arrow="last", arrowshape=(aw, ah, ay), capstyle="round"
        )
        self.create_line(
            31.5 * k, 30.6 * k, 15.0 * k, 30.6 * k,
            fill=ACCENT_FG, width=2, arrow="last", arrowshape=(aw, ah, ay), capstyle="round"
        )


class BookmarkLogo(tk.Canvas):
    """Logo de marcadores: insignia redondeada con una cinta de marcador amarilla."""

    def __init__(self, parent: tk.Misc, size: int = 46) -> None:
        bg = parent.cget("bg")
        super().__init__(parent, width=size, height=size, bg=bg, highlightthickness=0, bd=0)
        self._size = size
        self._draw()

    def _draw(self) -> None:
        s = float(self._size)
        badge = _round_rect_points(1, 1, s - 1, s - 1, s * 0.26)
        self.create_polygon(badge, fill="#2f3240", outline=ACCENT, width=1)
        k = s / 46.0
        # Cinta de marcador con muesca inferior
        ribbon = [
            15 * k, 10 * k,
            31 * k, 10 * k,
            31 * k, 36 * k,
            23 * k, 30 * k,
            15 * k, 36 * k,
        ]
        self.create_polygon(ribbon, fill=ACCENT, outline="")
        # Línea interior para dar detalle de página guardada
        self.create_line(19 * k, 16 * k, 27 * k, 16 * k, fill=ACCENT_FG, width=2, capstyle="round")
        self.create_line(19 * k, 21 * k, 27 * k, 21 * k, fill=ACCENT_FG, width=2, capstyle="round")


class MemoryVaultApp(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("MemoryVault")
        width, height = 840, 540
        x = max((self.winfo_screenwidth() - width) // 2, 0)
        y = max((self.winfo_screenheight() - height) // 2, 0)
        self.geometry(f"{width}x{height}+{x}+{y}")
        self.minsize(720, 460)
        self.overrideredirect(True)
        self.configure(bg=BG, highlightthickness=1, highlightbackground=BORDER, highlightcolor=BORDER)
        self.vault = Vault(default_vault_path())
        self.sync = sync_mod.SyncManager(self.vault.path)
        self.selected_id: int | None = None
        self._show_password = False
        self._after_ids: list[str] = []
        self._drag_offset: tuple[int, int] | None = None
        self._sync_drag_offset: tuple[int, int] | None = None
        self._sync_status_poll_id: str | None = None
        self._sync_dialog: tk.Toplevel | None = None
        self._sync_dialog_poll_id: str | None = None
        self._sync_busy = False
        self._sync_enabled = False
        self._sync_fields: dict[str, tk.StringVar] = {}
        self._sync_provider_btns: dict[str, RoundedButton] = {}
        self._sync_token_label: tk.Label | None = None
        self._sync_device_label: tk.Label | None = None
        self._sync_work: dict = {}
        self._sync_cancel = threading.Event()
        self._sync_queue: queue.Queue = queue.Queue()
        self._left_mode = "records"
        self.selected_bookmark_id: int | None = None
        self._bm_dialog: tk.Toplevel | None = None
        self._bm_drag_offset: tuple[int, int] | None = None
        self._bm_sources: list[bookmarks_mod.BrowserSource] = []
        self._bm_tree: ttk.Treeview | None = None
        self._bm_msg: tk.Label | None = None
        self.bind("<ButtonPress-1>", self._drag_start, add="+")
        self.bind("<B1-Motion>", self._drag_move, add="+")
        self.bind("<ButtonRelease-1>", self._drag_stop, add="+")
        self._build_style()
        self._enable_taskbar()
        self._round_window_corners()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self._show_auth()

    def _enable_taskbar(self) -> None:
        """Con overrideredirect la ventana se oculta de la barra de tareas; lo restauramos (Windows)."""
        if sys.platform != "win32":
            return
        try:
            import ctypes
            from ctypes import wintypes

            user32 = ctypes.windll.user32
            get_long = user32.GetWindowLongPtrW
            set_long = user32.SetWindowLongPtrW
            get_long.restype = ctypes.c_ssize_t
            get_long.argtypes = [wintypes.HWND, ctypes.c_int]
            set_long.restype = ctypes.c_ssize_t
            set_long.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
            user32.GetParent.restype = wintypes.HWND
            user32.GetParent.argtypes = [wintypes.HWND]
            GWL_EXSTYLE = -20
            WS_EX_APPWINDOW = 0x00040000
            WS_EX_TOOLWINDOW = 0x00000080
            self.update_idletasks()
            frame_id = self.winfo_id()
            parent = user32.GetParent(frame_id)
            for hwnd in {frame_id, parent}:
                if not hwnd:
                    continue
                style = get_long(hwnd, GWL_EXSTYLE)
                new_style = (style | WS_EX_APPWINDOW) & ~WS_EX_TOOLWINDOW
                if new_style != style:
                    set_long(hwnd, GWL_EXSTYLE, new_style)
        except Exception:
            pass

    def _round_window_corners(self, window: tk.Misc | None = None) -> None:
        """Esquinas redondeadas nativas: DWM en Windows 11 y región redondeada como respaldo."""
        if sys.platform != "win32":
            return
        target = window or self
        try:
            import ctypes
            from ctypes import wintypes

            user32 = ctypes.windll.user32
            gdi32 = ctypes.windll.gdi32
            dwmapi = ctypes.windll.dwmapi
            user32.GetParent.restype = wintypes.HWND
            user32.GetParent.argtypes = [wintypes.HWND]
            target.update_idletasks()
            frame_id = target.winfo_id()
            hwnd = user32.GetParent(frame_id) or frame_id
            hr = 1
            try:
                dwmapi.DwmSetWindowAttribute.argtypes = [
                    wintypes.HWND,
                    wintypes.DWORD,
                    ctypes.c_void_p,
                    wintypes.DWORD,
                ]
                dwmapi.DwmSetWindowAttribute.restype = ctypes.c_long
                pref = ctypes.c_int(2)  # DWMWCP_ROUND
                hr = dwmapi.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(pref), ctypes.sizeof(pref))
            except Exception:
                hr = 1
            if hr != 0:
                rect = wintypes.RECT()
                user32.GetWindowRect(hwnd, ctypes.byref(rect))
                width = max(rect.right - rect.left, 1)
                height = max(rect.bottom - rect.top, 1)
                gdi32.CreateRoundRectRgn.restype = wintypes.HRGN
                gdi32.CreateRoundRectRgn.argtypes = [ctypes.c_int] * 6
                user32.SetWindowRgn.argtypes = [wintypes.HWND, wintypes.HRGN, wintypes.BOOL]
                user32.SetWindowRgn.restype = ctypes.c_int
                rgn = gdi32.CreateRoundRectRgn(0, 0, width + 1, height + 1, 18, 18)
                if rgn and not user32.SetWindowRgn(hwnd, rgn, True):
                    gdi32.DeleteObject(rgn)
        except Exception:
            pass

    def _drag_start(self, event) -> None:
        widget = event.widget
        if isinstance(widget, (tk.Entry, tk.Text, ttk.Treeview, ttk.Scrollbar)):
            self._drag_offset = None
            return
        if isinstance(widget, tk.Canvas) and not isinstance(widget, RoundedPanel):
            self._drag_offset = None
            return
        self._drag_offset = (event.x_root - self.winfo_x(), event.y_root - self.winfo_y())
        self.lift()

    def _drag_move(self, event) -> None:
        if self._drag_offset is None:
            return
        x = event.x_root - self._drag_offset[0]
        y = event.y_root - self._drag_offset[1]
        self.geometry(f"+{x}+{y}")

    def _drag_stop(self, _event=None) -> None:
        self._drag_offset = None

    def _build_style(self) -> None:
        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure(
            "Vault.Treeview",
            background=TREE_BG,
            fieldbackground=TREE_BG,
            foreground=FG,
            borderwidth=0,
            relief="flat",
            rowheight=27,
            font=FONT,
            bordercolor=TREE_BG,
            lightcolor=TREE_BG,
            darkcolor=TREE_BG,
        )
        style.layout("Vault.Treeview", [("Vault.Treeview.treearea", {"sticky": "nswe"})])
        style.map("Vault.Treeview", background=[("selected", SELECT)], foreground=[("selected", FG)])
        style.configure(
            "Vault.Treeview.Heading",
            background=TREE_BG,
            foreground=MUTED,
            relief="flat",
            borderwidth=0,
            font=("Segoe UI", 8, "bold"),
            padding=(6, 5),
        )
        style.map("Vault.Treeview.Heading", background=[("active", TREE_BG)])
        style.configure(
            "Vault.Vertical.TScrollbar",
            gripcount=0,
            background="#313545",
            darkcolor="#313545",
            lightcolor="#313545",
            troughcolor=TREE_BG,
            bordercolor=TREE_BG,
            arrowcolor=MUTED,
            relief="flat",
            borderwidth=0,
        )
        style.map("Vault.Vertical.TScrollbar", background=[("active", "#40455a")])

    def _make_entry(
        self,
        parent: tk.Misc,
        textvariable: tk.StringVar | None = None,
        show: str = "",
        height: int = 28,
    ) -> RoundedEntry:
        return RoundedEntry(parent, textvariable=textvariable, show=show, height=height)

    def _clear(self) -> None:
        for aid in self._after_ids:
            try:
                self.after_cancel(aid)
            except Exception:
                pass
        self._after_ids.clear()
        if self._sync_status_poll_id is not None:
            try:
                self.after_cancel(self._sync_status_poll_id)
            except Exception:
                pass
            self._sync_status_poll_id = None
        self._close_bookmark_import()
        self._close_sync_settings()
        for child in self.winfo_children():
            child.destroy()

    def _show_auth(self) -> None:
        self._clear()
        outer = tk.Frame(self, bg=BG)
        outer.pack(fill="both", expand=True)
        card = RoundedPanel(outer, radius=14, fill=PANEL, border=BORDER, outer_bg=BG)
        inner = tk.Frame(card.body, bg=PANEL)
        inner.pack(padx=24, pady=18)

        brand = tk.Frame(inner, bg=PANEL)
        brand.pack(anchor="w")
        tk.Frame(brand, bg=ACCENT, width=3, height=17).pack(side="left", padx=(0, 8))
        tk.Label(brand, text="MemoryVault", bg=PANEL, fg=FG, font=FONT_TITLE).pack(side="left")
        tk.Label(
            inner,
            text="Base cifrada · acceso solo desde esta app",
            bg=PANEL,
            fg=MUTED,
            font=FONT_SMALL,
            wraplength=290,
            justify="left",
        ).pack(anchor="w", pady=(4, 14))

        if not self.vault.exists:
            tk.Label(inner, text="PRIMER ACCESO", bg=PANEL, fg=ACCENT, font=("Segoe UI", 8, "bold")).pack(anchor="w")
            self._user = self._make_entry(inner, height=30)
            self._display = self._make_entry(inner, height=30)
            self._pass = self._make_entry(inner, show="•", height=30)
            self._pass2 = self._make_entry(inner, show="•", height=30)
            for label, widget, default in (
                ("Usuario", self._user, ""),
                ("Nombre visible", self._display, ""),
                ("Contraseña (mín. 8)", self._pass, ""),
                ("Confirmar contraseña", self._pass2, ""),
            ):
                tk.Label(inner, text=label, bg=PANEL, fg=MUTED, font=FONT_SMALL).pack(anchor="w", pady=(8, 2))
                widget.pack(fill="x")
                if default:
                    widget.insert(0, default)
            self._pass.bind("<Return>", lambda _e: self._create_owner())
            self._pass2.bind("<Return>", lambda _e: self._create_owner())
            RoundedButton(
                inner,
                "Crear vault",
                command=self._create_owner,
                variant="accent",
                width=300,
                height=32,
            ).pack(pady=(18, 8))
            tk.Label(
                inner,
                text=(
                    "Se importará la base indicada en MEMORYVAULT_LEGACY_DB, si existe. "
                    "El archivo cifrado no es un .db abierto."
                ),
                bg=PANEL,
                fg=MUTED,
                font=FONT_SMALL,
                wraplength=290,
                justify="left",
            ).pack(anchor="w")
        else:
            tk.Label(inner, text="INICIAR SESIÓN", bg=PANEL, fg=ACCENT, font=("Segoe UI", 8, "bold")).pack(anchor="w")
            tk.Label(
                inner,
                text="Usuario único ya registrado",
                bg=PANEL,
                fg=MUTED,
                font=FONT_SMALL,
            ).pack(anchor="w", pady=(2, 0))
            tk.Label(inner, text="Contraseña", bg=PANEL, fg=MUTED, font=FONT_SMALL).pack(anchor="w", pady=(10, 2))
            self._pass = self._make_entry(inner, show="•", height=30)
            self._pass.pack(fill="x")
            self._pass.bind("<Return>", lambda _e: self._login())
            RoundedButton(inner, "Entrar", command=self._login, variant="accent", width=300, height=32).pack(
                pady=(18, 10)
            )
            tk.Label(
                inner,
                text=f"Vault: {self.vault.path}",
                bg=PANEL,
                fg=MUTED,
                font=FONT_SMALL,
                wraplength=290,
                justify="left",
            ).pack(anchor="w")
            aid = self.after(120, self._focus_login)
            self._after_ids.append(aid)
        card.fit()
        card.place(relx=0.5, rely=0.5, anchor="center")

    def _focus_login(self) -> None:
        try:
            if self._pass.winfo_exists():
                self._pass.focus_set()
        except tk.TclError:
            pass

    def _create_owner(self) -> None:
        password = self._pass.get()
        if password != self._pass2.get():
            messagebox.showerror("Error", "Las contraseñas no coinciden.")
            return
        try:
            self.vault.create(self._user.get(), self._display.get(), password)
        except VaultCryptoError as exc:
            messagebox.showerror("No se pudo crear", str(exc))
            return
        except Exception as exc:
            messagebox.showerror("No se pudo crear", str(exc))
            return
        imported = 0
        import_error = None
        legacy_db = _legacy_db_path()
        if legacy_db is not None and legacy_db.exists():
            try:
                imported = self.vault.import_legacy_sqlite(legacy_db)
            except Exception as exc:
                import_error = str(exc)
        if import_error:
            legacy_name = legacy_db.name if legacy_db is not None else "la base heredada"
            messagebox.showwarning(
                "Vault creado con advertencia",
                f"Usuario único registrado, pero no se pudo importar {legacy_name}:\n{import_error}\n\n"
                f"Archivo cifrado:\n{self.vault.path}",
            )
        else:
            messagebox.showinfo(
                "Vault creado",
                f"Usuario único registrado.\nRegistros importados: {imported}\n\n"
                f"Archivo cifrado:\n{self.vault.path}\n\n"
                "Las copias antiguas (.db, .sql, .db-shm) siguen en su ubicación original "
                "en texto plano. Muévelas o bórralas cuando confirmes que todo está bien.",
            )
        self._register_access()
        self._show_main()

    def _register_access(self) -> None:
        """Copia previa al acceso (local y, si está configurado, en la nube)."""
        try:
            self.sync.on_access()
        except Exception as exc:
            messagebox.showwarning(
                "Copia de seguridad",
                f"No se pudo crear la copia de seguridad previa al ingreso:\n{exc}",
            )

    def _login(self) -> None:
        try:
            self.vault.unlock(self._pass.get())
        except VaultCryptoError as exc:
            messagebox.showerror("Acceso denegado", str(exc))
        except Exception as exc:
            messagebox.showerror("Error", str(exc))
        else:
            self._register_access()
            self._show_main()

    def _show_main(self) -> None:
        self._clear()
        owner = self.vault.owner()
        top = tk.Frame(self, bg=BG)
        top.pack(fill="x", padx=14, pady=(10, 8))
        tk.Frame(top, bg=ACCENT, width=3, height=16).pack(side="left", padx=(0, 8))
        tk.Label(top, text="MemoryVault", bg=BG, fg=FG, font=FONT_TITLE).pack(side="left")
        tk.Label(
            top,
            text=f"   {owner.get('display_name', '')} · {owner.get('username', '')}",
            bg=BG,
            fg=MUTED,
            font=FONT_SMALL,
        ).pack(side="left")
        RoundedButton(top, "Cerrar", command=self._on_close, variant="secondary", height=28).pack(side="right")
        RoundedButton(
            top, "Sincronización", command=self._open_sync_settings, variant="secondary", height=28, width=118
        ).pack(side="right", padx=(0, 8))
        self.sync_status_label = tk.Label(top, text="", bg=BG, fg=MUTED, font=FONT_SMALL)
        self.sync_status_label.pack(side="right", padx=(0, 10))

        body = tk.Frame(self, bg=BG)
        body.pack(fill="both", expand=True, padx=14, pady=(0, 12))
        body.columnconfigure(0, weight=0, minsize=300)
        body.columnconfigure(1, weight=1)
        body.rowconfigure(0, weight=1)

        left = tk.Frame(body, bg=BG)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 10))

        tabs = tk.Frame(left, bg=BG)
        tabs.pack(fill="x", pady=(0, 8))
        self._records_tab_btn = RoundedButton(
            tabs,
            "Registros",
            command=lambda: self._show_left_mode("records"),
            variant="accent",
            height=28,
            width=142,
        )
        self._records_tab_btn.pack(side="left")
        self._bookmarks_tab_btn = RoundedButton(
            tabs,
            "Marcadores",
            command=lambda: self._show_left_mode("bookmarks"),
            variant="secondary",
            height=28,
            width=142,
        )
        self._bookmarks_tab_btn.pack(side="left", padx=(6, 0))

        records_panel = tk.Frame(left, bg=BG)
        self._records_panel = records_panel

        head = tk.Frame(records_panel, bg=BG)
        head.pack(fill="x")
        tk.Label(head, text="Registros", bg=BG, fg=MUTED, font=("Segoe UI", 8, "bold")).pack(side="left")
        self.count_label = tk.Label(head, text="", bg=BG, fg=MUTED, font=FONT_SMALL)
        self.count_label.pack(side="right")

        self.search_var = tk.StringVar()
        search_panel = RoundedPanel(records_panel, radius=9, fill=INPUT, border=BORDER, outer_bg=BG, height=34)
        search_panel.pack(fill="x", pady=(4, 6))
        search_box = search_panel.body
        icon = tk.Canvas(search_box, width=16, height=16, bg=INPUT, highlightthickness=0, bd=0)
        icon.create_oval(2, 2, 9, 9, outline=MUTED, width=1)
        icon.create_line(8, 8, 13, 13, fill=MUTED, width=2)
        icon.pack(side="left", padx=(8, 3))
        search = tk.Entry(
            search_box,
            textvariable=self.search_var,
            bg=INPUT,
            fg=FG,
            insertbackground=FG,
            relief="flat",
            bd=0,
            highlightthickness=0,
            font=FONT,
        )
        search.pack(side="left", fill="both", expand=True, padx=(0, 6))
        search.bind("<KeyRelease>", lambda _e: self._refresh_list())
        search.bind("<FocusIn>", lambda _e: search_panel.set_border(ACCENT))
        search.bind("<FocusOut>", lambda _e: search_panel.set_border(BORDER))

        tree_panel = RoundedPanel(records_panel, radius=14, fill=TREE_BG, border=BORDER, outer_bg=BG)
        tree_panel.pack(fill="both", expand=True)
        tree_wrap = tree_panel.body
        tree_wrap.configure(bg=TREE_BG)
        tree_wrap.rowconfigure(0, weight=1)
        tree_wrap.columnconfigure(0, weight=1)

        self.tree = ttk.Treeview(
            tree_wrap,
            columns=("title", "updated"),
            show="headings",
            style="Vault.Treeview",
            selectmode="browse",
        )
        self.tree.heading("title", text="Título", anchor="w")
        self.tree.heading("updated", text="Actualizado", anchor="e")
        self.tree.column("title", width=190, minwidth=120, stretch=True, anchor="w")
        self.tree.column("updated", width=90, minwidth=90, stretch=False, anchor="e")
        self.tree.tag_configure("odd", background="#232634")
        scroll = ttk.Scrollbar(
            tree_wrap,
            orient="vertical",
            command=self.tree.yview,
            style="Vault.Vertical.TScrollbar",
        )
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        scroll.grid(row=0, column=1, sticky="ns")
        self.tree.bind("<<TreeviewSelect>>", self._on_select)

        btns = tk.Frame(records_panel, bg=BG)
        btns.pack(fill="x", pady=(8, 0))
        RoundedButton(btns, "+ Nuevo", command=self._new, variant="accent", height=30).pack(side="left")
        RoundedButton(btns, "Eliminar", command=self._delete, variant="danger", height=30).pack(
            side="left", padx=(6, 0)
        )
        RoundedButton(btns, "Antiguos…", command=self._delete_old, variant="secondary", height=30).pack(
            side="left", padx=(6, 0)
        )

        bookmarks_panel = tk.Frame(left, bg=BG)
        self._bookmarks_panel = bookmarks_panel
        bm_head = tk.Frame(bookmarks_panel, bg=BG)
        bm_head.pack(fill="x")
        tk.Label(bm_head, text="Marcadores", bg=BG, fg=MUTED, font=("Segoe UI", 8, "bold")).pack(side="left")
        self.bookmark_count_label = tk.Label(bm_head, text="", bg=BG, fg=MUTED, font=FONT_SMALL)
        self.bookmark_count_label.pack(side="right")

        self.bookmark_search_var = tk.StringVar()
        bm_search_panel = RoundedPanel(
            bookmarks_panel, radius=9, fill=INPUT, border=BORDER, outer_bg=BG, height=34
        )
        bm_search_panel.pack(fill="x", pady=(4, 6))
        bm_search_box = bm_search_panel.body
        bm_icon = tk.Canvas(bm_search_box, width=16, height=16, bg=INPUT, highlightthickness=0, bd=0)
        bm_icon.create_oval(2, 2, 9, 9, outline=MUTED, width=1)
        bm_icon.create_line(8, 8, 13, 13, fill=MUTED, width=2)
        bm_icon.pack(side="left", padx=(8, 3))
        bm_search = tk.Entry(
            bm_search_box,
            textvariable=self.bookmark_search_var,
            bg=INPUT,
            fg=FG,
            insertbackground=FG,
            relief="flat",
            bd=0,
            highlightthickness=0,
            font=FONT,
        )
        bm_search.pack(side="left", fill="both", expand=True, padx=(0, 6))
        bm_search.bind("<KeyRelease>", lambda _e: self._refresh_bookmarks())
        bm_search.bind("<FocusIn>", lambda _e: bm_search_panel.set_border(ACCENT))
        bm_search.bind("<FocusOut>", lambda _e: bm_search_panel.set_border(BORDER))

        bm_tree_panel = RoundedPanel(bookmarks_panel, radius=14, fill=TREE_BG, border=BORDER, outer_bg=BG)
        bm_tree_panel.pack(fill="both", expand=True)
        bm_tree_wrap = bm_tree_panel.body
        bm_tree_wrap.configure(bg=TREE_BG)
        bm_tree_wrap.rowconfigure(0, weight=1)
        bm_tree_wrap.columnconfigure(0, weight=1)
        self.bookmark_tree = ttk.Treeview(
            bm_tree_wrap,
            columns=("title", "browser"),
            show="headings",
            style="Vault.Treeview",
            selectmode="browse",
        )
        self.bookmark_tree.heading("title", text="Título", anchor="w")
        self.bookmark_tree.heading("browser", text="Navegador", anchor="w")
        self.bookmark_tree.column("title", width=178, minwidth=110, stretch=True, anchor="w")
        self.bookmark_tree.column("browser", width=98, minwidth=80, stretch=False, anchor="w")
        self.bookmark_tree.tag_configure("odd", background="#232634")
        bm_scroll = ttk.Scrollbar(
            bm_tree_wrap,
            orient="vertical",
            command=self.bookmark_tree.yview,
            style="Vault.Vertical.TScrollbar",
        )
        self.bookmark_tree.configure(yscrollcommand=bm_scroll.set)
        self.bookmark_tree.grid(row=0, column=0, sticky="nsew")
        bm_scroll.grid(row=0, column=1, sticky="ns")
        self.bookmark_tree.bind("<<TreeviewSelect>>", self._on_bookmark_select)

        bm_btns = tk.Frame(bookmarks_panel, bg=BG)
        bm_btns.pack(fill="x", pady=(8, 0))
        RoundedButton(
            bm_btns, "Importar…", command=self._open_bookmark_import, variant="accent", height=30, width=104
        ).pack(side="left")
        RoundedButton(
            bm_btns, "Abrir", command=self._open_selected_bookmark, variant="secondary", height=30, width=78
        ).pack(side="left", padx=(6, 0))
        RoundedButton(
            bm_btns, "Copiar URL", command=self._copy_bookmark_url, variant="secondary", height=30, width=100
        ).pack(side="left", padx=(6, 0))

        right = RoundedPanel(body, radius=14, fill=PANEL, border=BORDER, outer_bg=BG)
        right.grid(row=0, column=1, sticky="nsew")
        record_form = tk.Frame(right.body, bg=PANEL)
        self._record_form = record_form
        inner = tk.Frame(record_form, bg=PANEL)
        inner.pack(fill="both", expand=True)
        inner.columnconfigure(0, weight=1)
        inner.rowconfigure(9, weight=1)

        self.title_var = tk.StringVar()
        self.user_var = tk.StringVar()
        self.url_var = tk.StringVar()
        self.pass_var = tk.StringVar()

        def add_label(text: str, row: int) -> None:
            tk.Label(inner, text=text, bg=PANEL, fg=MUTED, font=FONT_SMALL).grid(
                row=row, column=0, sticky="w", pady=(4, 1)
            )

        add_label("Título", 0)
        self.title_entry = self._make_entry(inner, self.title_var)
        self.title_entry.grid(row=1, column=0, sticky="ew")
        add_label("Usuario / correo", 2)
        self._make_entry(inner, self.user_var).grid(row=3, column=0, sticky="ew")
        add_label("URL", 4)
        self._make_entry(inner, self.url_var).grid(row=5, column=0, sticky="ew")

        add_label("Contraseña", 6)
        pass_row = tk.Frame(inner, bg=PANEL)
        pass_row.grid(row=7, column=0, sticky="ew")
        pass_row.columnconfigure(0, weight=1)
        self.pass_entry = self._make_entry(pass_row, self.pass_var, show="•")
        self.pass_entry.grid(row=0, column=0, sticky="ew")
        self._show_btn = RoundedButton(
            pass_row, "Mostrar", command=self._toggle_password, variant="secondary", height=28, width=74
        )
        self._show_btn.grid(row=0, column=1, padx=(6, 0))
        RoundedButton(pass_row, "Copiar", command=self._copy_password, variant="secondary", height=28, width=64).grid(
            row=0, column=2, padx=(4, 0)
        )

        add_label("Notas", 8)
        notes_panel = RoundedPanel(inner, radius=10, fill=INPUT, border=BORDER, outer_bg=PANEL)
        notes_panel.grid(row=9, column=0, sticky="nsew", pady=(0, 2))
        self.notes = tk.Text(
            notes_panel.body,
            height=6,
            wrap="word",
            bg=INPUT,
            fg=FG,
            insertbackground=FG,
            relief="flat",
            bd=0,
            highlightthickness=0,
            font=("Consolas", 9),
            padx=6,
            pady=4,
        )
        self.notes.pack(fill="both", expand=True)
        self.notes.bind("<FocusIn>", lambda _e: notes_panel.set_border(ACCENT))
        self.notes.bind("<FocusOut>", lambda _e: notes_panel.set_border(BORDER))

        footer = tk.Frame(inner, bg=PANEL)
        footer.grid(row=10, column=0, sticky="ew", pady=(8, 0))
        footer.columnconfigure(0, weight=1)
        self.meta = tk.Label(footer, text="", bg=PANEL, fg=MUTED, font=FONT_SMALL, justify="left")
        self.meta.grid(row=0, column=0, sticky="w")
        RoundedButton(footer, "Guardar", command=self._save, variant="accent", width=112, height=32).grid(
            row=0, column=1, sticky="e"
        )

        self._build_bookmark_detail(right.body)
        self._refresh_list()
        self._show_left_mode("records")
        self._refresh_bookmarks()
        self._poll_sync_status()

    def _build_bookmark_detail(self, parent: tk.Misc) -> None:
        frame = tk.Frame(parent, bg=PANEL)
        self._bm_detail_frame = frame
        frame.columnconfigure(0, weight=1)
        self.bm_title_label = tk.Label(
            frame,
            text="Ningún marcador seleccionado",
            bg=PANEL,
            fg=FG,
            font=("Segoe UI Semibold", 12),
            justify="left",
            anchor="w",
            wraplength=430,
        )
        self.bm_title_label.grid(row=0, column=0, sticky="ew", pady=(0, 2))
        self.bm_source_label = tk.Label(
            frame,
            text="Elige un marcador de la lista para ver su detalle.",
            bg=PANEL,
            fg=MUTED,
            font=FONT_SMALL,
            justify="left",
            anchor="w",
            wraplength=430,
        )
        self.bm_source_label.grid(row=1, column=0, sticky="ew", pady=(0, 10))

        tk.Label(frame, text="URL", bg=PANEL, fg=MUTED, font=FONT_SMALL).grid(row=2, column=0, sticky="w")
        url_panel = RoundedPanel(frame, radius=9, fill=INPUT, border=BORDER, outer_bg=PANEL, height=34)
        url_panel.grid(row=3, column=0, sticky="ew", pady=(3, 8))
        self.bm_url_var = tk.StringVar()
        self.bm_url_entry = tk.Entry(
            url_panel.body,
            textvariable=self.bm_url_var,
            state="readonly",
            readonlybackground=INPUT,
            fg=FG,
            relief="flat",
            bd=0,
            highlightthickness=0,
            font=FONT,
        )
        self.bm_url_entry.pack(fill="both", expand=True, padx=8, pady=4)

        details = tk.Frame(frame, bg=PANEL)
        details.grid(row=4, column=0, sticky="ew", pady=(2, 0))
        details.columnconfigure(1, weight=1)

        def add_detail(row: int, label: str) -> tk.Label:
            tk.Label(details, text=label, bg=PANEL, fg=MUTED, font=FONT_SMALL).grid(
                row=row, column=0, sticky="nw", pady=3, padx=(0, 12)
            )
            value = tk.Label(
                details,
                text="—",
                bg=PANEL,
                fg=FG,
                font=FONT,
                justify="left",
                anchor="w",
                wraplength=340,
            )
            value.grid(row=row, column=1, sticky="ew", pady=3)
            return value

        self.bm_browser_value = add_detail(0, "Navegador")
        self.bm_profile_value = add_detail(1, "Perfil")
        self.bm_folder_value = add_detail(2, "Carpeta")
        self.bm_added_value = add_detail(3, "Agregado")
        self.bm_imported_value = add_detail(4, "Importado")

        actions = tk.Frame(frame, bg=PANEL)
        actions.grid(row=5, column=0, sticky="ew", pady=(14, 0))
        RoundedButton(
            actions,
            "Abrir en navegador",
            command=self._open_selected_bookmark,
            variant="accent",
            height=32,
            width=156,
        ).pack(side="left")
        RoundedButton(
            actions,
            "Copiar URL",
            command=self._copy_bookmark_url,
            variant="secondary",
            height=32,
            width=100,
        ).pack(side="left", padx=(8, 0))

        tk.Label(
            frame,
            text=(
                "Los marcadores se guardan cifrados dentro de vault.bin y se incluyen en la "
                "sincronización con la nube."
            ),
            bg=PANEL,
            fg=MUTED,
            font=FONT_SMALL,
            justify="left",
            anchor="w",
            wraplength=430,
        ).grid(row=6, column=0, sticky="ew", pady=(14, 0))

    def _show_left_mode(self, mode: str) -> None:
        if mode not in ("records", "bookmarks"):
            return
        self._left_mode = mode
        if mode == "records":
            self._bookmarks_panel.pack_forget()
            self._bm_detail_frame.pack_forget()
            self._records_panel.pack(fill="both", expand=True)
            self._record_form.pack(fill="both", expand=True, padx=12, pady=10)
            self._records_tab_btn.set_variant("accent")
            self._bookmarks_tab_btn.set_variant("secondary")
        else:
            self._records_panel.pack_forget()
            self._record_form.pack_forget()
            self._bookmarks_panel.pack(fill="both", expand=True)
            self._bm_detail_frame.pack(fill="both", expand=True, padx=14, pady=12)
            self._bookmarks_tab_btn.set_variant("accent")
            self._records_tab_btn.set_variant("secondary")
            self._refresh_bookmarks()

    def _refresh_bookmarks(self, keep_id: int | None = None) -> None:
        tree = self.bookmark_tree
        keep = keep_id if keep_id is not None else self.selected_bookmark_id
        for item in tree.get_children():
            tree.delete(item)
        query = self.bookmark_search_var.get()
        rows = self.vault.bookmarks(query)
        for idx, bm in enumerate(rows):
            if bm.id is None:
                continue
            tree.insert(
                "",
                "end",
                iid=str(bm.id),
                values=(bm.title, bm.browser),
                tags=("odd",) if idx % 2 else (),
            )
        total = self.vault.count_bookmarks()
        if query.strip():
            self.bookmark_count_label.configure(text=f"{len(rows)} de {total}")
        else:
            self.bookmark_count_label.configure(text=f"{total} marcador" if total == 1 else f"{total} marcadores")
        if keep is not None and tree.exists(str(keep)):
            tree.selection_set(str(keep))
            tree.see(str(keep))
            self._fill_bookmark_detail(self.vault.get_bookmark(int(keep)))
        else:
            self._fill_bookmark_detail(None)

    def _fill_bookmark_detail(self, bm: Bookmark | None) -> None:
        if bm is None:
            self.selected_bookmark_id = None
            self.bm_title_label.configure(text="Ningún marcador seleccionado")
            self.bm_source_label.configure(text="Elige un marcador de la lista para ver su detalle.")
            self.bm_url_var.set("")
            for label in (
                self.bm_browser_value,
                self.bm_profile_value,
                self.bm_folder_value,
                self.bm_added_value,
                self.bm_imported_value,
            ):
                label.configure(text="—")
            return
        self.selected_bookmark_id = bm.id
        self.bm_title_label.configure(text=bm.title)
        self.bm_source_label.configure(text=f"{bm.browser} · {bm.profile or 'Principal'}")
        self.bm_url_var.set(bm.url)
        self.bm_browser_value.configure(text=bm.browser)
        self.bm_profile_value.configure(text=bm.profile or "Principal")
        self.bm_folder_value.configure(text=bm.folder or "Sin carpeta")
        self.bm_added_value.configure(text=bm.date_added or "—")
        self.bm_imported_value.configure(text=bm.imported_at or "—")

    def _on_bookmark_select(self, _event=None) -> None:
        sel = self.bookmark_tree.selection()
        if not sel:
            return
        try:
            self._fill_bookmark_detail(self.vault.get_bookmark(int(sel[0])))
        except (ValueError, tk.TclError):
            pass

    def _open_selected_bookmark(self) -> None:
        if self.selected_bookmark_id is None:
            messagebox.showinfo("Abrir marcador", "Selecciona un marcador de la lista.")
            return
        bm = self.vault.get_bookmark(self.selected_bookmark_id)
        if bm is None:
            messagebox.showinfo("Abrir marcador", "El marcador ya no está disponible.")
            self._refresh_bookmarks()
            return
        parsed = urlparse(bm.url)
        if parsed.scheme.lower() not in ("http", "https"):
            messagebox.showinfo("Abrir marcador", "Solo se pueden abrir direcciones http y https.")
            return
        try:
            webbrowser.open(bm.url)
        except Exception as exc:
            messagebox.showerror("Abrir marcador", f"No se pudo abrir la dirección:\n{exc}")

    def _copy_bookmark_url(self) -> None:
        if self.selected_bookmark_id is None:
            messagebox.showinfo("Copiar URL", "Selecciona un marcador de la lista.")
            return
        bm = self.vault.get_bookmark(self.selected_bookmark_id)
        if bm is None:
            messagebox.showinfo("Copiar URL", "El marcador ya no está disponible.")
            return
        self.clipboard_clear()
        self.clipboard_append(bm.url)
        self.update_idletasks()

    # ------------------------------------------------------------------
    # Importación de marcadores de navegadores
    # ------------------------------------------------------------------

    def _open_bookmark_import(self) -> None:
        if self._bm_dialog is not None:
            try:
                if self._bm_dialog.winfo_exists():
                    self._bm_dialog.lift()
                    self._bm_dialog.focus_force()
                    return
            except tk.TclError:
                self._bm_dialog = None
        try:
            sources = bookmarks_mod.detect_sources()
        except Exception as exc:
            messagebox.showerror("Marcadores", f"No se pudieron detectar los navegadores:\n{exc}")
            return
        self._bm_sources = list(sources)
        existing = {row["source"]: int(row["count"]) for row in self.vault.bookmark_sources()}

        dlg = tk.Toplevel(self)
        self._bm_dialog = dlg
        dlg.title("Importar marcadores")
        dlg.overrideredirect(True)
        dlg.configure(bg=BG, highlightthickness=1, highlightbackground=BORDER, highlightcolor=BORDER)
        dlg.resizable(False, False)
        dlg.transient(self)
        dlg.protocol("WM_DELETE_WINDOW", self._close_bookmark_import)
        dlg.bind("<ButtonPress-1>", self._bm_dlg_drag_start, add="+")
        dlg.bind("<B1-Motion>", self._bm_dlg_drag_move, add="+")
        dlg.bind("<ButtonRelease-1>", self._bm_dlg_drag_stop, add="+")
        dlg.bind("<Escape>", lambda _e: self._close_bookmark_import(), add="+")
        self._bm_drag_offset = None
        width, height = 580, 450
        self.update_idletasks()
        x = self.winfo_rootx() + max((self.winfo_width() - width) // 2, 0)
        y = self.winfo_rooty() + max((self.winfo_height() - height) // 2, 0)
        x = max(min(x, self.winfo_screenwidth() - width - 12), 12)
        y = max(min(y, self.winfo_screenheight() - height - 50), 12)
        dlg.geometry(f"{width}x{height}+{x}+{y}")

        wrapper = tk.Frame(dlg, bg=BG)
        wrapper.pack(fill="both", expand=True, padx=20, pady=14)

        header = tk.Frame(wrapper, bg=BG)
        header.pack(fill="x")
        BookmarkLogo(header, size=46).pack(side="left", padx=(0, 12))
        heading = tk.Frame(header, bg=BG)
        heading.pack(side="left", fill="x", expand=True)
        tk.Label(heading, text="Importar marcadores", bg=BG, fg=FG, font=FONT_TITLE).pack(anchor="w")
        tk.Label(
            heading,
            text=(
                "Elige un navegador o perfil instalado. Se importan solo marcadores "
                "(título, URL, carpeta y fecha); no se leen contraseñas, historial, cookies ni caché."
            ),
            bg=BG,
            fg=MUTED,
            font=FONT_SMALL,
            justify="left",
            wraplength=420,
        ).pack(anchor="w", pady=(2, 0))
        RoundedButton(
            header,
            "✕",
            command=self._close_bookmark_import,
            variant="secondary",
            height=28,
            width=34,
        ).pack(side="right", anchor="n", padx=(8, 0))

        tree_panel = RoundedPanel(wrapper, radius=14, fill=TREE_BG, border=BORDER, outer_bg=BG, height=214)
        tree_panel.pack(fill="both", expand=True, pady=(14, 0))
        tree_wrap = tree_panel.body
        tree_wrap.configure(bg=TREE_BG)
        tree_wrap.rowconfigure(0, weight=1)
        tree_wrap.columnconfigure(0, weight=1)
        tree = ttk.Treeview(
            tree_wrap,
            columns=("browser", "profile", "count"),
            show="headings",
            style="Vault.Treeview",
            selectmode="browse",
        )
        tree.heading("browser", text="Navegador", anchor="w")
        tree.heading("profile", text="Perfil", anchor="w")
        tree.heading("count", text="Importados", anchor="e")
        tree.column("browser", width=200, minwidth=140, stretch=True, anchor="w")
        tree.column("profile", width=170, minwidth=110, stretch=True, anchor="w")
        tree.column("count", width=90, minwidth=80, stretch=False, anchor="e")
        tree.tag_configure("odd", background="#232634")
        scroll = ttk.Scrollbar(
            tree_wrap,
            orient="vertical",
            command=tree.yview,
            style="Vault.Vertical.TScrollbar",
        )
        tree.configure(yscrollcommand=scroll.set)
        tree.grid(row=0, column=0, sticky="nsew")
        scroll.grid(row=0, column=1, sticky="ns")
        for idx, source in enumerate(self._bm_sources):
            count = existing.get(source.key, 0)
            tree.insert(
                "",
                "end",
                iid=str(idx),
                values=(source.browser, source.profile, count if count else "—"),
                tags=("odd",) if idx % 2 else (),
            )
        tree.bind("<Double-1>", lambda _e: self._import_selected_bookmarks())
        self._bm_tree = tree
        if self._bm_sources:
            tree.selection_set("0")
            tree.focus("0")

        self._bm_msg = tk.Label(
            wrapper, text="", bg=BG, fg=MUTED, font=FONT_SMALL, justify="left", wraplength=535, anchor="w"
        )
        self._bm_msg.pack(fill="x", pady=(8, 6))

        bottom = tk.Frame(wrapper, bg=BG)
        bottom.pack(fill="x")
        RoundedButton(
            bottom, "Cancelar", command=self._close_bookmark_import, variant="secondary", height=32, width=92
        ).pack(side="right")
        RoundedButton(
            bottom, "Importar", command=self._import_selected_bookmarks, variant="accent", height=32, width=118
        ).pack(side="right", padx=(0, 8))
        tk.Label(
            bottom,
            text="Los marcadores quedan cifrados en vault.bin y se sincronizan con la nube.",
            bg=BG,
            fg=MUTED,
            font=FONT_SMALL,
            justify="left",
            wraplength=290,
        ).pack(side="left")

        if not self._bm_sources:
            self._set_bm_msg("No se encontraron navegadores compatibles instalados en este equipo.", True)
        else:
            self._set_bm_msg("Selecciona el navegador o perfil que quieres importar.", False)

        try:
            dlg.update_idletasks()
            self._round_window_corners(dlg)
            dlg.grab_set()
            dlg.focus_force()
        except tk.TclError:
            pass

    def _bm_dlg_drag_start(self, event) -> None:
        widget = event.widget
        if isinstance(
            widget, (tk.Entry, tk.Text, ttk.Treeview, ttk.Scrollbar, RoundedButton, RoundedEntry)
        ):
            self._bm_drag_offset = None
            return
        dlg = self._bm_dialog
        if dlg is None:
            self._bm_drag_offset = None
            return
        self._bm_drag_offset = (event.x_root - dlg.winfo_x(), event.y_root - dlg.winfo_y())
        try:
            dlg.lift()
        except tk.TclError:
            pass

    def _bm_dlg_drag_move(self, event) -> None:
        dlg = self._bm_dialog
        if self._bm_drag_offset is None or dlg is None:
            return
        x = event.x_root - self._bm_drag_offset[0]
        y = event.y_root - self._bm_drag_offset[1]
        try:
            dlg.geometry(f"+{x}+{y}")
        except tk.TclError:
            pass

    def _bm_dlg_drag_stop(self, _event=None) -> None:
        self._bm_drag_offset = None

    def _close_bookmark_import(self) -> None:
        self._bm_drag_offset = None
        dlg = self._bm_dialog
        self._bm_dialog = None
        self._bm_tree = None
        self._bm_msg = None
        self._bm_sources = []
        if dlg is not None:
            try:
                dlg.grab_release()
            except Exception:
                pass
            try:
                dlg.destroy()
            except Exception:
                pass

    def _set_bm_msg(self, text: str, error: bool = False) -> None:
        try:
            if self._bm_msg is not None and self._bm_msg.winfo_exists():
                self._bm_msg.configure(text=text, fg=DANGER if error else MUTED)
        except Exception:
            pass

    def _import_selected_bookmarks(self) -> None:
        dlg = self._bm_dialog
        tree = self._bm_tree
        if dlg is None or tree is None:
            return
        selection = tree.selection()
        if not selection:
            self._set_bm_msg("Selecciona un navegador o perfil de la lista.", True)
            return
        try:
            source = self._bm_sources[int(selection[0])]
        except (ValueError, IndexError):
            self._set_bm_msg("Selecciona un navegador o perfil válido.", True)
            return
        self._set_bm_msg(f"Importando marcadores de {source.browser} ({source.profile})…", False)
        try:
            dlg.update_idletasks()
            result = bookmarks_mod.import_source_into_vault(self.vault, source)
        except bookmarks_mod.BookmarkReadError as exc:
            self._set_bm_msg(str(exc), True)
            return
        except Exception as exc:
            self._set_bm_msg(f"No se pudieron importar los marcadores: {exc}", True)
            return
        try:
            self.sync.notify_change()
        except Exception:
            pass
        self._close_bookmark_import()
        self._show_left_mode("bookmarks")
        self._refresh_bookmarks()
        messagebox.showinfo(
            "Marcadores importados",
            f"{source.browser} · {source.profile}\n\n"
            f"Nuevos: {result.added}\n"
            f"Actualizados: {result.updated}\n"
            f"Retirados (ya no están en el navegador): {result.removed}\n"
            f"Total en esta fuente: {result.total}\n\n"
            "Los marcadores quedaron guardados y cifrados en el vault. "
            "La sincronización en la nube los incluirá en la próxima subida.",
            parent=self,
        )

    def _poll_sync_status(self) -> None:
        self._sync_status_poll_id = None
        try:
            if self.sync_status_label.winfo_exists():
                text, is_error = self.sync.status()
                if self.sync_status_label.cget("text") != text:
                    self.sync_status_label.configure(text=text, fg=DANGER if is_error else MUTED)
        except tk.TclError:
            return
        try:
            self._sync_status_poll_id = self.after(600, self._poll_sync_status)
        except tk.TclError:
            pass

    def _toggle_password(self) -> None:
        self._show_password = not self._show_password
        self.pass_entry.configure(show="" if self._show_password else "•")
        self._show_btn.set_text("Ocultar" if self._show_password else "Mostrar")

    def _copy_password(self) -> None:
        self.clipboard_clear()
        self.clipboard_append(self.pass_var.get())
        self.update()

    def _refresh_list(self, keep_id: int | None = None) -> None:
        keep = keep_id if keep_id is not None else self.selected_id
        for item in self.tree.get_children():
            self.tree.delete(item)
        records = self.vault.search(self.search_var.get())
        for idx, rec in enumerate(records):
            self.tree.insert(
                "",
                "end",
                iid=str(rec.id),
                values=(rec.title, rec.updated_at[:10]),
                tags=("odd",) if idx % 2 else (),
            )
        self.count_label.configure(text=f"{len(records)} registro" if len(records) == 1 else f"{len(records)} registros")
        if keep is not None and self.tree.exists(str(keep)):
            self.tree.selection_set(str(keep))
            self.tree.see(str(keep))

    def _on_select(self, _event=None) -> None:
        sel = self.tree.selection()
        if not sel:
            return
        rec = self.vault.get(int(sel[0]))
        if rec is None:
            return
        self.selected_id = rec.id
        self.title_var.set(rec.title)
        self.user_var.set(rec.username)
        self.url_var.set(rec.url)
        self.pass_var.set(rec.password)
        self.notes.delete("1.0", "end")
        self.notes.insert("1.0", rec.notes)
        self.meta.configure(text=f"ID {rec.id} · creado {rec.created_at} · actualizado {rec.updated_at}")

    def _form_record(self) -> Record:
        return Record(
            id=self.selected_id,
            title=self.title_var.get(),
            username=self.user_var.get(),
            url=self.url_var.get(),
            password=self.pass_var.get(),
            notes=self.notes.get("1.0", "end-1c"),
        )

    def _new(self) -> None:
        self.tree.selection_remove(*self.tree.selection())
        self.selected_id = None
        self.title_var.set("")
        self.user_var.set("")
        self.url_var.set("")
        self.pass_var.set("")
        self.notes.delete("1.0", "end")
        self.meta.configure(text="Nuevo registro (sin guardar)")
        self.title_entry.focus_set()

    def _save(self) -> None:
        try:
            new_id = self.vault.upsert(self._form_record())
            self.selected_id = new_id
            self._refresh_list(new_id)
            rec = self.vault.get(new_id)
            if rec:
                self.meta.configure(text=f"ID {rec.id} · creado {rec.created_at} · actualizado {rec.updated_at}")
            self.sync.notify_change()
        except Exception as exc:
            messagebox.showerror("No se pudo guardar", str(exc))

    def _delete(self) -> None:
        if self.selected_id is None:
            messagebox.showinfo("Eliminar", "Selecciona un registro.")
            return
        rec = self.vault.get(self.selected_id)
        title = rec.title if rec else str(self.selected_id)
        if not messagebox.askyesno("Eliminar", f"¿Borrar «{title}» de forma permanente?"):
            return
        self.vault.delete(self.selected_id)
        self.sync.notify_change()
        self._new()
        self._refresh_list()

    def _delete_old(self) -> None:
        days = simpledialog.askinteger(
            "Borrar antiguos",
            "Eliminar registros no actualizados en más de N días:",
            minvalue=1,
            maxvalue=3650,
            parent=self,
        )
        if not days:
            return
        if not messagebox.askyesno("Confirmar", f"¿Borrar registros con más de {days} días sin actualizar?"):
            return
        n = self.vault.delete_older_than(days)
        self.sync.notify_change()
        self._new()
        self._refresh_list()
        messagebox.showinfo("Listo", f"Registros eliminados: {n}")

    # ------------------------------------------------------------------
    # Configuración de sincronización en la nube
    # ------------------------------------------------------------------

    def _open_sync_settings(self) -> None:
        if self._sync_dialog is not None:
            try:
                if self._sync_dialog.winfo_exists():
                    self._sync_dialog.lift()
                    self._sync_dialog.focus_force()
                    return
            except tk.TclError:
                self._sync_dialog = None
        cfg = sync_mod.load_config(self.vault.path)
        self._sync_work = copy.deepcopy(cfg)
        provider = str(cfg.get("provider") or "")
        self._sync_selected_provider = provider if provider in ("gdrive", "onedrive", "webdav") else "gdrive"
        self._sync_enabled = bool(cfg.get("enabled"))
        self._sync_busy = False
        self._sync_cancel = threading.Event()
        self._sync_queue = queue.Queue()
        self._sync_fields = {}
        self._sync_provider_btns = {}
        self._sync_token_label = None
        self._sync_device_label = None
        self._sync_connect_btn = None

        dlg = tk.Toplevel(self)
        self._sync_dialog = dlg
        dlg.title("Sincronización en la nube")
        dlg.overrideredirect(True)
        dlg.configure(bg=BG, highlightthickness=1, highlightbackground=BORDER, highlightcolor=BORDER)
        dlg.resizable(False, False)
        dlg.transient(self)
        dlg.protocol("WM_DELETE_WINDOW", self._close_sync_settings)
        dlg.bind("<ButtonPress-1>", self._sync_dlg_drag_start, add="+")
        dlg.bind("<B1-Motion>", self._sync_dlg_drag_move, add="+")
        dlg.bind("<ButtonRelease-1>", self._sync_dlg_drag_stop, add="+")
        dlg.bind("<Escape>", lambda _e: self._close_sync_settings(), add="+")
        self._sync_drag_offset = None
        width, height = 620, 650
        self.update_idletasks()
        x = self.winfo_rootx() + max((self.winfo_width() - width) // 2, 0)
        y = self.winfo_rooty() + max((self.winfo_height() - height) // 2, 0)
        x = max(min(x, self.winfo_screenwidth() - width - 12), 12)
        y = max(min(y, self.winfo_screenheight() - height - 50), 12)
        dlg.geometry(f"{width}x{height}+{x}+{y}")
        wrapper = tk.Frame(dlg, bg=BG)
        wrapper.pack(fill="both", expand=True, padx=20, pady=14)

        header = tk.Frame(wrapper, bg=BG)
        header.pack(fill="x")
        SyncLogo(header, size=46).pack(side="left", padx=(0, 12))
        heading = tk.Frame(header, bg=BG)
        heading.pack(side="left", fill="x", expand=True)
        tk.Label(heading, text="Sincronización en la nube", bg=BG, fg=FG, font=FONT_TITLE).pack(anchor="w")
        tk.Label(
            heading,
            text=(
                "Respaldo cifrado en la nube. La app solo crea o actualiza la base y las copias: "
                "nunca borra la base remota. En cada acceso guarda una copia previa al ingreso."
            ),
            bg=BG,
            fg=MUTED,
            font=FONT_SMALL,
            justify="left",
            wraplength=452,
        ).pack(anchor="w", pady=(2, 0))
        RoundedButton(
            header,
            "✕",
            command=self._close_sync_settings,
            variant="secondary",
            height=28,
            width=34,
        ).pack(side="right", anchor="n", padx=(8, 0))

        top_row = tk.Frame(wrapper, bg=BG)
        top_row.pack(fill="x", pady=(12, 0))
        self._sync_enable_btn = RoundedButton(
            top_row,
            self._sync_enable_text(),
            command=self._toggle_sync_enabled,
            variant="accent" if self._sync_enabled else "secondary",
            height=30,
            width=128,
        )
        self._sync_enable_btn.pack(side="left")
        tk.Label(
            top_row,
            text="El cifrado se hace en tu equipo; a la nube solo viaja vault.bin cifrado.",
            bg=BG,
            fg=MUTED,
            font=FONT_SMALL,
            justify="left",
            wraplength=400,
        ).pack(side="left", padx=(10, 0))

        provider_row = tk.Frame(wrapper, bg=BG)
        provider_row.pack(fill="x", pady=(12, 0))
        tk.Label(provider_row, text="Proveedor", bg=BG, fg=MUTED, font=FONT_SMALL).pack(side="left")
        for key, label, btn_width in (
            ("gdrive", "Google Drive", 138),
            ("onedrive", "Microsoft OneDrive", 168),
            ("webdav", "WebDAV", 104),
        ):
            btn = RoundedButton(
                provider_row,
                label,
                command=lambda k=key: self._select_sync_provider(k),
                variant="accent" if key == self._sync_selected_provider else "secondary",
                height=30,
                width=btn_width,
            )
            btn.pack(side="left", padx=(8, 0))
            self._sync_provider_btns[key] = btn

        folder_box = tk.Frame(wrapper, bg=BG)
        folder_box.pack(fill="x", pady=(10, 0))
        tk.Label(folder_box, text="Carpeta en la nube", bg=BG, fg=MUTED, font=FONT_SMALL).pack(anchor="w")
        self._sync_folder_var = tk.StringVar(value=self._sync_work.get("folder") or sync_mod.DEFAULT_FOLDER)
        self._sync_folder_entry = RoundedEntry(folder_box, self._sync_folder_var, height=30)
        self._sync_folder_entry.pack(fill="x", pady=(3, 0))

        panel = RoundedPanel(wrapper, radius=14, fill=PANEL, border=BORDER, outer_bg=BG, height=306)
        panel.pack(fill="x", pady=(10, 0))
        self._sync_provider_panel = panel.body
        self._render_sync_provider()

        self._sync_msg = tk.Label(
            wrapper, text="", bg=BG, fg=MUTED, font=FONT_SMALL, justify="left", wraplength=575, anchor="w"
        )
        self._sync_msg.pack(fill="x", pady=(8, 6))
        bottom = tk.Frame(wrapper, bg=BG)
        bottom.pack(fill="x")
        RoundedButton(
            bottom, "Cancelar", command=self._close_sync_settings, variant="secondary", height=32, width=92
        ).pack(side="right")
        RoundedButton(
            bottom, "Guardar", command=self._save_sync_settings, variant="accent", height=32, width=92
        ).pack(side="right", padx=(0, 8))
        self._sync_test_btn = RoundedButton(
            bottom, "Probar conexión", command=self._test_sync_connection, variant="secondary", height=32, width=132
        )
        self._sync_test_btn.pack(side="left")
        local_count = len(sync_mod.list_local_backups(self.vault.path))
        tk.Label(bottom, text=f"Copias locales: {local_count}", bg=BG, fg=MUTED, font=FONT_SMALL).pack(
            side="left", padx=(10, 0)
        )

        self._schedule_sync_dialog_poll()
        try:
            dlg.update_idletasks()
            self._round_window_corners(dlg)
            dlg.grab_set()
            dlg.focus_force()
        except tk.TclError:
            pass

    def _sync_dlg_drag_start(self, event) -> None:
        """Permite arrastrar el diálogo sin barra de título desde zonas no interactivas."""
        widget = event.widget
        if isinstance(
            widget, (tk.Entry, tk.Text, ttk.Treeview, ttk.Scrollbar, RoundedButton, RoundedEntry)
        ):
            self._sync_drag_offset = None
            return
        dlg = self._sync_dialog
        if dlg is None:
            self._sync_drag_offset = None
            return
        self._sync_drag_offset = (event.x_root - dlg.winfo_x(), event.y_root - dlg.winfo_y())
        try:
            dlg.lift()
        except tk.TclError:
            pass

    def _sync_dlg_drag_move(self, event) -> None:
        dlg = self._sync_dialog
        if self._sync_drag_offset is None or dlg is None:
            return
        x = event.x_root - self._sync_drag_offset[0]
        y = event.y_root - self._sync_drag_offset[1]
        try:
            dlg.geometry(f"+{x}+{y}")
        except tk.TclError:
            pass

    def _sync_dlg_drag_stop(self, _event=None) -> None:
        self._sync_drag_offset = None

    def _sync_enable_text(self) -> str:
        return "Sincronización: ON" if self._sync_enabled else "Sincronización: OFF"

    def _close_sync_settings(self) -> None:
        self._sync_drag_offset = None
        try:
            self._sync_cancel.set()
        except Exception:
            pass
        dlg = self._sync_dialog
        self._sync_dialog = None
        if self._sync_dialog_poll_id is not None and dlg is not None:
            try:
                dlg.after_cancel(self._sync_dialog_poll_id)
            except Exception:
                pass
        self._sync_dialog_poll_id = None
        self._sync_busy = False
        if dlg is not None:
            try:
                dlg.grab_release()
            except Exception:
                pass
            try:
                dlg.destroy()
            except Exception:
                pass

    def _set_sync_msg(self, text: str, error: bool = False) -> None:
        try:
            if self._sync_msg.winfo_exists():
                self._sync_msg.configure(text=text, fg=DANGER if error else MUTED)
        except Exception:
            pass

    def _add_sync_field(self, parent, key: str, label: str, value: str, show: str = "", hint: str = "") -> None:
        tk.Label(parent, text=label, bg=PANEL, fg=MUTED, font=FONT_SMALL).pack(anchor="w", pady=(7, 1))
        var = tk.StringVar(value=value)
        RoundedEntry(parent, var, show=show, height=30).pack(fill="x")
        self._sync_fields[key] = var
        if hint:
            tk.Label(
                parent, text=hint, bg=PANEL, fg=MUTED, font=FONT_SMALL, justify="left", wraplength=545
            ).pack(anchor="w", pady=(2, 0))

    def _render_sync_provider(self) -> None:
        for child in self._sync_provider_panel.winfo_children():
            child.destroy()
        self._sync_fields = {}
        self._sync_token_label = None
        self._sync_device_label = None
        self._sync_connect_btn = None
        body = self._sync_provider_panel
        work = self._sync_work
        provider = self._sync_selected_provider
        if provider == "gdrive":
            section = work["gdrive"]
            tk.Label(
                body,
                text=(
                    "1) En Google Cloud habilita Google Drive API. 2) Crea una credencial OAuth de tipo "
                    "«App de escritorio». 3) Pega el ID y el secreto. 4) Pulsa Conectar y autoriza en el navegador."
                ),
                bg=PANEL,
                fg=MUTED,
                font=FONT_SMALL,
                justify="left",
                wraplength=545,
            ).pack(anchor="w")
            RoundedButton(
                body,
                "Abrir consola de Google",
                command=lambda: webbrowser.open("https://console.cloud.google.com/apis/credentials"),
                variant="secondary",
                height=26,
                width=172,
            ).pack(anchor="w", pady=(6, 0))
            self._add_sync_field(body, "gdrive_client_id", "ID de cliente OAuth (App de escritorio)", section.get("client_id", ""))
            secret_hint = "Secreto guardado con DPAPI; déjalo vacío para conservarlo." if section.get("client_secret") else ""
            self._add_sync_field(body, "gdrive_client_secret", "Secreto del cliente OAuth", "", show="•", hint=secret_hint)
            row = tk.Frame(body, bg=PANEL)
            row.pack(fill="x", pady=(10, 0))
            self._sync_connect_btn = RoundedButton(
                row, "Conectar con Google", command=self._connect_gdrive, variant="accent", height=30, width=174
            )
            self._sync_connect_btn.pack(side="left")
            self._sync_token_label = tk.Label(
                row,
                text="Conectado" if section.get("refresh_token") else "No conectado",
                bg=PANEL,
                fg=ACCENT if section.get("refresh_token") else MUTED,
                font=FONT_SMALL,
            )
            self._sync_token_label.pack(side="left", padx=(10, 0))
        elif provider == "onedrive":
            section = work["onedrive"]
            tk.Label(
                body,
                text=(
                    "1) Registra una app en Microsoft Entra ID. 2) Agrega la plataforma «Aplicaciones móviles y "
                    "de escritorio» y activa «Permitir flujos de cliente público». 3) Pega el ID de aplicación. "
                    "4) Pulsa Conectar e ingresa el código en la página de Microsoft."
                ),
                bg=PANEL,
                fg=MUTED,
                font=FONT_SMALL,
                justify="left",
                wraplength=545,
            ).pack(anchor="w")
            RoundedButton(
                body,
                "Abrir registro de apps",
                command=lambda: webbrowser.open(
                    "https://portal.azure.com/#view/Microsoft_AAD_RegisteredApps/ApplicationsListBlade"
                ),
                variant="secondary",
                height=26,
                width=162,
            ).pack(anchor="w", pady=(6, 0))
            self._add_sync_field(body, "onedrive_client_id", "ID de aplicación (client ID)", section.get("client_id", ""))
            self._add_sync_field(
                body,
                "onedrive_tenant",
                "Inquilino (tenant)",
                section.get("tenant") or "common",
                hint="Usa common (personal y trabajo), consumers o el ID de tu inquilino.",
            )
            row = tk.Frame(body, bg=PANEL)
            row.pack(fill="x", pady=(10, 0))
            self._sync_connect_btn = RoundedButton(
                row, "Conectar con Microsoft", command=self._connect_onedrive, variant="accent", height=30, width=188
            )
            self._sync_connect_btn.pack(side="left")
            self._sync_token_label = tk.Label(
                row,
                text="Conectado" if section.get("refresh_token") else "No conectado",
                bg=PANEL,
                fg=ACCENT if section.get("refresh_token") else MUTED,
                font=FONT_SMALL,
            )
            self._sync_token_label.pack(side="left", padx=(10, 0))
            self._sync_device_label = tk.Label(
                body, text="", bg=PANEL, fg=ACCENT, font=FONT_SMALL, justify="left", wraplength=545
            )
            self._sync_device_label.pack(anchor="w", pady=(8, 0))
        else:
            section = work["webdav"]
            tk.Label(
                body,
                text=(
                    "URL raíz del servidor WebDAV. La app creará allí la carpeta indicada y su subcarpeta "
                    "backups. En Nextcloud/ownCloud usa una contraseña de aplicación."
                ),
                bg=PANEL,
                fg=MUTED,
                font=FONT_SMALL,
                justify="left",
                wraplength=545,
            ).pack(anchor="w")
            self._add_sync_field(
                body,
                "webdav_url",
                "URL raíz WebDAV",
                section.get("url", ""),
                hint="Ej.: https://nube.ejemplo.com/remote.php/dav/files/usuario/",
            )
            self._add_sync_field(body, "webdav_username", "Usuario", section.get("username", ""))
            pwd_hint = "Contraseña guardada con DPAPI; déjala vacía para conservarla." if section.get("password") else ""
            self._add_sync_field(
                body, "webdav_password", "Contraseña o contraseña de aplicación", "", show="•", hint=pwd_hint
            )
            tk.Label(
                body,
                text="WebDAV no requiere registro de app ni navegador; usa tu propio servidor.",
                bg=PANEL,
                fg=MUTED,
                font=FONT_SMALL,
            ).pack(anchor="w", pady=(8, 0))

    def _capture_sync_form(self) -> bool:
        dlg = self._sync_dialog
        if dlg is None:
            return True
        try:
            if not dlg.winfo_exists():
                return True
        except tk.TclError:
            return True
        work = self._sync_work
        for key, var in list(self._sync_fields.items()):
            try:
                value = var.get()
            except tk.TclError:
                continue
            section, field = key.split("_", 1)
            if section not in ("gdrive", "onedrive", "webdav") or field not in work[section]:
                continue
            if field in ("client_secret", "password"):
                if value:
                    try:
                        work[section][field] = sync_mod.protect_secret(value)
                    except Exception as exc:
                        self._set_sync_msg(str(exc), True)
                        return False
            else:
                work[section][field] = value.strip()
        try:
            folder = self._sync_folder_var.get().strip()
            work["folder"] = folder or sync_mod.DEFAULT_FOLDER
        except tk.TclError:
            pass
        work["enabled"] = bool(self._sync_enabled)
        work["provider"] = self._sync_selected_provider
        return True

    def _toggle_sync_enabled(self) -> None:
        if not self._capture_sync_form():
            return
        self._sync_enabled = not self._sync_enabled
        self._sync_work["enabled"] = self._sync_enabled
        self._sync_enable_btn.set_text(self._sync_enable_text())
        self._sync_enable_btn.set_variant("accent" if self._sync_enabled else "secondary")

    def _select_sync_provider(self, key: str) -> None:
        if key == self._sync_selected_provider:
            return
        if not self._capture_sync_form():
            return
        self._sync_selected_provider = key
        self._sync_work["provider"] = key
        for name, btn in self._sync_provider_btns.items():
            btn.set_variant("accent" if name == key else "secondary")
        self._render_sync_provider()

    def _schedule_sync_dialog_poll(self) -> None:
        dlg = self._sync_dialog
        if dlg is None:
            return
        try:
            self._sync_dialog_poll_id = dlg.after(120, self._poll_sync_dialog)
        except tk.TclError:
            pass

    def _poll_sync_dialog(self) -> None:
        self._sync_dialog_poll_id = None
        dlg = self._sync_dialog
        if dlg is None:
            return
        try:
            if not dlg.winfo_exists():
                return
            while True:
                try:
                    event, payload = self._sync_queue.get_nowait()
                except queue.Empty:
                    break
                self._handle_sync_event(event, payload)
        except tk.TclError:
            return
        if self._sync_dialog is dlg:
            self._schedule_sync_dialog_poll()

    def _handle_sync_event(self, event: str, payload) -> None:
        work = self._sync_work
        if event == "gdrive_ok":
            try:
                token = sync_mod.protect_secret(str(payload or ""))
            except Exception as exc:
                self._sync_busy = False
                self._set_sync_msg(str(exc), True)
                return
            work["gdrive"]["refresh_token"] = token
            self._sync_busy = False
            if self._sync_token_label is not None and self._sync_token_label.winfo_exists():
                self._sync_token_label.configure(text="Conectado", fg=ACCENT)
            self._set_sync_msg("Google Drive conectado. Pulsa Guardar para activar la sincronización.", False)
        elif event == "ms_device":
            flow = payload or {}
            code = str(flow.get("user_code") or "")
            uri = str(flow.get("verification_uri") or flow.get("verification_url") or "")
            try:
                self.clipboard_clear()
                self.clipboard_append(code)
                self.update_idletasks()
            except Exception:
                pass
            if self._sync_device_label is not None and self._sync_device_label.winfo_exists():
                self._sync_device_label.configure(
                    text=f"Abre {uri} e ingresa el código: {code} (copiado al portapapeles)"
                )
            if uri:
                try:
                    webbrowser.open(uri)
                except Exception:
                    pass
            self._set_sync_msg("Esperando autorización en Microsoft…", False)
        elif event == "ms_ok":
            try:
                token = sync_mod.protect_secret(str(payload or ""))
            except Exception as exc:
                self._sync_busy = False
                self._set_sync_msg(str(exc), True)
                return
            work["onedrive"]["refresh_token"] = token
            self._sync_busy = False
            if self._sync_token_label is not None and self._sync_token_label.winfo_exists():
                self._sync_token_label.configure(text="Conectado", fg=ACCENT)
            if self._sync_device_label is not None and self._sync_device_label.winfo_exists():
                self._sync_device_label.configure(text="Código aceptado.")
            self._set_sync_msg("Microsoft OneDrive conectado. Pulsa Guardar para activar la sincronización.", False)
        elif event == "test_ok":
            self._sync_busy = False
            self._set_sync_msg(str(payload or "Conexión correcta."), False)
        elif event == "error":
            self._sync_busy = False
            self._set_sync_msg(str(payload or "Error de conexión."), True)

    def _connect_gdrive(self) -> None:
        if self._sync_busy:
            self._set_sync_msg("Espera a que termine la operación en curso.", True)
            return
        if not self._capture_sync_form():
            return
        work = self._sync_work
        client_id = work["gdrive"].get("client_id", "").strip()
        try:
            client_secret = sync_mod.unprotect_secret(str(work["gdrive"].get("client_secret") or ""))
        except Exception as exc:
            self._set_sync_msg(str(exc), True)
            return
        if not client_id or not client_secret:
            self._set_sync_msg("Ingresa el ID de cliente y el secreto OAuth de Google.", True)
            return
        self._sync_busy = True
        self._sync_cancel.clear()
        self._set_sync_msg("Abriendo el navegador… autoriza el acceso a Google Drive y vuelve a esta ventana.", False)
        q = self._sync_queue

        def worker() -> None:
            try:
                data = sync_mod.google_authorize(client_id, client_secret)
                q.put(("gdrive_ok", data.get("refresh_token", "")))
            except Exception as exc:
                q.put(("error", str(exc)))

        threading.Thread(target=worker, daemon=True).start()

    def _connect_onedrive(self) -> None:
        if self._sync_busy:
            self._set_sync_msg("Espera a que termine la operación en curso.", True)
            return
        if not self._capture_sync_form():
            return
        work = self._sync_work
        client_id = work["onedrive"].get("client_id", "").strip()
        tenant = work["onedrive"].get("tenant", "").strip() or "common"
        if not client_id:
            self._set_sync_msg("Ingresa el ID de aplicación (client ID) de Microsoft.", True)
            return
        try:
            sync_mod._validated_tenant(tenant)
        except Exception as exc:
            self._set_sync_msg(str(exc), True)
            return
        self._sync_busy = True
        cancel = threading.Event()
        self._sync_cancel = cancel
        q = self._sync_queue
        self._set_sync_msg("Solicitando código de dispositivo a Microsoft…", False)

        def worker() -> None:
            try:
                flow = sync_mod.microsoft_device_start(client_id, tenant)
                q.put(("ms_device", flow))
                tokens = sync_mod.microsoft_device_poll(client_id, tenant, flow, cancel_event=cancel)
                q.put(("ms_ok", tokens.get("refresh_token", "")))
            except Exception as exc:
                q.put(("error", str(exc)))

        threading.Thread(target=worker, daemon=True).start()

    def _test_sync_connection(self) -> None:
        if self._sync_busy:
            self._set_sync_msg("Espera a que termine la operación en curso.", True)
            return
        if not self._capture_sync_form():
            return
        work = copy.deepcopy(self._sync_work)
        work["enabled"] = True
        work["provider"] = self._sync_selected_provider
        try:
            work["folder"] = sync_mod.validate_folder_name(str(work.get("folder") or ""))
            sync_mod.build_provider(work)
        except Exception as exc:
            self._set_sync_msg(str(exc), True)
            return
        self._sync_busy = True
        q = self._sync_queue
        self._set_sync_msg("Probando conexión y preparando la carpeta en la nube…", False)

        def worker() -> None:
            try:
                provider = sync_mod.build_provider(work)
                q.put(("test_ok", provider.test_connection()))
            except Exception as exc:
                q.put(("error", str(exc)))

        threading.Thread(target=worker, daemon=True).start()

    def _save_sync_settings(self) -> None:
        if self._sync_busy:
            self._set_sync_msg("Espera a que termine la prueba o conexión en curso.", True)
            return
        if not self._capture_sync_form():
            return
        work = copy.deepcopy(self._sync_work)
        work["enabled"] = bool(self._sync_enabled)
        work["provider"] = self._sync_selected_provider
        try:
            work["folder"] = sync_mod.validate_folder_name(str(work.get("folder") or ""))
            if work["enabled"]:
                sync_mod.build_provider(work)
        except Exception as exc:
            self._set_sync_msg(str(exc), True)
            return
        try:
            sync_mod.save_config(self.vault.path, work)
        except Exception as exc:
            self._set_sync_msg(f"No se pudo guardar la configuración: {exc}", True)
            return
        self.sync.reload()
        if work["enabled"]:
            self.sync.sync_after_config()
        self._close_sync_settings()

    def _on_close(self) -> None:
        self._close_bookmark_import()
        self._close_sync_settings()
        try:
            if self.vault.conn is not None:
                self.vault.close()
        except Exception as exc:
            messagebox.showerror("Error al guardar", str(exc))
            return
        try:
            self.sync.notify_change()
            self.sync.shutdown(timeout=5.0)
        except Exception:
            pass
        if self._sync_status_poll_id is not None:
            try:
                self.after_cancel(self._sync_status_poll_id)
            except Exception:
                pass
            self._sync_status_poll_id = None
        self.destroy()


def main() -> int:
    app = MemoryVaultApp()
    app.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
