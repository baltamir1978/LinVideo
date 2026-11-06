"""La cola de descargas de la ventana: varias a la vez, estado de cada una y el lote.

No sabe nada de GTK: avisa con `on_change(item)` desde el hilo que toque, y la interfaz
lo pasa al hilo principal. Así se puede probar sin pantalla (tests/test_queue.py).
"""

import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

from .download import (DownloadJob, DownloadRequest, Event, Failed, Log, ProducedFile, Progress,
                       Stage, Title)
from .settings import PendingEntry, PendingQueue

# Una descarga que ya está convirtiendo con ffmpeg cuenta como casi terminada.
POSTPROCESS_FRACTION = 0.95
LOG_LIMIT = 2000


class JobState(Enum):
    WAITING = "Esperando"
    RUNNING = "Descargando"
    DONE = "Terminada"
    FAILED = "Falló"
    CANCELLED = "Cancelada"

    @property
    def finished(self) -> bool:
        return self in (JobState.DONE, JobState.FAILED, JobState.CANCELLED)


@dataclass
class QueueItem:
    entry: PendingEntry
    state: JobState = JobState.WAITING
    title: str = ""
    fraction: float = 0.0          # -1 si no se sabe el total
    speed: str = ""
    speed_bytes: float = 0.0
    eta: str = ""
    size: str = ""
    stage: str = ""
    error: str = ""
    files: list[Path] = field(default_factory=list)
    log: list[str] = field(default_factory=list)
    job: DownloadJob | None = None

    @property
    def display_title(self) -> str:
        return self.title or self.entry.title or self.entry.url

    @property
    def batch_fraction(self) -> float:
        """Lo que aporta al porcentaje del lote (0…1)."""
        if self.state is JobState.DONE:
            return 1.0
        if self.state is not JobState.RUNNING:
            return 0.0
        if self.stage:
            return POSTPROCESS_FRACTION
        return max(0.0, self.fraction) * POSTPROCESS_FRACTION


@dataclass(frozen=True)
class BatchSummary:
    total: int          # sin contar las canceladas ni las fallidas
    done: int
    running: int
    waiting: int
    failed: int
    fraction: float     # 0…1
    speed_bytes: float

    @property
    def unfinished(self) -> int:
        return self.running + self.waiting

    @property
    def active(self) -> bool:
        return self.unfinished > 0


Starter = Callable[[Callable[[], None]], None]


def _thread_starter(work: Callable[[], None]) -> None:
    threading.Thread(target=work, daemon=True).start()


