"""Pestaña «Descargar»: el enlace, el formato y la cola."""

from collections.abc import Callable
from pathlib import Path

from gi.repository import Adw, Gdk, GObject, Gtk, Pango

from .. import formatters
from ..download import download_section
from ..models import DownloadOptions, MediaKind, VideoResolution
from ..queue import DownloadQueue, JobState, QueueItem
from ..settings import PendingEntry, Settings, extract_urls
from . import util

KINDS = list(MediaKind)
RESOLUTIONS = list(VideoResolution)
KIND_ICONS = {
    MediaKind.VIDEO_MAX: "video-x-generic-symbolic",
    MediaKind.VIDEO_COMPAT: "video-x-generic-symbolic",
    MediaKind.AUDIO_MP3: "audio-x-generic-symbolic",
    MediaKind.AUDIO_ORIGINAL: "audio-x-generic-symbolic",
    MediaKind.GIF: "image-x-generic-symbolic",
}

class QueueRow(Gtk.ListBoxRow):
    """Una descarga de la cola."""

    def __init__(self, item: QueueItem, page: "DownloadPage") -> None:
        super().__init__(activatable=False, selectable=False)
        self.item = item
        self._page = page
        self._log_shown = 0

        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6,
                        margin_top=10, margin_bottom=10, margin_start=12, margin_end=8)
        self.set_child(outer)

        top = Gtk.Box(spacing=12)
        outer.append(top)
        icon = Gtk.Image.new_from_icon_name(KIND_ICONS[item.entry.kind])
        icon.set_pixel_size(24)
        icon.set_valign(Gtk.Align.CENTER)
        icon.set_tooltip_text(item.entry.kind.title)
        top.append(icon)

        middle = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, hexpand=True)
        top.append(middle)
        self.title = util.label(css=("heading",), ellipsize=True)
        middle.append(self.title)
        self.status = util.label(css=("caption", "dim-label"), ellipsize=True)
        middle.append(self.status)
        self.progress = Gtk.ProgressBar(valign=Gtk.Align.CENTER)
        middle.append(self.progress)
        self.error = util.label(css=("caption", "error"), wrap=True, selectable=True)
        middle.append(self.error)

        self.buttons = Gtk.Box(spacing=2, valign=Gtk.Align.CENTER)
        top.append(self.buttons)
        self.cancel_button = util.icon_button("process-stop-symbolic", "Cancelar")
        self.cancel_button.connect("clicked", lambda *_: page.queue.cancel(item))
        self.retry_button = util.icon_button("view-refresh-symbolic", "Reintentar")
        self.retry_button.connect("clicked", lambda *_: page.queue.retry(item))
        self.open_button = util.icon_button("media-playback-start-symbolic", "Abrir")
        self.open_button.connect("clicked", lambda *_: self._open())
        self.folder_button = util.icon_button("folder-open-symbolic", "Mostrar en la carpeta")
        self.folder_button.connect("clicked", lambda *_: self._folder())
        self.log_button = Gtk.ToggleButton(icon_name="utilities-terminal-symbolic",
                                           tooltip_text="Registro de yt-dlp",
                                           valign=Gtk.Align.CENTER)
        self.log_button.add_css_class("flat")
        self.log_button.connect("toggled", lambda *_: self._toggle_log())
        self.remove_button = util.icon_button("window-close-symbolic", "Quitar de la lista")
        self.remove_button.connect("clicked", lambda *_: page.remove_row(self))
        for b in (self.cancel_button, self.retry_button, self.open_button, self.folder_button,
                  self.log_button, self.remove_button):
            self.buttons.append(b)

        self.revealer = Gtk.Revealer()
        outer.append(self.revealer)
        scroller = Gtk.ScrolledWindow(min_content_height=160, max_content_height=260,
                                      propagate_natural_height=True)
        self.revealer.set_child(scroller)
        self.log_view = Gtk.TextView(editable=False, monospace=True, cursor_visible=False,
                                     wrap_mode=Gtk.WrapMode.CHAR)
        self.log_view.add_css_class("card")
        self.log_view.set_left_margin(8)
        self.log_view.set_top_margin(6)
        scroller.set_child(self.log_view)

        self.refresh()

    def refresh(self) -> None:
        item = self.item
        self.title.set_text(item.display_title)
        self.title.set_tooltip_text(item.entry.url)
        state = item.state
        parts: list[str] = [item.entry.kind.short_title]
        if state is JobState.RUNNING:
            if item.stage:
                parts.append(item.stage)
            else:
                if item.fraction >= 0:
                    parts.append(f"{int(item.fraction * 100)} %")
                parts += [p for p in (item.size, item.speed) if p]
                if item.eta:
                    parts.append(f"quedan {item.eta}")
        elif state is JobState.DONE:
            parts.append("Terminada")
            if item.files:
                parts.append(item.files[-1].name)
        else:
            parts.append(state.value)
        self.status.set_text("  ·  ".join(parts))

        self.progress.set_visible(state in (JobState.RUNNING, JobState.WAITING))
        if state is JobState.RUNNING and (item.stage or item.fraction < 0):
            self.progress.pulse()
        else:
            self.progress.set_fraction(max(0.0, item.fraction) if state is JobState.RUNNING
                                       else 0.0)
        self.error.set_visible(bool(item.error) and state is JobState.FAILED)
        self.error.set_text(item.error)

        self.cancel_button.set_visible(not state.finished)
        self.retry_button.set_visible(state in (JobState.FAILED, JobState.CANCELLED))
        has_file = state is JobState.DONE and any(p.exists() for p in item.files)
        self.open_button.set_visible(has_file)
        self.folder_button.set_visible(state is JobState.DONE)
        self.remove_button.set_visible(state.finished)
        if self.revealer.get_reveal_child():
            self._append_log()

    def _existing_file(self) -> Path | None:
        for path in reversed(self.item.files):
            if path.exists():
                return path
        return None

    def _open(self) -> None:
        path = self._existing_file()
        if path:
            util.open_file(self.get_root(), path)

    def _folder(self) -> None:
        path = self._existing_file() or Path(self.item.entry.destination)
        util.show_in_folder(self.get_root(), path)

    def _toggle_log(self) -> None:
        shown = self.log_button.get_active()
        self.revealer.set_reveal_child(shown)
        if shown:
            self._append_log()

    def _append_log(self) -> None:
        lines = self.item.log
        if self._log_shown > len(lines):        # se recortó por arriba: se repinta entero
            self.log_view.get_buffer().set_text("")
            self._log_shown = 0
        new = lines[self._log_shown:]
        if not new:
            return
        buffer = self.log_view.get_buffer()
        buffer.insert(buffer.get_end_iter(), "\n".join(new) + "\n")
        self._log_shown = len(lines)
        self.log_view.scroll_to_iter(buffer.get_end_iter(), 0, False, 0, 1)

