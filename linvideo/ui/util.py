"""Piezas comunes de la interfaz: trabajo en segundo plano, miniaturas y abrir cosas."""

import threading
import urllib.request
from collections import OrderedDict
from collections.abc import Callable
from pathlib import Path
from typing import Any, TypeVar

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk, Pango  # noqa: E402

from ..search import USER_AGENT  # noqa: E402

T = TypeVar("T")


def on_main(callback: Callable[..., Any], *args: Any) -> None:
    """Ejecuta `callback(*args)` en el hilo de la interfaz."""
    def once() -> bool:
        callback(*args)
        return False
    GLib.idle_add(once)


def background(work: Callable[[], T], done: Callable[[T], None] | None = None,
               failed: Callable[[BaseException], None] | None = None) -> None:
    """`work()` en otro hilo; `done(resultado)` o `failed(error)` vuelven al principal."""
    def runner() -> None:
        try:
            result = work()
        except BaseException as error:  # noqa: BLE001 — se le pasa a quien sepa explicarlo
            if failed is not None:
                on_main(failed, error)
            return
        if done is not None:
            on_main(done, result)
    threading.Thread(target=runner, daemon=True).start()


class Thumbnails:
    """Miniaturas de los resultados, bajadas en segundo plano y guardadas en memoria."""

    LIMIT = 300

    def __init__(self) -> None:
        self._cache: OrderedDict[str, Gdk.Texture] = OrderedDict()
        self._waiting: dict[str, list[Callable[[Gdk.Texture], None]]] = {}
        self._lock = threading.Lock()

    def load(self, url: str, callback: Callable[[Gdk.Texture], None]) -> None:
        with self._lock:
            cached = self._cache.get(url)
            if cached is not None:
                self._cache.move_to_end(url)
            elif url in self._waiting:
                self._waiting[url].append(callback)
                return
            else:
                self._waiting[url] = [callback]
        if cached is not None:
            callback(cached)
            return

        def fetch() -> bytes:
            request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(request, timeout=20) as response:
                data: bytes = response.read(4 * 1024 * 1024)
                return data

        def ready(data: bytes) -> None:
            try:
                texture = Gdk.Texture.new_from_bytes(GLib.Bytes.new(data))
            except GLib.Error:
                with self._lock:
                    self._waiting.pop(url, None)
                return
            with self._lock:
                self._cache[url] = texture
                while len(self._cache) > self.LIMIT:
                    self._cache.popitem(last=False)
                callbacks = self._waiting.pop(url, [])
            for cb in callbacks:
                cb(texture)

        def broken(_error: BaseException) -> None:
            with self._lock:
                self._waiting.pop(url, None)

        background(fetch, ready, broken)


THUMBNAILS = Thumbnails()


def open_uri(window: Gtk.Window | None, uri: str) -> None:
    Gtk.UriLauncher.new(uri).launch(window, None, None, None)


def open_file(window: Gtk.Window | None, path: Path) -> None:
    Gtk.FileLauncher.new(Gio.File.new_for_path(str(path))).launch(window, None, None, None)


def show_in_folder(window: Gtk.Window | None, path: Path) -> None:
    launcher = Gtk.FileLauncher.new(Gio.File.new_for_path(str(path)))
    if path.is_dir():
        launcher.launch(window, None, None, None)
    else:
        launcher.open_containing_folder(window, None, None, None)


def toast(window: Gtk.Widget, text: str, timeout: int = 3) -> None:
    """Un aviso breve: en el diálogo de ajustes si sale de ahí, si no en la ventana."""
    widget: Gtk.Widget | None = window
    while widget is not None:
        if isinstance(widget, Adw.PreferencesDialog):
            item = Adw.Toast.new(text)
            item.set_timeout(timeout)
            widget.add_toast(item)
            return
        widget = widget.get_parent()
    root = window.get_root()
    overlay = getattr(root, "toasts", None)
    if isinstance(overlay, Adw.ToastOverlay):
        item = Adw.Toast.new(text)
        item.set_timeout(timeout)
        overlay.add_toast(item)


def label(text: str = "", css: tuple[str, ...] = (), xalign: float = 0.0,
          wrap: bool = False, ellipsize: bool = False, selectable: bool = False) -> Gtk.Label:
    widget = Gtk.Label(label=text, xalign=xalign)
    for name in css:
        widget.add_css_class(name)
    if wrap:
        widget.set_wrap(True)
        widget.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
    if ellipsize:
        widget.set_ellipsize(Pango.EllipsizeMode.END)
    widget.set_selectable(selectable)
    return widget


def icon_button(icon: str, tooltip: str, css: tuple[str, ...] = ("flat",)) -> Gtk.Button:
    button = Gtk.Button.new_from_icon_name(icon)
    button.set_tooltip_text(tooltip)
    button.set_valign(Gtk.Align.CENTER)
    for name in css:
        button.add_css_class(name)
    return button
