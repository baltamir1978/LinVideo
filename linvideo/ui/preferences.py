"""Ajustes: se guardan al momento, sin botón de aceptar."""

from collections.abc import Callable
from enum import Enum
from pathlib import Path
from typing import Any, TypeVar

from gi.repository import Adw, Gio, Gtk

from .. import paths, tools, updater
from ..models import CookieSource, FilenameCleanup, MediaKind, VideoResolution
from ..settings import Settings
from . import util

E = TypeVar("E", bound=Enum)


class PreferencesDialog(Adw.PreferencesDialog):
    def __init__(self, settings: Settings, on_change: Callable[[], None]) -> None:
        super().__init__(title="Ajustes", search_enabled=False)
        self.settings = settings
        self._on_change = on_change
        o = settings.options

        # --- General ---
        general = Adw.PreferencesPage(title="General", icon_name="preferences-system-symbolic")
        self.add(general)

        where = Adw.PreferencesGroup(title="Descargas")
        general.add(where)
        self.folder_row = Adw.ActionRow(title="Carpeta de destino",
                                        subtitle=str(settings.destination_path()))
        choose = Gtk.Button(label="Cambiar…", valign=Gtk.Align.CENTER)
        choose.connect("clicked", lambda *_: self._choose_folder())
        self.folder_row.add_suffix(choose)
        reset = util.icon_button("edit-undo-symbolic", "Volver a la carpeta de descargas")
        reset.connect("clicked", lambda *_: self._set_folder(""))
        self.folder_row.add_suffix(reset)
        where.add(self.folder_row)
        where.add(self._combo("Formato por omisión", list(MediaKind), settings.kind,
                              lambda v: setattr(settings, "kind", v)))
        where.add(self._combo("Techo de resolución", list(VideoResolution), o.resolution,
                              lambda v: setattr(o, "resolution", v)))
        where.add(self._spin("Descargas simultáneas", settings.max_concurrent, 1, 8,
                             lambda v: setattr(settings, "max_concurrent", v)))
        where.add(self._switch("Descargar la lista completa",
                               "Si el enlace es una lista de reproducción, bajarla entera",
                               o.download_playlist, lambda v: setattr(o, "download_playlist", v)))
        where.add(self._switch("Ofrecer el enlace copiado",
                               "Al volver a la ventana con un enlace en el portapapeles",
                               settings.watch_clipboard,
                               lambda v: setattr(settings, "watch_clipboard", v)))

        # --- Archivos ---
        files = Adw.PreferencesPage(title="Archivos", icon_name="document-properties-symbolic")
        self.add(files)
        names = Adw.PreferencesGroup(title="Nombre del archivo")
        files.add(names)
        def set_cleanup(value: FilenameCleanup) -> None:
            o.filename_cleanup = value
            cleanup.set_subtitle(value.help)
        cleanup = self._combo("Limpieza del nombre", list(FilenameCleanup), o.filename_cleanup,
                              set_cleanup)
        cleanup.set_subtitle(o.filename_cleanup.help)
        names.add(cleanup)
        names.add(self._switch("Conservar el identificador",
                               "Deja el [id] del vídeo al final del nombre",
                               o.keep_identifier, lambda v: setattr(o, "keep_identifier", v)))
        meta = Adw.PreferencesGroup(title="Contenido")
        files.add(meta)
        meta.add(self._switch("Metadatos", "Título, artista, fecha y descripción",
                              o.embed_metadata, lambda v: setattr(o, "embed_metadata", v)))
        meta.add(self._switch("Artista y título a partir del nombre",
                              "En audio, si el vídeo se llama «Artista - Título»",
                              o.smart_audio_tags, lambda v: setattr(o, "smart_audio_tags", v)))
        meta.add(self._switch("Portada en el audio", "La miniatura, recortada en cuadrado",
                              o.embed_thumbnail, lambda v: setattr(o, "embed_thumbnail", v)))
        meta.add(self._switch("Subtítulos en el vídeo", "Español e inglés, si los hay",
                              o.embed_subtitles, lambda v: setattr(o, "embed_subtitles", v)))
        gif = Adw.PreferencesGroup(title="GIF")
        files.add(gif)
        gif.add(self._spin("Fotogramas por segundo", o.gif_fps, 1, 50,
                           lambda v: setattr(o, "gif_fps", v)))
        gif.add(self._spin("Ancho en píxeles", o.gif_width, 64, 1920,
                           lambda v: setattr(o, "gif_width", v), step=16))

        # --- Red ---
        network = Adw.PreferencesPage(title="Red", icon_name="network-wireless-symbolic")
        self.add(network)
        net = Adw.PreferencesGroup(
            title="Conexión",
            description="Las cookies sirven para las webs que piden confirmar la edad o "
                        "iniciar sesión: elige el navegador donde tengas la sesión abierta. "
                        "Las lee yt-dlp en este equipo y no salen de él.")
        network.add(net)
        net.add(self._combo("Cookies del navegador", list(CookieSource), o.cookie_source,
                            lambda v: setattr(o, "cookie_source", v)))
        net.add(self._entry("Límite de velocidad", o.speed_limit, "Sin límite (ej.: 2M, 500K)",
                            lambda v: setattr(o, "speed_limit", v)))
        net.add(self._spin("Fragmentos simultáneos", o.concurrent_fragments, 1, 16,
                           lambda v: setattr(o, "concurrent_fragments", v)))
        advanced = Adw.PreferencesGroup(title="Avanzado")
        network.add(advanced)
        advanced.add(self._entry("Opciones extra de yt-dlp", o.extra_arguments,
                                 "Se respetan las comillas",
                                 lambda v: setattr(o, "extra_arguments", v)))

        # --- Herramientas ---
        tools_page = Adw.PreferencesPage(title="Herramientas",
                                         icon_name="applications-utilities-symbolic")
        self.add(tools_page)
        group = Adw.PreferencesGroup(title="Programas")
        tools_page.add(group)
        self.ytdlp_row = Adw.ActionRow(title="yt-dlp", subtitle="Comprobando…")
        self.update_button = Gtk.Button(label="Actualizar", valign=Gtk.Align.CENTER)
        self.update_button.connect("clicked", lambda *_: self._update_ytdlp())
        self.ytdlp_row.add_suffix(self.update_button)
        group.add(self.ytdlp_row)
        ffmpeg = tools.ffmpeg()
        group.add(Adw.ActionRow(title="FFmpeg", subtitle=str(ffmpeg) if ffmpeg else
                                "No está instalado: sudo apt install ffmpeg"))
        group.add(self._switch("Actualizar yt-dlp solo",
                               "Como mucho una comprobación al día, al abrir",
                               settings.auto_update,
                               lambda v: setattr(settings, "auto_update", v)))
        where_group = Adw.PreferencesGroup(title="Dónde guarda las cosas")
        tools_page.add(where_group)
        for title, path in (("Ajustes", paths.config_dir()),
                            ("Descargas a medias y yt-dlp", paths.data_dir())):
            row = Adw.ActionRow(title=title, subtitle=str(path))
            button = util.icon_button("folder-open-symbolic", "Abrir")
            button.connect("clicked", lambda _b, p=path: self._open_dir(p))
            row.add_suffix(button)
            where_group.add(row)
        self._show_ytdlp()

    # --- Filas ------------------------------------------------------------------------

    def _saved(self) -> None:
        self.settings.save()
        self._on_change()

    def _combo(self, title: str, values: list[E], current: E,
               setter: Callable[[E], Any]) -> Adw.ComboRow:
        row = Adw.ComboRow(title=title,
                           model=Gtk.StringList.new([getattr(v, "title") for v in values]))
        row.set_selected(values.index(current))

        def changed(*_: object) -> None:
            setter(values[row.get_selected()])
            self._saved()
        row.connect("notify::selected", changed)
        return row

    def _switch(self, title: str, subtitle: str, current: bool,
                setter: Callable[[bool], Any]) -> Adw.SwitchRow:
        row = Adw.SwitchRow(title=title, subtitle=subtitle, active=current)

        def changed(*_: object) -> None:
            setter(row.get_active())
            self._saved()
        row.connect("notify::active", changed)
        return row

    def _spin(self, title: str, current: int, low: int, high: int,
              setter: Callable[[int], Any], step: int = 1) -> Adw.SpinRow:
        row = Adw.SpinRow.new_with_range(low, high, step)
        row.set_title(title)
        row.set_value(current)

        def changed(*_: object) -> None:
            setter(int(row.get_value()))
            self._saved()
        row.connect("notify::value", changed)
        return row

    def _entry(self, title: str, current: str, hint: str,
               setter: Callable[[str], Any]) -> Adw.EntryRow:
        row = Adw.EntryRow(title=f"{title} — {hint}" if not current else title, text=current,
                           show_apply_button=True)

        def apply(*_: object) -> None:
            setter(row.get_text().strip())
            self._saved()
            util.toast(self, "Guardado")
        row.connect("apply", apply)
        return row

    def _open_dir(self, path: Path) -> None:
        path.mkdir(parents=True, exist_ok=True)
        util.show_in_folder(self.get_root(), path)

    # --- Carpeta ---------------------------------------------------------------------

    def _choose_folder(self) -> None:
        dialog = Gtk.FileDialog(title="Carpeta de destino", modal=True)
        dialog.set_initial_folder(Gio.File.new_for_path(str(self.settings.destination_path())))

        def picked(_d: Gtk.FileDialog, result: Gio.AsyncResult) -> None:
            try:
                folder = dialog.select_folder_finish(result)
            except Exception:       # noqa: BLE001 — cancelado
                return
            if folder is not None and folder.get_path():
                self._set_folder(folder.get_path())

        dialog.select_folder(self.get_root(), None, picked)

    def _set_folder(self, path: str) -> None:
        self.settings.destination = path
        self.folder_row.set_subtitle(str(self.settings.destination_path()))
        self._saved()

    # --- yt-dlp ------------------------------------------------------------------------

    def _show_ytdlp(self) -> None:
        def look() -> str:
            found = tools.ytdlp()
            if found is None:
                return "No está instalado: pulsa «Actualizar» para bajarlo"
            version = tools.version(found) or "versión desconocida"
            own = Path(found).parent == paths.bin_dir()
            return f"{version} · {'copia propia' if own else found}"
        util.background(look, self.ytdlp_row.set_subtitle)

    def _update_ytdlp(self) -> None:
        self.update_button.set_sensitive(False)
        self.ytdlp_row.set_subtitle("Descargando la última versión…")

        def done(version: str) -> None:
            self.update_button.set_sensitive(True)
            util.toast(self, f"yt-dlp actualizado a {version}")
            self._show_ytdlp()

        def failed(error: BaseException) -> None:
            self.update_button.set_sensitive(True)
            self.ytdlp_row.set_subtitle(f"No se pudo actualizar: {error}")

        util.background(updater.update, done, failed)
