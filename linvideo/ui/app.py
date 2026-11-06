"""La aplicación GTK: una sola instancia, acciones, atajos y enlaces `linvideo:`."""

import sys

from gi.repository import Adw, Gio, GLib, Gtk

from .. import APP_ID, __version__, legal, updater
from ..settings import Settings, link_from_argument
from . import util
from .window import MainWindow


class LinVideoApp(Adw.Application):
    def __init__(self) -> None:
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.HANDLES_OPEN)
        self.settings = Settings.load()
        self.window: MainWindow | None = None
        GLib.set_application_name("LinVideo")

    def do_startup(self) -> None:
        Adw.Application.do_startup(self)
        self._action("preferences", self._preferences, ["<Control>comma"])
        self._action("open-folder", self._open_folder, ["<Control><Shift>o"])
        self._action("legal", self._legal)
        self._action("about", self._about)
        self._action("quit", lambda: self.window and self.window.close(), ["<Control>q"])
        self._action("download", lambda: self.window and self.window.downloads.start_download(),
                     ["<Control>Return"])
        self._action("paste-download", self._paste_download, ["<Control><Shift>v"])
        self._action("search", self._focus_search, ["<Control>f"])
        self.set_accels_for_action("win.show-help-overlay", ["<Control>question"])

    def _action(self, name: str, callback: object, accels: list[str] | None = None) -> None:
        action = Gio.SimpleAction.new(name, None)
        action.connect("activate", lambda *_: callback())      # type: ignore[operator]
        self.add_action(action)
        if accels:
            self.set_accels_for_action(f"app.{name}", accels)

    def _ensure_window(self) -> MainWindow:
        if self.window is None:
            self.window = MainWindow(self, self.settings)
            self.window.set_help_overlay(_shortcuts())
            self.window.present()
            GLib.idle_add(self._first_checks)
        else:
            self.window.present()
        return self.window

    def do_activate(self) -> None:
        self._ensure_window()

    def do_open(self, files: list[Gio.File], _n: int, _hint: str) -> None:
        window = self._ensure_window()
        urls = [u for u in (link_from_argument(f.get_uri()) for f in files) if u]
        window.add_urls(urls)

    def _first_checks(self) -> bool:
        if self.window is not None:
            self.window.startup_checks()
        self._maybe_update_ytdlp()
        return False

    def _maybe_update_ytdlp(self) -> None:
        from .. import tools
        if tools.ytdlp() is None:
            # Sin yt-dlp no se puede hacer nada: se baja ya, sin preguntar.
            def done(version: str) -> None:
                if self.window:
                    util.toast(self.window, f"yt-dlp {version} instalado")

            def failed(error: BaseException) -> None:
                if self.window:
                    util.toast(self.window, f"No se pudo bajar yt-dlp: {error}", timeout=8)
            util.background(updater.update, done, failed)
            return

        if not self.settings.auto_update:
            return

        def checked(version: str | None) -> None:
            if version and self.window:
                util.toast(self.window, f"yt-dlp actualizado a {version}")
        util.background(lambda: updater.check_automatically(install=True), checked)

    def _legal(self) -> None:
        if self.window is not None:
            self.window.show_legal()

    def _paste_download(self) -> None:
        if self.window is not None:
            self.window.downloads.paste(start=True)

    def _preferences(self) -> None:
        if self.window is None:
            return
        from .preferences import PreferencesDialog
        PreferencesDialog(self.settings, self._settings_changed).present(self.window)

    def _settings_changed(self) -> None:
        if self.window is not None:
            downloads = self.window.downloads
            downloads.kind.set_selected(list(type(self.settings.kind)).index(self.settings.kind))
            from .download_page import RESOLUTIONS
            downloads.resolution.set_selected(RESOLUTIONS.index(self.settings.options.resolution))
            downloads.queue._pump()     # por si han subido las descargas simultáneas

    def _open_folder(self) -> None:
        path = self.settings.destination_path()
        path.mkdir(parents=True, exist_ok=True)
        util.show_in_folder(self.window, path)

    def _focus_search(self) -> None:
        if self.window is not None:
            self.window.stack.set_visible_child_name("search")
            self.window.search.focus()

    def _about(self) -> None:
        about = Adw.AboutDialog(
            application_name="LinVideo", application_icon=APP_ID, version=__version__,
            developer_name="Bruno Altamirano",
            website="https://github.com/baltamir1978/LinVideo",
            issue_url="https://github.com/baltamir1978/LinVideo/issues",
            comments="Descarga vídeo en MP4 y audio en MP3 con la máxima calidad desde YouTube "
                     "y más de mil webs.\n\n" + legal.SUMMARY,
            license_type=Gtk.License.CUSTOM,
            license=legal.as_text(),
        )
        about.present(self.window)


def _shortcuts() -> Gtk.ShortcutsWindow:
    ui = """
<interface>
  <object class="GtkShortcutsWindow" id="w">
    <property name="modal">1</property>
    <child><object class="GtkShortcutsSection"><property name="section-name">main</property>
      <child><object class="GtkShortcutsGroup"><property name="title">Descargas</property>
        <child><object class="GtkShortcutsShortcut">
          <property name="title">Descargar</property>
          <property name="accelerator">&lt;Control&gt;Return</property></object></child>
        <child><object class="GtkShortcutsShortcut">
          <property name="title">Pegar y descargar</property>
          <property name="accelerator">&lt;Control&gt;&lt;Shift&gt;v</property></object></child>
        <child><object class="GtkShortcutsShortcut">
          <property name="title">Abrir la carpeta de descargas</property>
          <property name="accelerator">&lt;Control&gt;&lt;Shift&gt;o</property></object></child>
      </object></child>
      <child><object class="GtkShortcutsGroup"><property name="title">General</property>
        <child><object class="GtkShortcutsShortcut">
          <property name="title">Buscar</property>
          <property name="accelerator">&lt;Control&gt;f</property></object></child>
        <child><object class="GtkShortcutsShortcut">
          <property name="title">Ajustes</property>
          <property name="accelerator">&lt;Control&gt;comma</property></object></child>
        <child><object class="GtkShortcutsShortcut">
          <property name="title">Salir</property>
          <property name="accelerator">&lt;Control&gt;q</property></object></child>
      </object></child>
    </object></child>
  </object>
</interface>"""
    builder = Gtk.Builder.new_from_string(ui, -1)
    window: Gtk.ShortcutsWindow = builder.get_object("w")
    return window


def run(urls: list[str]) -> int:
    app = LinVideoApp()
    argv = [sys.argv[0], *urls]
    return int(app.run(argv))