class DownloadPage(Gtk.Box):
    def __init__(self, settings: Settings, on_batch_change: Callable[[], None]) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.settings = settings
        self._on_batch_change = on_batch_change
        self._rows: dict[int, QueueRow] = {}
        self.format_override = ""
        self.queue = DownloadQueue(lambda: self.settings.max_concurrent, self._item_changed)

        clamp = Adw.Clamp(maximum_size=900, tightening_threshold=600)
        self.append(clamp)
        form = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10,
                       margin_top=14, margin_bottom=8, margin_start=12, margin_end=12)
        clamp.set_child(form)

        # Enlace y botón
        line = Gtk.Box(spacing=8)
        form.append(line)
        self.entry = Gtk.Entry(hexpand=True,
                               placeholder_text="Pega uno o varios enlaces (o arrástralos aquí)")
        self.entry.set_icon_from_icon_name(Gtk.EntryIconPosition.SECONDARY,
                                           "edit-paste-symbolic")
        self.entry.set_icon_tooltip_text(Gtk.EntryIconPosition.SECONDARY, "Pegar")
        self.entry.connect("icon-press", lambda *_: self.paste(start=False))
        self.entry.connect("activate", lambda *_: self.start_download())
        line.append(self.entry)
        self.download_button = Gtk.Button(label="Descargar")
        self.download_button.add_css_class("suggested-action")
        self.download_button.set_tooltip_text("Descargar (Ctrl+Intro)")
        self.download_button.connect("clicked", lambda *_: self.start_download())
        line.append(self.download_button)

        # Formato, calidad, recorte
        options = Gtk.Box(spacing=8)
        form.append(options)
        self.kind = Gtk.DropDown.new_from_strings([k.title for k in KINDS])
        self.kind.set_tooltip_text("Formato")
        self.kind.set_selected(KINDS.index(settings.kind))
        self.kind.connect("notify::selected", lambda *_: self._kind_changed())
        options.append(self.kind)
        self.resolution = Gtk.DropDown.new_from_strings([r.title for r in RESOLUTIONS])
        self.resolution.set_tooltip_text("Techo de resolución")
        self.resolution.set_selected(RESOLUTIONS.index(settings.options.resolution))
        self.resolution.connect("notify::selected", lambda *_: self._resolution_changed())
        options.append(self.resolution)

        self.clip_toggle = Gtk.ToggleButton(label="Recortar")
        self.clip_toggle.set_tooltip_text("Descargar sólo un tramo")
        options.append(self.clip_toggle)
        self.formats_button = Gtk.Button(label="Formatos…")
        self.formats_button.set_tooltip_text("Ver los formatos reales del enlace y elegir uno")
        self.formats_button.connect("clicked", lambda *_: self._choose_format())
        options.append(self.formats_button)

        spacer = Gtk.Box(hexpand=True)
        options.append(spacer)
        self.kind_help = Gtk.MenuButton(icon_name="help-about-symbolic",
                                        tooltip_text="Qué hace cada formato")
        self.kind_help.add_css_class("flat")
        popover = Gtk.Popover()
        self.kind_help_label = util.label(wrap=True)
        self.kind_help_label.set_max_width_chars(40)
        self.kind_help_label.set_margin_top(6)
        self.kind_help_label.set_margin_bottom(6)
        self.kind_help_label.set_margin_start(6)
        self.kind_help_label.set_margin_end(6)
        popover.set_child(self.kind_help_label)
        self.kind_help.set_popover(popover)
        options.append(self.kind_help)

        # Recorte
        self.clip_revealer = Gtk.Revealer()
        self.clip_toggle.bind_property("active", self.clip_revealer, "reveal-child", GObject.BindingFlags.DEFAULT)
        form.append(self.clip_revealer)
        clip = Gtk.Box(spacing=8)
        self.clip_revealer.set_child(clip)
        clip.append(util.label("Desde", css=("dim-label",)))
        self.clip_start = Gtk.Entry(placeholder_text="mm:ss", width_chars=9)
        clip.append(self.clip_start)
        clip.append(util.label("hasta", css=("dim-label",)))
        self.clip_end = Gtk.Entry(placeholder_text="mm:ss", width_chars=9)
        clip.append(self.clip_end)
        clip.append(util.label("Vacío: desde el principio o hasta el final",
                               css=("caption", "dim-label")))

        # Formato elegido a mano para la próxima descarga
        self.override_revealer = Gtk.Revealer()
        form.append(self.override_revealer)
        chip = Gtk.Box(spacing=6)
        self.override_revealer.set_child(chip)
        self.override_label = util.label(css=("caption",), ellipsize=True)
        chip.append(self.override_label)
        clear = util.icon_button("edit-clear-symbolic", "Quitar el formato elegido")
        clear.connect("clicked", lambda *_: self.set_format_override("", ""))
        chip.append(clear)

        # Cola
        self.stack = Gtk.Stack(vexpand=True)
        self.append(self.stack)
        empty = Adw.StatusPage(icon_name="folder-download-symbolic",
                               title="Nada en la cola",
                               description="Pega un enlace de YouTube o de cualquiera de las "
                                           "más de mil webs compatibles, o busca en la "
                                           "pestaña «Buscar».")
        self.stack.add_named(empty, "empty")
        scroller = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.stack.add_named(scroller, "list")
        list_clamp = Adw.Clamp(maximum_size=900, tightening_threshold=600)
        scroller.set_child(list_clamp)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8,
                      margin_top=6, margin_bottom=18, margin_start=12, margin_end=12)
        list_clamp.set_child(box)
        header = Gtk.Box(spacing=6)
        box.append(header)
        header.append(util.label("Cola", css=("heading",)))
        header.append(Gtk.Box(hexpand=True))
        self.clear_button = Gtk.Button(label="Limpiar terminadas")
        self.clear_button.add_css_class("flat")
        self.clear_button.connect("clicked", lambda *_: self.clear_finished())
        header.append(self.clear_button)
        self.list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self.list.add_css_class("boxed-list")
        box.append(self.list)

        # Arrastrar enlaces desde el navegador
        drop = Gtk.DropTarget.new(str, Gdk.DragAction.COPY)
        drop.connect("drop", self._on_drop)
        self.add_controller(drop)

        self._kind_changed()
        self._update_empty()

    # --- Acciones -------------------------------------------------------------------

    def selected_kind(self) -> MediaKind:
        return KINDS[self.kind.get_selected()]

    def set_kind(self, kind: MediaKind) -> None:
        self.kind.set_selected(KINDS.index(kind))

    def _kind_changed(self) -> None:
        kind = self.selected_kind()
        self.kind_help_label.set_text(kind.help)
        self.resolution.set_sensitive(not kind.is_audio)
        if kind is not self.settings.kind:
            self.settings.kind = kind
            self.settings.save()

    def _resolution_changed(self) -> None:
        resolution = RESOLUTIONS[self.resolution.get_selected()]
        if resolution is not self.settings.options.resolution:
            self.settings.options.resolution = resolution
            self.settings.save()

    def paste(self, start: bool) -> None:
        clipboard = self.get_display().get_clipboard()

        def got(_source: object, result: object) -> None:
            try:
                text = clipboard.read_text_finish(result)
            except Exception:       # noqa: BLE001 — portapapeles vacío o sin texto
                text = None
            if not text:
                util.toast(self, "El portapapeles no tiene texto")
                return
            self.entry.set_text(text.strip())
            if start:
                self.start_download()

        clipboard.read_text_async(None, got)

    def _on_drop(self, _target: Gtk.DropTarget, value: str, _x: float, _y: float) -> bool:
        if not extract_urls(value):
            return False
        current = self.entry.get_text().strip()
        self.entry.set_text(f"{current}\n{value}".strip() if current else value.strip())
        return True

    def start_download(self, urls: list[str] | None = None, kind: MediaKind | None = None,
                       title: str = "") -> int:
        """Pone en la cola los enlaces de la caja (o los que se pasen). Devuelve cuántos."""
        from_entry = urls is None
        found = extract_urls(self.entry.get_text()) if urls is None else urls
        if not found:
            if from_entry:
                util.toast(self, "No hay ningún enlace que empiece por http:// o https://")
                self.entry.grab_focus()
            return 0
        kind = kind or self.selected_kind()
        options = DownloadOptions.from_json(self.settings.options.to_json())
        if from_entry:
            if self.clip_toggle.get_active():
                start, end = self.clip_start.get_text(), self.clip_end.get_text()
                if (start.strip() or end.strip()) and download_section(start, end) is None:
                    util.toast(self, "El recorte no se entiende: usa mm:ss o hh:mm:ss")
                    return 0
                options.clip_start, options.clip_end = start, end
            if self.format_override:
                options.format_override = self.format_override
        destination = str(self.settings.destination_path())
        for url in found:
            self.queue.add(PendingEntry(url=url, kind=kind, destination=destination,
                                        title=title if len(found) == 1 else "",
                                        options=options))
        if from_entry:
            self.entry.set_text("")
            self.set_format_override("", "")
        return len(found)

    def resume(self, entries: list[PendingEntry]) -> None:
        for entry in entries:
            self.queue.add(entry)

    def set_format_override(self, selector: str, description: str) -> None:
        self.format_override = selector
        self.override_label.set_text(f"Formato elegido para la próxima descarga: {description}")
        self.override_revealer.set_reveal_child(bool(selector))

    def _choose_format(self) -> None:
        urls = extract_urls(self.entry.get_text())
        if not urls:
            util.toast(self, "Pega primero el enlace")
            self.entry.grab_focus()
            return
        from .formats_dialog import FormatsDialog
        dialog = FormatsDialog(urls[0], self.set_format_override)
        dialog.present(self.get_root())

    def clear_finished(self) -> None:
        for item in self.queue.clear_finished():
            row = self._rows.pop(id(item), None)
            if row is not None:
                self.list.remove(row)
        self._update_empty()
        self._on_batch_change()

    def remove_row(self, row: QueueRow) -> None:
        self.queue.remove(row.item)
        self._rows.pop(id(row.item), None)
        self.list.remove(row)
        self._update_empty()
        self._on_batch_change()

    # --- Avisos de la cola (desde cualquier hilo) --------------------------------------

    def _item_changed(self, item: QueueItem) -> None:
        util.on_main(self._refresh_item, item)

    def _refresh_item(self, item: QueueItem) -> None:
        if item not in self.queue.items:
            return
        row = self._rows.get(id(item))
        if row is None:
            row = QueueRow(item, self)
            self._rows[id(item)] = row
            self.list.append(row)
            self._update_empty()
        else:
            row.refresh()
        self._on_batch_change()

    def _update_empty(self) -> None:
        has = bool(self.queue.items)
        self.stack.set_visible_child_name("list" if has else "empty")
        self.clear_button.set_sensitive(any(i.state.finished for i in self.queue.items))

def batch_text(page: DownloadPage) -> tuple[str, float, bool]:
    """Texto, fracción y si hay algo en marcha, para la barra del lote."""
    s = page.queue.summary()
    if s.total == 0:
        return "", 0.0, False
    parts = [f"{s.done} de {s.total} listas"]
    if s.running:
        parts.append(f"{s.running} descargando")
    if s.waiting:
        parts.append(f"{s.waiting} en espera")
    if s.failed:
        parts.append(f"{s.failed} con error")
    if s.speed_bytes > 0:
        parts.append(f"{formatters.human_bytes(s.speed_bytes)}/s")
    text = f"{int(s.fraction * 100)} %  ·  " + "  ·  ".join(parts)
    return text, s.fraction, s.active

_ = Pango   # se importa para que GI cargue las enumeraciones de Pango antes de usarlas
