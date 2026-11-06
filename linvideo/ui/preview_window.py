"""Vista previa sin descargar: GStreamer `playbin3` pintando en un Gtk.Picture."""

from collections.abc import Callable

import gi

gi.require_version("Gst", "1.0")
from gi.repository import Adw, GLib, Gst, Gtk  # noqa: E402

from .. import formatters, preview  # noqa: E402
from ..preview import PreviewKind, PreviewStream  # noqa: E402
from . import util  # noqa: E402

Gst.init(None)


class PreviewWindow(Adw.Window):
    def __init__(self, link: str, title: str, on_download: Callable[[], None]) -> None:
        super().__init__(title=title or "Vista previa", default_width=854, default_height=560)
        self._player: Gst.Element | None = None
        self._timer = 0
        self._seeking = False
        self._duration = 0
        self._on_download = on_download

        view = Adw.ToolbarView()
        self.set_content(view)
        header = Adw.HeaderBar()
        header.set_title_widget(Adw.WindowTitle(title=title or "Vista previa", subtitle=""))
        self.window_title = header.get_title_widget()
        download = Gtk.Button(label="Descargar")
        download.add_css_class("suggested-action")
        download.connect("clicked", lambda *_: self._download())
        header.pack_end(download)
        view.add_top_bar(header)

        self.stack = Gtk.Stack()
        view.set_content(self.stack)
        loading = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                          valign=Gtk.Align.CENTER)
        loading.append(Adw.Spinner(width_request=32, height_request=32))
        loading.append(util.label("Buscando un flujo que se pueda reproducir…",
                                  css=("dim-label",), xalign=0.5))
        self.stack.add_named(loading, "loading")
        self.error = Adw.StatusPage(icon_name="dialog-warning-symbolic",
                                    title="No se puede previsualizar")
        open_button = Gtk.Button(label="Abrir en el navegador", halign=Gtk.Align.CENTER)
        open_button.add_css_class("pill")
        open_button.connect("clicked", lambda *_: util.open_uri(self, link))
        self.error.set_child(open_button)
        self.stack.add_named(self.error, "error")

        self.picture = Gtk.Picture(hexpand=True, vexpand=True)
        self.picture.add_css_class("preview-video")
        self.audio_page = Adw.StatusPage(icon_name="audio-x-generic-symbolic",
                                         title="Sólo audio")
        self.media = Gtk.Stack(vexpand=True)
        self.media.add_named(self.picture, "video")
        self.media.add_named(self.audio_page, "audio")
        self.stack.add_named(self.media, "player")

        controls = Gtk.Box(spacing=8, margin_top=6, margin_bottom=6, margin_start=10,
                           margin_end=10)
        view.add_bottom_bar(controls)
        self.controls = controls
        controls.set_sensitive(False)
        self.play_button = util.icon_button("media-playback-pause-symbolic", "Pausa")
        self.play_button.connect("clicked", lambda *_: self._toggle())
        controls.append(self.play_button)
        self.position = util.label("0:00", css=("numeric", "caption"))
        controls.append(self.position)
        self.scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 1, 1)
        self.scale.set_hexpand(True)
        self.scale.set_draw_value(False)
        self.scale.connect("change-value", self._on_seek)
        controls.append(self.scale)
        self.length = util.label("", css=("numeric", "caption"))
        controls.append(self.length)
        self.volume = Gtk.ScaleButton(icons=["audio-volume-muted-symbolic",
                                             "audio-volume-high-symbolic",
                                             "audio-volume-low-symbolic",
                                             "audio-volume-medium-symbolic"])
        self.volume.set_adjustment(Gtk.Adjustment(value=0.8, lower=0, upper=1,
                                                  step_increment=0.05))
        self.volume.connect("value-changed", lambda _b, v: self._set_volume(v))
        controls.append(self.volume)

        self.connect("close-request", self._on_close)
        util.background(lambda: preview.resolve(link), self._resolved, self._failed)

    def _download(self) -> None:
        self._on_download()
        util.toast(self, "Añadido a la cola")

    def _failed(self, error: BaseException) -> None:
        self.error.set_description(str(error))
        self.stack.set_visible_child_name("error")

    def _resolved(self, stream: PreviewStream) -> None:
        if self.get_application() is None and not self.get_visible():
            return
        player = (Gst.ElementFactory.make("playbin3", None)
                  or Gst.ElementFactory.make("playbin", None))
        sink = Gst.ElementFactory.make("gtk4paintablesink", None)
        if player is None or sink is None:
            self._failed(RuntimeError("Falta GStreamer con soporte para GTK 4 "
                                      "(paquetes gstreamer1.0-gtk4 y gstreamer1.0-libav)."))
            return
        self.picture.set_paintable(sink.get_property("paintable"))
        player.set_property("video-sink", sink)
        player.set_property("uri", stream.url)
        player.set_property("volume", 0.8)
        player.connect("source-setup", lambda _p, source: self._headers(source, stream))
        bus = player.get_bus()
        bus.add_signal_watch()
        bus.connect("message::error", self._on_error)
        bus.connect("message::eos", lambda *_: self._set_playing(False))
        self._player = player
        self.window_title.set_subtitle(stream.kind.value)
        self.media.set_visible_child_name("audio" if stream.kind is PreviewKind.AUDIO
                                          else "video")
        self.stack.set_visible_child_name("player")
        self.controls.set_sensitive(True)
        player.set_state(Gst.State.PLAYING)
        self._timer = GLib.timeout_add(250, self._tick)

    @staticmethod
    def _headers(source: Gst.Element, stream: PreviewStream) -> None:
        names = [p.name for p in source.list_properties()]
        if "user-agent" in names and "User-Agent" in stream.headers:
            source.set_property("user-agent", stream.headers["User-Agent"])
        if "extra-headers" in names:
            extra = Gst.Structure.new_empty("extra-headers")
            for key, value in stream.headers.items():
                if key.lower() != "user-agent":
                    extra.set_value(key, value)
            source.set_property("extra-headers", extra)

    def _on_error(self, _bus: Gst.Bus, message: Gst.Message) -> None:
        error, _debug = message.parse_error()
        self._stop()
        self._failed(RuntimeError(f"GStreamer: {error.message}"))

    def _tick(self) -> bool:
        if self._player is None:
            return False
        ok, position = self._player.query_position(Gst.Format.TIME)
        ok_d, duration = self._player.query_duration(Gst.Format.TIME)
        if ok_d and duration > 0:
            self._duration = duration
            self.scale.set_range(0, duration / Gst.SECOND)
            self.length.set_text(formatters.duration(duration / Gst.SECOND))
        if ok and not self._seeking:
            self.scale.set_value(position / Gst.SECOND)
            self.position.set_text(formatters.duration(position / Gst.SECOND))
        return True

    def _on_seek(self, _scale: Gtk.Scale, _scroll: object, value: float) -> bool:
        if self._player is not None and self._duration > 0:
            self._player.seek_simple(Gst.Format.TIME,
                                     Gst.SeekFlags.FLUSH | Gst.SeekFlags.KEY_UNIT,
                                     int(value * Gst.SECOND))
        return False

    def _toggle(self) -> None:
        if self._player is None:
            return
        _ok, state, _pending = self._player.get_state(0)
        self._set_playing(state != Gst.State.PLAYING)

    def _set_playing(self, playing: bool) -> None:
        if self._player is None:
            return
        self._player.set_state(Gst.State.PLAYING if playing else Gst.State.PAUSED)
        self.play_button.set_icon_name("media-playback-pause-symbolic" if playing
                                       else "media-playback-start-symbolic")
        self.play_button.set_tooltip_text("Pausa" if playing else "Reproducir")

    def _set_volume(self, value: float) -> None:
        if self._player is not None:
            self._player.set_property("volume", value)

    def _stop(self) -> None:
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = 0
        if self._player is not None:
            self._player.set_state(Gst.State.NULL)
            self._player.get_bus().remove_signal_watch()
            self._player = None

    def _on_close(self, *_args: object) -> bool:
        self._stop()
        return False
