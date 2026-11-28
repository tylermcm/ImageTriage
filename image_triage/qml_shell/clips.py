"""What the grid and the viewer show about a video clip: its length ("0:34" on its card), size and frame rate; and, for the viewer's
Frames mode, its frames one at a time (``frameUrl``), where its keyframes are, the trim each clip has, and Save frame.

Known clips answer at once (``video.info_cache``, filled by the thumbnail grab and kept between runs). An unknown one is probed on a
worker, two at a time, and ``revision`` goes up when its answer is in, so the cards showing it look again.
"""
from __future__ import annotations

import os
import threading
import atexit
import hashlib
import tempfile
from pathlib import Path

from PySide6.QtCore import Property, QObject, QRunnable, QThreadPool, QTimer, QUrl, Signal, Slot

from ..video import format_duration, grab_frame, info_cache, probe
from ..video_cut import CUT_SUFFIXES, cut, trimmed_name
from ..video_index import read_index

# ---- single frames for the Frames strip -----------------------------------------------------------------------------------------------
# Each frame the strip shows is grabbed on a worker (three at a time) into a small JPEG under the app's data folder and shown from there
# as a plain file. Not an image provider: QML asks a Python provider for asynchronous images from its loader thread, and that thread
# then waits on the interpreter the main thread holds (a deadlock as soon as a Python call makes such an image).
_FRAME_POOL: QThreadPool | None = None


def _frame_pool() -> QThreadPool:
    global _FRAME_POOL
    if _FRAME_POOL is None:
        _FRAME_POOL = QThreadPool()
        _FRAME_POOL.setMaxThreadCount(3)
        atexit.register(_drain_frames)          # a grab still running while Python shuts down crashes it
    return _FRAME_POOL


def _drain_frames() -> None:
    if _FRAME_POOL is not None:
        _FRAME_POOL.clear()
        _FRAME_POOL.waitForDone(5000)


def frames_dir() -> Path:
    from ..scan_cache import app_data_root

    return app_data_root() / "clip_frames"


def _frame_file(folder: Path, path: str, ms: int, longest: int) -> Path:
    try:
        stat = os.stat(path)
        stamp = f"{stat.st_size}|{stat.st_mtime_ns}"
    except OSError:
        stamp = ""
    digest = hashlib.sha1(f"{os.path.normcase(path)}|{stamp}|{ms}|{longest}".encode("utf-8", "surrogatepass")).hexdigest()
    return folder / digest[:2] / f"{digest}.jpg"


class _FrameGrab(QRunnable):
    def __init__(self, service: "ClipService", key: tuple, target: Path) -> None:
        super().__init__()
        self.service, self.key, self.target = service, key, target

    def run(self) -> None:
        path, ms, longest = self.key
        ok = False
        try:
            image = grab_frame(path, ms, longest=longest).image
            if not image.isNull():
                self.target.parent.mkdir(parents=True, exist_ok=True)
                part = self.target.with_suffix(".part")
                ok = image.save(str(part), "JPEG", 86)
                if ok:
                    os.replace(part, self.target)
        except Exception:
            ok = False
        self.service._frame_ready.emit(self.key, ok)


def frame_photo_path(clip: str, frame: int, fmt: str) -> Path:
    """Where Save frame puts frame ``frame`` of ``clip``: beside it, named after it ("C0042_frame0298.jpg"), so it sorts right after the
    clip in the grid; "-2", "-3" … when that name is taken."""
    clip_path = Path(clip)
    suffix = ".tif" if fmt.lower() in ("tif", "tiff") else ".jpg"
    base = f"{clip_path.stem}_frame{frame:04d}"
    target = clip_path.with_name(base + suffix)
    n = 2
    while target.exists():
        target = clip_path.with_name(f"{base}-{n}{suffix}")
        n += 1
    return target


