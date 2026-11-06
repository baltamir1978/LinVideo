"""«Formatos…»: lo que la web ofrece de verdad para un enlace, para elegir uno."""

from collections.abc import Callable

from gi.repository import Adw, Gtk

from .. import formats
from ..formats import MediaFormat
from . import util


class FormatsDialog(Adw.Dialog):
    def __init__(self, link: str, on_choose: Callable[[str, str], None]) -> None:
        super().__init__(title="Formatos disponibles", content_width=620, content_height=560)
        self._on_choose = on_choose

        view = Adw.ToolbarView()
        view.add_top_bar(Adw.HeaderBar())
        self.set_child(view)

        self.stack = Gtk.Stack()
        view.set_content(self.stack)

        loading = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                          valign=Gtk.Align.CENTER)
        spinner = Adw.Spinner(width_request=32, height_request=32)
        loading.append(spinner)
        loading.append(util.label("Preguntando a la web…", css=("dim-label",), xalign=0.5))
        self.stack.add_named(loading, "loading")

        self.error_page = Adw.StatusPage(icon_name="dialog-warning-symbolic",
                                         title="No se pudieron leer los formatos")
        self.stack.add_named(self.error_page, "error")

        scroller = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.stack.add_named(scroller, "list")
        self.content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18,
                               margin_top=12, margin_bottom=18, margin_start=12, margin_end=12)
        scroller.set_child(self.content)
        self.heading = util.label(css=("title-4",), wrap=True)
        self.content.append(self.heading)
        self.content.append(util.label(
            "Al elegir uno de sólo vídeo se le añade la mejor pista de audio (AAC si la hay). "
            "Se aplica a la próxima descarga.", css=("caption", "dim-label"), wrap=True))

        util.background(lambda: formats.inspect(link), self._loaded, self._failed)

    def _failed(self, error: BaseException) -> None:
        self.error_page.set_description(str(error))
        self.stack.set_visible_child_name("error")

    def _loaded(self, result: tuple[str, list[MediaFormat]]) -> None:
        title, found = result
        self.heading.set_text(title)
        groups = [
            ("Vídeo con audio", [f for f in found if f.is_complete]),
            ("Sólo vídeo (se le añade audio)", [f for f in found if f.is_video_only]),
            ("Sólo audio", [f for f in found if f.is_audio_only]),
        ]
        for name, items in groups:
            if not items:
                continue
            group = Adw.PreferencesGroup(title=name)
            self.content.append(group)
            for item in sorted(items, key=lambda f: (f.height, f.bitrate or 0), reverse=True):
                group.add(self._row(item))
        if not found:
            self._failed(RuntimeError("La web no ha devuelto ningún formato."))
            return
        self.stack.set_visible_child_name("list")

    def _row(self, item: MediaFormat) -> Adw.ActionRow:
        details = [item.codec_text, item.ext, item.size_text]
        if item.note:
            details.append(item.note)
        row = Adw.ActionRow(title=item.quality_text, subtitle="  ·  ".join(details),
                            activatable=True)
        row.add_suffix(util.label(item.id, css=("caption", "dim-label", "monospace")))
        row.add_suffix(Gtk.Image.new_from_icon_name("go-next-symbolic"))
        description = f"{item.quality_text} · {item.codec_text} ({item.id})"
        row.connect("activated", lambda *_: self._choose(item.selector, description))
        return row

    def _choose(self, selector: str, description: str) -> None:
        self._on_choose(selector, description)
        self.close()
