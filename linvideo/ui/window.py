"""La ventana: pestañas Descargar y Buscar, y la barra del lote visible desde las dos."""

from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from .. import legal
from ..models import MediaKind
from ..search import SearchResult
from ..settings import PendingQueue, Settings, extract_urls
from . import util
from .download_page import DownloadPage, batch_text
from .search_page import SearchPage

CSS = """
.batch-bar { padding: 6px 12px; }
.preview-video { background: black; }
"""


class MainWindow(Adw.ApplicationWindow):
    def __init__(self, app: Adw.Application, settings: Settings) -> None:
        super().__init__(application=app, title="LinVideo", default_width=900,
                         default_height=680)
        self.set_size_request(360, 400)
        self.settings = settings
        self._last_clipboard = ""

        provider = Gtk.CssProvider()
        provider.load_from_string(CSS)
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), provider,
                                                  Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

        self.toasts = Adw.ToastOverlay()
        self.set_content(self.toasts)
        view = Adw.ToolbarView()
        self.toasts.set_child(view)

        header = Adw.HeaderBar()
        view.add_top_bar(header)
        self.stack = Adw.ViewStack()
        switcher = Adw.ViewSwitcher(stack=self.stack, policy=Adw.ViewSwitcherPolicy.WIDE)
        header.set_title_widget(switcher)

        menu = Gio.Menu()
        menu.append("Ajustes", "app.preferences")
        menu.append("Abrir la carpeta de descargas", "app.open-folder")
        menu.append("Atajos de teclado", "win.show-help-overlay")
        section = Gio.Menu()
        section.append("Aviso legal", "app.legal")
        section.append("Acerca de LinVideo", "app.about")
        menu.append_section(None, section)
        header.pack_end(Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu,
                                       tooltip_text="Menú", primary=True))

        # Aviso del enlace copiado
        self.banner = Adw.Banner(button_label="Descargar")
        self.banner.connect("button-clicked", lambda *_: self._download_clipboard())
        view.add_top_bar(self.banner)

        self.downloads = DownloadPage(settings, self._batch_changed)
        self.download_tab = self.stack.add_titled_with_icon(
            self.downloads, "download", "Descargar", "folder-download-symbolic")
        self.search = SearchPage(self._download_result)
        self.stack.add_titled_with_icon(self.search, "search", "Buscar",
                                        "system-search-symbolic")
        view.set_content(self.stack)

        bottom = Adw.ViewSwitcherBar(stack=self.stack)
        view.add_bottom_bar(bottom)
        breakpoint = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 560sp"))
        breakpoint.add_setter(switcher, "policy", Adw.ViewSwitcherPolicy.NARROW)
        breakpoint.add_setter(bottom, "reveal", True)
        self.add_breakpoint(breakpoint)

        # Barra del lote
        self.batch = Gtk.Revealer(transition_type=Gtk.RevealerTransitionType.SLIDE_UP)
        bar = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        bar.add_css_class("batch-bar")
        self.batch_label = util.label(css=("caption", "numeric"), ellipsize=True)
        bar.append(self.batch_label)
        self.batch_progress = Gtk.ProgressBar()
        bar.append(self.batch_progress)
        self.batch.set_child(bar)
        view.add_bottom_bar(self.batch)

        self.connect("notify::is-active", lambda *_: self._check_clipboard())
        self.connect("close-request", self._on_close)

    # --- Lote ------------------------------------------------------------------------

    def _batch_changed(self) -> None:
        text, fraction, active = batch_text(self.downloads)
        self.batch.set_reveal_child(active)
        self.batch_label.set_text(text)
        self.batch_progress.set_fraction(fraction)
        unfinished = self.downloads.queue.summary().unfinished
        self.download_tab.set_badge_number(unfinished)
        self.download_tab.set_needs_attention(unfinished > 0)
        self.set_title(f"LinVideo ({unfinished})" if unfinished else "LinVideo")
        self.downloads._update_empty()

    def _download_result(self, result: SearchResult, kind: MediaKind) -> None:
        added = self.downloads.start_download([result.page_url], kind, result.title)
        if added:
            util.toast(self, f"En la cola: {result.title[:60]}")

    def add_urls(self, urls: list[str]) -> None:
        """Enlaces que llegan de fuera (`linvideo:` o una segunda instancia)."""
        if urls:
            self.downloads.start_download(urls)
            self.stack.set_visible_child_name("download")

    # --- Portapapeles -----------------------------------------------------------------

    def _check_clipboard(self) -> None:
        if not self.is_active() or not self.settings.watch_clipboard:
            return
        clipboard = self.get_display().get_clipboard()

        def got(_source: object, result: Gio.AsyncResult) -> None:
            try:
                text = clipboard.read_text_finish(result) or ""
            except GLib.Error:
                return
            urls = extract_urls(text)
            if not urls or text == self._last_clipboard:
                return
            self._last_clipboard = text
            if text.strip() == self.downloads.entry.get_text().strip():
                return
            shown = urls[0] if len(urls) == 1 else f"{len(urls)} enlaces"
            self.banner.set_title(f"Has copiado {shown}")
            self.banner.set_revealed(True)

        clipboard.read_text_async(None, got)

    def _download_clipboard(self) -> None:
        self.banner.set_revealed(False)
        urls = extract_urls(self._last_clipboard)
        if urls:
            self.downloads.start_download(urls)
            self.stack.set_visible_child_name("download")

    # --- Arranque y cierre --------------------------------------------------------------

    def startup_checks(self) -> None:
        """Aviso legal la primera vez y, después, las descargas que quedaron a medias."""
        if not self.settings.legal_accepted:
            self.show_legal(first_time=True)
        else:
            self._offer_pending()

    def show_legal(self, first_time: bool = False) -> None:
        dialog = Adw.AlertDialog(heading="Antes de empezar" if first_time else "Aviso legal",
                                 body=legal.SUMMARY)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        for title, detail in legal.POINTS:
            box.append(util.label(title, css=("heading",)))
            box.append(util.label(detail, wrap=True))
        scroller = Gtk.ScrolledWindow(min_content_height=260, propagate_natural_height=True,
                                      hscrollbar_policy=Gtk.PolicyType.NEVER, child=box)
        dialog.set_extra_child(scroller)
        if first_time:
            dialog.add_response("quit", "Salir")
            dialog.add_response("accept", "Lo entiendo")
            dialog.set_response_appearance("accept", Adw.ResponseAppearance.SUGGESTED)
            dialog.set_default_response("accept")
            dialog.set_close_response("quit")
        else:
            dialog.add_response("close", "Cerrar")

        def answered(_d: Adw.AlertDialog, response: str) -> None:
            if not first_time:
                return
            if response == "accept":
                self.settings.legal_accepted = True
                self.settings.save()
                self._offer_pending()
            else:
                self.close()

        dialog.connect("response", answered)
        dialog.present(self)

    def _offer_pending(self) -> None:
        entries = PendingQueue.load()
        if not entries:
            return
        dialog = Adw.AlertDialog(
            heading="Descargas sin terminar",
            body="Se cerró la app con estas descargas a medias. Marca las que quieras "
                 "seguir: se aprovecha lo ya descargado.")
        box = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        box.add_css_class("boxed-list")
        checks: list[tuple[Gtk.CheckButton, object]] = []
        for entry in entries:
            row = Adw.ActionRow(title=GLib.markup_escape_text(entry.title or entry.url),
                                subtitle=entry.kind.short_title)
            check = Gtk.CheckButton(active=True, valign=Gtk.Align.CENTER)
            row.add_prefix(check)
            row.set_activatable_widget(check)
            box.append(row)
            checks.append((check, entry))
        dialog.set_extra_child(Gtk.ScrolledWindow(child=box, min_content_height=120,
                                                  max_content_height=320,
                                                  propagate_natural_height=True))
        dialog.add_response("discard", "Descartar")
        dialog.add_response("resume", "Seguir con las marcadas")
        dialog.set_response_appearance("resume", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_response_appearance("discard", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response("resume")
        dialog.set_close_response("later")

        def answered(_d: Adw.AlertDialog, response: str) -> None:
            if response == "resume":
                chosen = [e for c, e in checks if c.get_active()]
                PendingQueue.clear()
                self.downloads.resume(chosen)       # type: ignore[arg-type]
            elif response == "discard":
                PendingQueue.clear()

        dialog.connect("response", answered)
        dialog.present(self)

    def _on_close(self, *_args: object) -> bool:
        summary = self.downloads.queue.summary()
        if summary.running == 0:
            return False
        dialog = Adw.AlertDialog(
            heading="Hay descargas en marcha",
            body=f"Si cierras, se detienen {summary.running}. Lo descargado se conserva y la "
                 "próxima vez podrás seguir donde lo dejaste.")
        dialog.add_response("cancel", "Seguir descargando")
        dialog.add_response("close", "Cerrar")
        dialog.set_response_appearance("close", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_close_response("cancel")

        def answered(_d: Adw.AlertDialog, response: str) -> None:
            if response == "close":
                self.downloads.queue.stop_for_exit()
                self.destroy()

        dialog.connect("response", answered)
        dialog.present(self)
        return True