class DownloadQueue:
    def __init__(self, max_concurrent: Callable[[], int],
                 on_change: Callable[[QueueItem], None],
                 persist: bool = True,
                 starter: Starter = _thread_starter,
                 job_factory: Callable[[DownloadRequest], DownloadJob] = DownloadJob) -> None:
        self._max = max_concurrent
        self._on_change = on_change
        self._persist = persist
        self._start = starter
        self._job_factory = job_factory
        self._lock = threading.RLock()
        self.items: list[QueueItem] = []

    # --- Lo que pide la interfaz -----------------------------------------------------

    def add(self, entry: PendingEntry) -> QueueItem:
        item = QueueItem(entry=entry)
        with self._lock:
            self.items.append(item)
        self._changed(item)
        self._pump()
        return item

    def cancel(self, item: QueueItem) -> None:
        with self._lock:
            if item.state.finished:
                return
            job = item.job
            item.state = JobState.CANCELLED
            item.speed = item.eta = item.stage = ""
            item.speed_bytes = 0.0
        if job is not None:
            job.cancel()
        self._changed(item)
        self._pump()

    def cancel_all(self) -> None:
        with self._lock:
            pending = [i for i in self.items if not i.state.finished]
        for item in pending:
            self.cancel(item)

    def stop_for_exit(self) -> None:
        """Al cerrar la app: se paran los procesos, pero la cola pendiente se queda tal
        cual en disco para ofrecerla al volver."""
        with self._lock:
            self._save()
            self._persist = False
            jobs = [i.job for i in self.items if i.state is JobState.RUNNING and i.job]
        for job in jobs:
            job.cancel()

    def retry(self, item: QueueItem) -> None:
        with self._lock:
            if item.state not in (JobState.FAILED, JobState.CANCELLED):
                return
            item.state = JobState.WAITING
            item.error = item.stage = item.speed = item.eta = ""
            item.fraction = 0.0
            item.speed_bytes = 0.0
            item.files = []
            item.job = None
        self._changed(item)
        self._pump()

    def remove(self, item: QueueItem) -> None:
        self.cancel(item)
        with self._lock:
            if item in self.items:
                self.items.remove(item)
        self._save()

    def clear_finished(self) -> list[QueueItem]:
        with self._lock:
            gone = [i for i in self.items if i.state.finished]
            self.items = [i for i in self.items if not i.state.finished]
        return gone

    def summary(self) -> BatchSummary:
        with self._lock:
            counted = [i for i in self.items
                       if i.state not in (JobState.CANCELLED, JobState.FAILED)]
            total = len(counted)
            return BatchSummary(
                total=total,
                done=sum(1 for i in counted if i.state is JobState.DONE),
                running=sum(1 for i in counted if i.state is JobState.RUNNING),
                waiting=sum(1 for i in counted if i.state is JobState.WAITING),
                failed=sum(1 for i in self.items if i.state is JobState.FAILED),
                fraction=(sum(i.batch_fraction for i in counted) / total) if total else 0.0,
                speed_bytes=sum(i.speed_bytes for i in counted if i.state is JobState.RUNNING),
            )

    # --- Por dentro --------------------------------------------------------------------

    def _pump(self) -> None:
        """Arranca las que esperan mientras haya hueco."""
        to_start: list[QueueItem] = []
        with self._lock:
            running = sum(1 for i in self.items if i.state is JobState.RUNNING)
            for item in self.items:
                if running >= max(1, self._max()):
                    break
                if item.state is JobState.WAITING:
                    item.state = JobState.RUNNING
                    entry = item.entry
                    item.job = self._job_factory(DownloadRequest(
                        url=entry.url, kind=entry.kind, destination=Path(entry.destination),
                        options=entry.options))
                    running += 1
                    to_start.append(item)
        for item in to_start:
            self._changed(item)
            self._start(lambda item=item: self._run(item))  # type: ignore[misc]

    def _run(self, item: QueueItem) -> None:
        job = item.job
        assert job is not None
        try:
            Path(item.entry.destination).mkdir(parents=True, exist_ok=True)
            ok = job.run(lambda event: self._event(item, event))
        except Exception as error:      # que un fallo raro no deje la fila «descargando»
            ok = False
            self._event(item, Failed(f"Error inesperado: {error}"))
        with self._lock:
            if item.state is JobState.RUNNING and item.job is job:
                if ok:
                    item.state = JobState.DONE
                    item.fraction = 1.0
                elif not item.error:
                    item.state = JobState.FAILED
                    item.error = "La descarga no se completó."
                else:
                    item.state = JobState.FAILED
                item.speed = item.eta = item.stage = ""
                item.speed_bytes = 0.0
        self._changed(item)
        self._pump()

    def _event(self, item: QueueItem, event: Event) -> None:
        with self._lock:
            if item.state is not JobState.RUNNING:
                return
            match event:
                case Title(text=text):
                    item.title = text
                    item.entry.title = text
                case Progress():
                    # yt-dlp baja vídeo y audio por separado: no hay que volver a mostrar
                    # «uniendo» mientras descarga la segunda pista.
                    item.stage = ""
                    item.fraction = event.fraction
                    item.speed = event.speed
                    item.speed_bytes = event.speed_bytes
                    item.eta = event.eta
                    item.size = event.size
                case Stage(text=text):
                    item.stage = text
                    item.speed = item.eta = ""
                    item.speed_bytes = 0.0
                case Log(line=line):
                    item.log.append(line)
                    del item.log[:-LOG_LIMIT]
                    return          # el registro no merece repintar la fila
                case ProducedFile(path=path):
                    item.files.append(path)
                case Failed(message=message):
                    item.error = message
        self._changed(item, save=isinstance(event, Title))

    def _changed(self, item: QueueItem, save: bool = True) -> None:
        if save:
            self._save()
        self._on_change(item)

    def _save(self) -> None:
        """Lo que queda por descargar, para recuperarlo si se cierra a medias."""
        if not self._persist:
            return
        with self._lock:
            entries = [i.entry for i in self.items
                       if i.state in (JobState.WAITING, JobState.RUNNING)]
        PendingQueue.save(entries)
