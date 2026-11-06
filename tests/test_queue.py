"""La cola de la ventana, sin GTK ni yt-dlp: trabajos falsos que emiten eventos a mano."""

import threading
from pathlib import Path

import pytest

from linvideo.__main__ import wants_window
from linvideo.download import DownloadRequest, Failed, Progress, ProducedFile, Stage, Title
from linvideo.models import DownloadOptions, MediaKind
from linvideo.queue import DownloadQueue, JobState
from linvideo.settings import PendingEntry, PendingQueue


class FakeJob:
    """Se queda «descargando» hasta que la prueba lo suelta."""

    def __init__(self, request: DownloadRequest) -> None:
        self.request = request
        self.release = threading.Event()
        self.ok = True
        self.events: list[object] = []
        self.cancelled = False

    def cancel(self) -> None:
        self.cancelled = True
        self.release.set()

    def run(self, emit):  # type: ignore[no-untyped-def]
        for event in self.events:
            emit(event)
        self.release.wait(5)
        return self.ok and not self.cancelled


@pytest.fixture
def xdg(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    return tmp_path


def make(tmp_path: Path, limit: int = 1, persist: bool = False):  # type: ignore[no-untyped-def]
    jobs: list[FakeJob] = []
    threads: list[threading.Thread] = []
    changes: list[JobState] = []

    def factory(request: DownloadRequest) -> FakeJob:
        job = FakeJob(request)
        jobs.append(job)
        return job

    def starter(work):  # type: ignore[no-untyped-def]
        t = threading.Thread(target=work)
        threads.append(t)
        t.start()

    queue = DownloadQueue(lambda: limit, lambda item: changes.append(item.state),
                          persist=persist, starter=starter, job_factory=factory)  # type: ignore[arg-type]
    return queue, jobs, threads


def entry(tmp_path: Path, url: str = "https://example.com/v") -> PendingEntry:
    return PendingEntry(url=url, kind=MediaKind.VIDEO_MAX, destination=str(tmp_path / "out"),
                        title="", options=DownloadOptions())


def finish(jobs: list[FakeJob], threads: list[threading.Thread]) -> None:
    for job in jobs:
        job.release.set()
    for t in list(threads):
        t.join(5)


def test_respeta_el_limite_de_simultaneas(tmp_path: Path) -> None:
    queue, jobs, threads = make(tmp_path, limit=2)
    items = [queue.add(entry(tmp_path, f"https://e.com/{i}")) for i in range(3)]
    assert [i.state for i in items] == [JobState.RUNNING, JobState.RUNNING, JobState.WAITING]
    jobs[0].release.set()
    threads[0].join(5)
    assert items[2].state is JobState.RUNNING     # entra la tercera al quedar hueco
    finish(jobs, threads)
    assert all(i.state is JobState.DONE for i in items)
    assert queue.summary().fraction == 1.0


def test_eventos_y_fallo(tmp_path: Path) -> None:
    queue, jobs, threads = make(tmp_path)
    original = DownloadQueue._pump

    item = queue.add(entry(tmp_path))
    job = jobs[0]
    queue._event(item, Title("Un título"))
    queue._event(item, Progress(0.5, "1 MB/s", 1e6, "0:10", "5 MB / 10 MB"))
    assert item.display_title == "Un título"
    assert item.batch_fraction == pytest.approx(0.5 * 0.95)
    queue._event(item, Stage("Uniendo vídeo y audio"))
    assert item.batch_fraction == pytest.approx(0.95)
    queue._event(item, Failed("La web dice que no"))
    job.ok = False
    finish(jobs, threads)
    assert item.state is JobState.FAILED
    assert item.error == "La web dice que no"
    assert queue.summary().total == 0           # lo fallido no cuenta para el lote
    assert original is DownloadQueue._pump


def test_cancelar_y_reintentar(tmp_path: Path) -> None:
    queue, jobs, threads = make(tmp_path)
    item = queue.add(entry(tmp_path))
    queue.cancel(item)
    finish(jobs, threads)
    assert item.state is JobState.CANCELLED
    assert jobs[0].cancelled
    queue.retry(item)
    assert item.state is JobState.RUNNING
    assert len(jobs) == 2
    jobs[1].events = []
    finish(jobs, threads)
    assert item.state is JobState.DONE


def test_archivo_producido(tmp_path: Path) -> None:
    queue, jobs, threads = make(tmp_path)
    item = queue.add(entry(tmp_path))
    queue._event(item, ProducedFile(tmp_path / "a.mp4"))
    finish(jobs, threads)
    assert item.files == [tmp_path / "a.mp4"]
    assert queue.clear_finished() == [item]
    assert queue.items == []


def test_la_cola_pendiente_se_guarda_y_se_borra(xdg: Path) -> None:
    queue, jobs, threads = make(xdg, limit=1, persist=True)
    queue.add(entry(xdg, "https://e.com/1"))
    queue.add(entry(xdg, "https://e.com/2"))
    assert [e.url for e in PendingQueue.load()] == ["https://e.com/1", "https://e.com/2"]
    finish(jobs, threads)
    finish(jobs, threads)
    assert PendingQueue.load() == []
    assert not PendingQueue.file().exists()


def test_al_salir_se_conserva_la_cola(xdg: Path) -> None:
    queue, jobs, threads = make(xdg, limit=1, persist=True)
    queue.add(entry(xdg, "https://e.com/1"))
    queue.stop_for_exit()
    finish(jobs, threads)
    assert [e.url for e in PendingQueue.load()] == ["https://e.com/1"]


def test_cuando_abrir_la_ventana() -> None:
    assert wants_window([])
    assert wants_window(["--gui"])
    assert wants_window(["--gui", "https://a"])
    assert wants_window(["linvideo:https://youtu.be/x"])
    assert not wants_window(["https://youtu.be/x"])
    assert not wants_window(["--help"])


def test_enlaces_linvideo() -> None:
    from linvideo.settings import link_from_argument
    assert link_from_argument("linvideo:https://youtu.be/x") == "https://youtu.be/x"
    assert link_from_argument("linvideo://https://youtu.be/x") == "https://youtu.be/x"
    assert link_from_argument("linvideo://https%3A%2F%2Fyoutu.be%2Fx") == "https://youtu.be/x"
    assert link_from_argument("https://youtu.be/x") == "https://youtu.be/x"
    assert link_from_argument("linvideo:basura") is None
