"""Pestaña «Buscar»: una web, una categoría o todas, con miniaturas y vista previa."""

from collections.abc import Callable

from gi.repository import Adw, Gtk, Pango

from ..models import MediaKind
from ..search import (FederatedResults, SearchCategory, SearchResult, SearchScope, SearchSource,
                      search, search_many)
from . import util

# Lo que se ofrece en el desplegable, en este orden.
SCOPES: list[SearchScope] = [
    SearchScope(source=SearchSource.YOUTUBE),
    SearchScope.everywhere(),
    *(SearchScope(category=c) for c in SearchCategory),
    *(SearchScope(source=s) for s in SearchSource if s is not SearchSource.YOUTUBE),
]


def _scope_title(scope: SearchScope) -> str:
    if scope.source is None:
        return f"— {scope.title} —"
    return scope.title


class ResultRow(Gtk.ListBoxRow):
    def __init__(self, result: SearchResult, page: "SearchPage", show_source: bool) -> None:
        super().__init__(activatable=False, selectable=False)
        self.result = result
        box = Gtk.Box(spacing=12, margin_top=8, margin_bottom=8, margin_start=8, margin_end=8)
        self.set_child(box)

        frame = Gtk.Overlay()
        box.append(frame)
        picture = Gtk.Picture(content_fit=Gtk.ContentFit.COVER, width_request=160,
                              height_request=90, can_shrink=True)
        picture.add_css_class("card")
        frame.set_child(picture)
        if result.thumbnail_url:
            util.THUMBNAILS.load(result.thumbnail_url, picture.set_paintable)
        if result.duration_text:
            badge = util.label(result.duration_text, css=("caption", "osd"))
            badge.set_halign(Gtk.Align.END)
            badge.set_valign(Gtk.Align.END)
            badge.set_margin_end(4)
            badge.set_margin_bottom(4)
            frame.add_overlay(badge)

        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, hexpand=True,
                       valign=Gtk.Align.CENTER)
        box.append(text)
        title = util.label(result.title, css=("heading",), wrap=True)
        title.set_lines(2)
        title.set_ellipsize(Pango.EllipsizeMode.END)
        text.append(title)
        details = [d for d in (result.source.title if show_source else None,
                               result.uploader, result.views_text) if d]
        if details:
            text.append(util.label("  ·  ".join(details), css=("caption", "dim-label"),
                                   ellipsize=True))

        buttons = Gtk.Box(spacing=4, valign=Gtk.Align.CENTER)
        box.append(buttons)
        preferred = result.source.preferred_kind
        download = Adw.SplitButton(label=preferred.short_title,
                                   tooltip_text=f"Descargar como {preferred.title}")
        download.add_css_class("suggested-action")
        download.connect("clicked", lambda *_: page.download(result, preferred))
        menu = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        popover = Gtk.Popover(child=menu)
        for kind in MediaKind:
            item = Gtk.Button(label=kind.title)
            item.add_css_class("flat")
            item.connect("clicked", self._choose, popover, page, kind)
            menu.append(item)
        download.set_popover(popover)
        buttons.append(download)
        preview = util.icon_button("media-playback-start-symbolic", "Vista previa")
        preview.connect("clicked", lambda *_: page.preview(result))
        buttons.append(preview)
        browser = util.icon_button("web-browser-symbolic", "Abrir en el navegador")
        browser.connect("clicked", lambda *_: util.open_uri(self.get_root(), result.page_url))
        buttons.append(browser)


    def _choose(self, _button: Gtk.Button, popover: Gtk.Popover, page: "SearchPage",
                kind: MediaKind) -> None:
        popover.popdown()
        page.download(self.result, kind)