def save_frame(clip: str, ms: int, frame: int, fmt: str) -> str:
    """Grab the frame at ``ms`` at full size and write it beside the clip; its file times are the clip's, so it stays with it when the
    grid is sorted by date. Answers the new file's path; raises OSError when the frame cannot be read or written."""
    grabbed = grab_frame(clip, ms, longest=0)
    if grabbed.image.isNull():
        raise OSError(grabbed.info.error or "The frame could not be read from the clip.")
    target = frame_photo_path(clip, frame, fmt)
    tiff = target.suffix == ".tif"
    if not grabbed.image.save(str(target), "TIFF" if tiff else "JPEG", -1 if tiff else 95):
        raise OSError(f"{target.name} could not be written.")
    try:
        stat = os.stat(clip)
        os.utime(target, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    except OSError:
        pass
    return str(target)


class _SaveFrame(QRunnable):
    def __init__(self, service: "ClipService", clip: str, ms: int, frame: int, fmt: str) -> None:
        super().__init__()
        self.service, self.clip, self.ms, self.frame, self.fmt = service, clip, ms, frame, fmt

    def run(self) -> None:
        try:
            self.service._saved.emit(self.clip, save_frame(self.clip, self.ms, self.frame, self.fmt), "")
        except Exception as error:
            self.service._saved.emit(self.clip, "", str(error) or "The frame could not be saved.")


class _Probe(QRunnable):
    def __init__(self, service: "ClipService", path: str) -> None:
        super().__init__()
        self.service, self.path = service, path

    def run(self) -> None:
        try:
            info = probe(self.path)
        except Exception:
            info = None
        self.service._probed.emit(self.path, info)


class _Cut(QRunnable):
    def __init__(self, service: "ClipService", clip: str, start: float, end: float, exact: bool) -> None:
        super().__init__()
        self.service, self.clip, self.start, self.end, self.exact = service, clip, start, end, exact

    def run(self) -> None:
        try:
            target = trimmed_name(self.clip)
            cut(self.clip, str(target), self.start, self.end, exact_start=self.exact, progress=lambda f: self.service._cut_progress.emit(f))
            self.service._cut_done.emit(self.clip, str(target), "")
        except Exception as error:
            self.service._cut_done.emit(self.clip, "", str(error) or "The trimmed copy could not be made.")


class ClipService(QObject):
    revisionChanged = Signal()
    trimChanged = Signal()
    savingChanged = Signal()
    frameSaved = Signal(str, str)              # the clip, the photo saved from it
    frameFailed = Signal(str)                  # why it could not be saved
    framesChanged = Signal()
    _probed = Signal(str, object)
    _saved = Signal(str, str, str)
    _frame_ready = Signal(object, bool)
    trimExported = Signal(str, str)            # the clip, its trimmed copy
    trimFailed = Signal(str)
    cuttingChanged = Signal()
    _cut_progress = Signal(float)
    _cut_done = Signal(str, str, str)

    def __init__(self, parent: QObject | None = None, memory: bool = False) -> None:
        super().__init__(parent)
        self._memory = memory
        self._revision = 0
        self._asked: set[str] = set()
        self._lock = threading.Lock()
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(2)
        self._probed.connect(self._arrived)
        self._saved.connect(self._frame_done)
        self._indexes: dict[str, object] = {}
        self._trims: dict[str, tuple[int, int]] = {}
        self._saving = 0
        self._frames_dir = Path(tempfile.mkdtemp(prefix="clip-frames-")) if memory else frames_dir()
        self._frame_files: dict[tuple, str] = {}
        self._frame_asked: set[tuple] = set()
        self._frame_rev = 0
        self._frame_ready.connect(self._frame_arrived)
        self._cut_mode = "fast"
        self._cutting = False
        self._cut_fraction = 0.0
        self._cut_progress.connect(self._cut_moved)
        self._cut_done.connect(self._cut_finished)
        self._frame_bump = QTimer(self)
        self._frame_bump.setSingleShot(True)
        self._frame_bump.setInterval(60)         # a burst of frames arriving is one look again, not one per frame
        self._frame_bump.timeout.connect(self._bump_frames)
        self._save = QTimer(self)
        self._save.setSingleShot(True)
        self._save.setInterval(2000)
        self._save.timeout.connect(lambda: info_cache().save())

    revision = Property(int, lambda self: self._revision, notify=revisionChanged)

    def _known(self, path: str):
        if not path:
            return None
        info = info_cache().get(path)
        if info is None and not self._memory:
            with self._lock:
                fresh = path not in self._asked
                self._asked.add(path)
            if fresh and os.path.isfile(path):
                self._pool.start(_Probe(self, path))
        return info

    @Slot(str, result=str)
    def duration(self, path: str) -> str:
        """"0:34", or "" until it is known (a probe has then been asked for)."""
        if self._memory:
            return "0:34"
        info = self._known(path)
        return format_duration(info.duration_ms) if info is not None else ""

    @Slot(str, result="QVariantMap")
    def info(self, path: str) -> dict:
        info = self._known(path)
        if info is None:
            return {}
        return {"durationMs": info.duration_ms, "width": info.width, "height": info.height, "fps": info.fps, "audio": info.has_audio,
                "frames": info.frame_count}

    def _arrived(self, path: str, info) -> None:
        if info is not None and not info.error:
            info_cache().put(path, info)
            self._save.start()
        self._revision += 1
        self.revisionChanged.emit()

    @Slot(str, result=str)
    def url(self, path: str) -> str:
        """The clip as a file URL for the player (a Windows path, with its drive letter and backslashes, is no URL as it is)."""
        from PySide6.QtCore import QUrl

        return QUrl.fromLocalFile(path).toString() if path else ""

    # -- Frames mode ----------------------------------------------------------------------------------------------------------------------
    frameRevision = Property(int, lambda self: self._frame_rev, notify=framesChanged)

    @Slot(str, int, int, result=str)
    def frameUrl(self, path: str, ms: int, longest: int) -> str:
        """The frame on show at ``ms``, at most ``longest`` pixels on its long side, as a file URL; "" until it has been grabbed (it is
        then asked for, and ``frameRevision`` goes up when it is in)."""
        if not path:
            return ""
        key = (path, int(ms), int(longest))
        known = self._frame_files.get(key)
        if known is not None:
            return known
        if key in self._frame_asked:
            return ""
        self._frame_asked.add(key)
        target = _frame_file(self._frames_dir, path, key[1], key[2])
        if target.is_file():
            url = self._frame_files[key] = QUrl.fromLocalFile(str(target)).toString()
            return url
        _frame_pool().start(_FrameGrab(self, key, target))
        return ""

    def _frame_arrived(self, key, ok: bool) -> None:
        if ok:
            self._frame_files[key] = QUrl.fromLocalFile(str(_frame_file(self._frames_dir, *key))).toString()
            self._frame_bump.start()

    def _bump_frames(self) -> None:
        self._frame_rev += 1
        self.framesChanged.emit()

    def _index(self, path: str):
        if path not in self._indexes:
            self._indexes[path] = read_index(path) if path else None
        return self._indexes[path]

    @Slot(str, result="QVariantList")
    def keyframes(self, path: str) -> list:
        """The keyframes' times in ms; empty when every frame is one (nothing to mark) or the container has no index we read."""
        index = self._index(path)
        if index is None or index.all_key:
            return []
        return [round(t, 1) for t in index.keyframes_ms]

    @Slot(str, float, result=float)
    def keyframeBefore(self, path: str, ms: float) -> float:
        """Where a lossless cut that starts at ``ms`` starts: the keyframe at or before it (``ms`` itself when that is unknown)."""
        index = self._index(path)
        return float(index.keyframe_before(ms)) if index is not None else float(ms)

    @Slot(str, result="QVariantMap")
    def trim(self, path: str) -> dict:
        """The clip's In and Out in ms (Out -1: the end), as Frames mode last left them this session."""
        start, end = self._trims.get(path, (0, -1))
        return {"in": start, "out": end}

    @Slot(str, int, int)
    def setTrim(self, path: str, start: int, end: int) -> None:
        if not path:
            return
        if start <= 0 and end < 0:
            self._trims.pop(path, None)
        else:
            self._trims[path] = (max(0, start), end)
        self.trimChanged.emit()

    saving = Property(bool, lambda self: self._saving > 0, notify=savingChanged)

    # -- a trimmed copy -----------------------------------------------------------------------------------------------------------------
    def trim_of(self, path: str) -> tuple[float, float] | None:
        """(In, Out) in ms when the clip has been trimmed this session, else None (Out is the clip's end when it was not moved)."""
        if path not in self._trims:
            return None
        start, end = self._trims[path]
        if end < 0:
            info = info_cache().get(path)
            end = info.duration_ms if info is not None and info.duration_ms > 0 else 10 ** 9
        return float(start), float(end)

    @property
    def exact_cut(self) -> bool:
        return self._cut_mode == "exact"

    cutMode = Property(str, lambda self: self._cut_mode, notify=cuttingChanged)
    cutting = Property(bool, lambda self: self._cutting, notify=cuttingChanged)
    cutProgress = Property(float, lambda self: self._cut_fraction, notify=cuttingChanged)

    @Slot(str)
    def setCutMode(self, mode: str) -> None:
        if mode in ("fast", "exact") and mode != self._cut_mode:
            self._cut_mode = mode
            self.cuttingChanged.emit()

    @Slot(str, result=bool)
    def canCut(self, path: str) -> bool:
        """Whether a trimmed copy can be made of the clip without re-encoding it (MP4 and MOV can; AVCHD's MTS, MKV and AVI cannot)."""
        return bool(path) and Path(path).suffix.lower() in CUT_SUFFIXES and self._index(path) is not None

    @Slot(str, float, float)
    def exportTrim(self, path: str, start: float, end: float) -> None:
        """Write the part from ``start`` to ``end`` (ms) beside the clip as a new file, on a worker; ``trimExported`` or ``trimFailed``."""
        if not path or self._cutting:
            return
        self._cutting, self._cut_fraction = True, 0.0
        self.cuttingChanged.emit()
        self._pool.start(_Cut(self, path, start, end, self._cut_mode == "exact"))

    def _cut_moved(self, fraction: float) -> None:
        if fraction - self._cut_fraction >= 0.02 or fraction >= 1:
            self._cut_fraction = fraction
            self.cuttingChanged.emit()

    def _cut_finished(self, clip: str, made: str, error: str) -> None:
        self._cutting, self._cut_fraction = False, 0.0
        self.cuttingChanged.emit()
        if made:
            self.trimExported.emit(clip, made)
        else:
            self.trimFailed.emit(error)

    @Slot(str, int, int, str)
    def saveFrame(self, path: str, ms: int, frame: int, fmt: str) -> None:
        """Save the frame at ``ms`` (frame number ``frame``, for its name) as a photo beside the clip, on a worker; ``frameSaved`` or
        ``frameFailed`` says how it went."""
        if not path:
            return
        self._saving += 1
        self.savingChanged.emit()
        self._pool.start(_SaveFrame(self, path, ms, frame, fmt))

    def _frame_done(self, clip: str, photo: str, error: str) -> None:
        self._saving = max(0, self._saving - 1)
        self.savingChanged.emit()
        if photo:
            self.frameSaved.emit(clip, photo)
        else:
            self.frameFailed.emit(error)

    @Slot()
    def flush(self) -> None:
        """At quit: keep what is known of the clips, and let the frame grabs still running finish (none may outlive the app)."""
        info_cache().save()
        _drain_frames()