class SearchPage(Gtk.Box):
    def __init__(self, on_download: Callable[[SearchResult, MediaKind], None]) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self._on_download = on_download
        self._query = ""
        self._scope = SCOPES[0]
        self._page = 1
        self._generation = 0
        self._shown: set[str] = set()
        self._busy = False

        clamp = Adw.Clamp(maximum_size=900, tightening_threshold=600)
        self.append(clamp)
        bar = Gtk.Box(spacing=8, margin_top=14, margin_bottom=8, margin_start=12, margin_end=12)
        clamp.set_child(bar)
        self.scope = Gtk.DropDown.new_from_strings([_scope_title(s) for s in SCOPES])
        self.scope.set_tooltip_text("Dónde buscar")
        self.scope.connect("notify::selected", lambda *_: self._scope_changed())
        bar.append(self.scope)
        self.entry = Gtk.SearchEntry(hexpand=True, placeholder_text="Buscar vídeos o audio")
        self.entry.connect("activate", lambda *_: self.run_search())
        bar.append(self.entry)
        button = Gtk.Button(label="Buscar")
        button.add_css_class("suggested-action")
        button.connect("clicked", lambda *_: self.run_search())
        bar.append(button)

        self.stack = Gtk.Stack(vexpand=True)
        self.append(self.stack)
        self.hint = Adw.StatusPage(icon_name="system-search-symbolic", title="Buscar")
        self.stack.add_named(self.hint, "hint")
        loading = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                          valign=Gtk.Align.CENTER)
        loading.append(Adw.Spinner(width_request=32, height_request=32))
        self.loading_label = util.label("Buscando…", css=("dim-label",), xalign=0.5)
        loading.append(self.loading_label)
        self.stack.add_named(loading, "loading")
        self.empty = Adw.StatusPage(icon_name="edit-find-symbolic", title="Sin resultados")
        self.stack.add_named(self.empty, "empty")

        scroller = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.stack.add_named(scroller, "results")
        list_clamp = Adw.Clamp(maximum_size=900, tightening_threshold=600)
        scroller.set_child(list_clamp)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10,
                      margin_top=6, margin_bottom=18, margin_start=12, margin_end=12)
        list_clamp.set_child(box)
        self.status = util.label(css=("caption", "dim-label"), wrap=True)
        box.append(self.status)
        self.list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self.list.add_css_class("boxed-list")
        box.append(self.list)
        self.more = Gtk.Button(label="Más resultados", halign=Gtk.Align.CENTER)
        self.more.add_css_class("pill")
        self.more.connect("clicked", lambda *_: self._load_more())
        box.append(self.more)

        self._scope_changed()

    def focus(self) -> None:
        self.entry.grab_focus()

    def _scope_changed(self) -> None:
        self._scope = SCOPES[self.scope.get_selected()]
        scope = self._scope
        if scope.source is not None:
            self.hint.set_title(f"Buscar en {scope.source.title}")
            self.hint.set_description(scope.source.hint)
        else:
            names = ", ".join(s.title for s in scope.sources)
            self.hint.set_title(f"Buscar en {scope.title.lower()}")
            self.hint.set_description(f"Se consulta a la vez: {names}. Los resultados se "
                                      "mezclan para que ninguna web acapare la lista.")
        if not self._query:
            self.stack.set_visible_child_name("hint")

    def run_search(self) -> None:
        query = self.entry.get_text().strip()
        if not query:
            return
        self._query = query
        self._page = 1
        self._generation += 1
        self._shown.clear()
        while (row := self.list.get_row_at_index(0)) is not None:
            self.list.remove(row)
        self.loading_label.set_text(f"Buscando «{query}» en {self._scope.title}…")
        self.stack.set_visible_child_name("loading")
        self._fetch()

    def _load_more(self) -> None:
        if self._busy:
            return
        self._page += 1
        self._fetch()

    def _fetch(self) -> None:
        self._busy = True
        self.more.set_sensitive(False)
        generation, query, scope, page = self._generation, self._query, self._scope, self._page

        if not scope.is_multi:
            source = scope.sources[0]

            def single() -> FederatedResults:
                try:
                    return FederatedResults(results=search(query, source, 24, page))
                except Exception as error:      # noqa: BLE001
                    from ..search import describe
                    return FederatedResults(failures=[(source, describe(error))])
            util.background(single, lambda r: self._arrived(generation, r, 0, final=True))
            return

        def partial(found: FederatedResults, remaining: int) -> None:
            util.on_main(self._arrived, generation, found, remaining, remaining == 0)

        util.background(lambda: search_many(query, scope.sources, 10, page, partial))

    def _arrived(self, generation: int, found: FederatedResults, remaining: int,
                 final: bool) -> None:
        if generation != self._generation:
            return              # una búsqueda anterior que contesta tarde
        multi = self._scope.is_multi
        added = 0
        for result in found.results:
            key = result.page_url
            if key in self._shown:
                continue
            self._shown.add(key)
            self.list.append(ResultRow(result, self, show_source=multi))
            added += 1
        has_rows = self.list.get_row_at_index(0) is not None
        messages: list[str] = []
        if remaining:
            messages.append(f"Faltan {remaining} webs por contestar…")
        if found.failures:
            failed = "; ".join(f"{s.title}: {why}" for s, why in found.failures)
            messages.append(f"No contestaron: {failed}")
        self.status.set_text("\n".join(messages))
        self.status.set_visible(bool(messages))
        if has_rows:
            self.stack.set_visible_child_name("results")
        elif final:
            self.empty.set_description(
                "\n".join(messages) if found.failures else
                f"Nada para «{self._query}» en {self._scope.title}. Prueba con otras palabras.")
            self.stack.set_visible_child_name("empty")
        if final:
            self._busy = False
            self.more.set_sensitive(True)
            self.more.set_visible(has_rows and (added > 0 or self._page == 1))

    def download(self, result: SearchResult, kind: MediaKind) -> None:
        self._on_download(result, kind)

    def preview(self, result: SearchResult) -> None:
        from .preview_window import PreviewWindow
        window = PreviewWindow(result.page_url, result.title,
                               on_download=lambda: self._on_download(
                                   result, result.source.preferred_kind))
        window.set_transient_for(self.get_root())
        window.present()
