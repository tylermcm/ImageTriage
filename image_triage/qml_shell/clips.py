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
    def __init__(self, service: "ClipService", clip: str, ms: int, frame: int, fmt: str, settings: dict | None = None) -> None:
        super().__init__()
        self.service, self.clip, self.ms, self.frame, self.fmt = service, clip, ms, frame, fmt
        self.settings = settings or {}

    def run(self) -> None:
        from .. import clip_edits

        try:
            photo = save_frame(self.clip, self.ms, self.frame, self.fmt)
            if photo and self.settings:
                clip_edits.give_edit(photo, self.settings)
            self.service._saved.emit(self.clip, photo, "")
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


def _recycle(path: str) -> bool:
    """Move a file to the Recycle Bin (the Trash on a Mac or Linux); False when it could not be."""
    from PySide6.QtCore import QFile

    return bool(QFile.moveToTrash(path))


def save_trimmed(clip: str, start: float, end: float, exact: bool, progress=None, release_wait: float = 3.0) -> str:
    """Save: the clip itself becomes its part from ``start`` to ``end`` (ms). The trimmed clip is written beside it first; only when that
    is complete does the original go to the Recycle Bin (where it can be brought back) and the trimmed one take its name. Answers the
    clip's path; raises OSError when it could not be done, leaving the original where it was."""
    import time

    source = Path(clip)
    temp = source.with_name(f"{source.stem}.saving-{os.getpid()}{source.suffix}")
    cut(clip, str(temp), start, end, exact_start=exact, progress=progress)
    try:
        # the player has just let go of the clip; Windows can take a moment to close it
        deadline = time.monotonic() + release_wait
        while not _recycle(str(source)):
            if time.monotonic() >= deadline:
                raise OSError("The original could not be moved to the Recycle Bin, so the clip was left as it was. Save as copy writes "
                              "the trimmed clip beside it instead.")
            time.sleep(0.2)
        os.replace(temp, source)
    except BaseException:
        if source.exists():           # the original is still there: the half-done save goes
            try:
                temp.unlink()
            except OSError:
                pass
        raise                         # (otherwise the trimmed clip stays beside where it was, and the original is in the Recycle Bin)
    return str(source)


class _SaveTrim(QRunnable):
    def __init__(self, service: "ClipService", clip: str, start: float, end: float, exact: bool) -> None:
        super().__init__()
        self.service, self.clip, self.start, self.end, self.exact = service, clip, start, end, exact

    def run(self) -> None:
        try:
            save_trimmed(self.clip, self.start, self.end, self.exact, progress=lambda f: self.service._cut_progress.emit(f))
            self.service._saved_trim.emit(self.clip, "")
        except Exception as error:
            self.service._saved_trim.emit(self.clip, str(error) or "The trimmed clip could not be saved.")


def _same(a: str, b: str) -> bool:
    return bool(a) and bool(b) and os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


class _PrepareEdit(QRunnable):
    def __init__(self, service: "ClipService", clip: str, ms: int, scope: str) -> None:
        super().__init__()
        self.service, self.clip, self.ms, self.scope = service, clip, ms, scope

    def run(self) -> None:
        from .. import clip_edits

        try:
            path = clip_edits.prepare(self.clip, self.ms, self.scope)
            self.service._edit_ready.emit(self.clip, self.scope, path, "")
        except Exception as error:
            self.service._edit_ready.emit(self.clip, self.scope, "", str(error) or "The frame could not be opened in the editor.")


def replace_clip(clip: str, made: str, release_wait: float = 3.0) -> str:
    """Save (in place): ``made`` (the clip written with its edits, beside it) takes the clip's place; the original goes to the Recycle
    Bin. An MP4, MOV or M4V keeps its name; another kind becomes an MP4 of the same name (what was written is an MP4). Answers the
    clip's path now; raises OSError, leaving the original where it was, when it could not be done."""
    import time

    source = Path(clip)
    final = source if source.suffix.lower() in (".mp4", ".m4v", ".mov") else source.with_suffix(".mp4")
    if final != source and final.exists():
        from ..video_cut import trimmed_name

        final = trimmed_name(str(final), suffix="_edit")
    deadline = time.monotonic() + release_wait
    while not _recycle(str(source)):
        if time.monotonic() >= deadline:
            try:
                os.remove(made)
            except OSError:
                pass
            raise OSError("The original could not be moved to the Recycle Bin, so the clip was left as it was. Save as copy writes the "
                          "edited clip beside it instead.")
        time.sleep(0.2)
    os.replace(made, final)
    return str(final)


class _Replace(QRunnable):
    def __init__(self, service: "ClipService", clip: str, made: str, note: str) -> None:
        super().__init__()
        self.service, self.clip, self.made, self.note = service, clip, made, note

    def run(self) -> None:
        try:
            self.service._replace_done.emit(self.clip, replace_clip(self.clip, self.made), self.note, "")
        except Exception as error:
            self.service._replace_done.emit(self.clip, "", self.note, str(error) or "The edited clip could not be saved.")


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
    trimSaved = Signal(str)                    # the clip, now trimmed where it is (Save)
    lookChanged = Signal()
    lookMade = Signal(str, str, str)           # the clip, the new clip with its edits (Save as copy), what of the look was left out
    lookFailed = Signal(str)
    editSaved = Signal(str, str, str)          # the clip, the clip now (its name, when it had to become an MP4), the note (Save)
    editsChanged = Signal()
    editReady = Signal(str, str, str)          # the clip, the scope, the working frame to open in the editor
    editFailed = Signal(str)
    tablesChanged = Signal()                   # a look's color table or a frame's still is ready (lookTable, frameStill)
    _table_done = Signal(str, str)
    _edit_ready = Signal(str, str, str, str)
    _replace_done = Signal(str, str, str, str)
    _saved_trim = Signal(str, str)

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
        self._any_size: dict[tuple, str] = {}      # (path, ms) -> a frame made of that moment, whatever its size
        self._frame_order = 0
        self._frame_rev = 0
        self._frame_ready.connect(self._frame_arrived)
        self._cut_mode = "fast"
        self._cutting = False
        self._cut_fraction = 0.0
        self._cut_progress.connect(self._cut_moved)
        self._cut_done.connect(self._cut_finished)
        self._saved_trim.connect(self._trim_saved)
        self._replacing = ""
        self._look = None
        self._look_fraction = 0.0
        self._look_left_out: list[str] = []
        self._editor = None
        self._edits_rev = 0
        self._edit_ready.connect(self._edit_prepared)
        self._replace_done.connect(self._replaced)
        self._maker = None
        self._tables_rev = 0
        self._shown_table: dict[str, str] = {}     # clip -> the table on show (kept while the next one is made: no flicker)
        self._table_failed: set[str] = set()
        self._table_done.connect(self._table_arrived)
        self._live = QTimer(self)
        self._live.setSingleShot(True)
        self._live.setInterval(30)                 # a slider being dragged: one new table at a time
        self._live.timeout.connect(self._bump_tables)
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
        if key not in self._frame_asked:
            self._frame_asked.add(key)
            target = _frame_file(self._frames_dir, path, key[1], key[2])
            if target.is_file():
                url = self._frame_files[key] = self._any_size[key[:2]] = QUrl.fromLocalFile(str(target)).toString()
                return url
            # the newest asks first: after a resize, the frames on show now come before those the strip asked for on the way there
            self._frame_order += 1
            _frame_pool().start(_FrameGrab(self, key, target), min(self._frame_order, 2 ** 31 - 1))
        # meanwhile the same moment at another size, when it is made (a resized strip keeps its pictures)
        return self._any_size.get(key[:2], "")

    def _frame_arrived(self, key, ok: bool) -> None:
        if ok:
            url = self._frame_files[key] = QUrl.fromLocalFile(str(_frame_file(self._frames_dir, *key))).toString()
            self._any_size[key[:2]] = url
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

    # -- a clip's edits (clip_edits.py): made in the editor on one of its frames, saved into the clip (clip_look.py) -----------------
    def set_editor(self, editor) -> None:
        """The viewer's editor: a working frame's edit saved there becomes the clip's look, or that frame's edit."""
        self._editor = editor
        editor.saved.connect(self._editor_saved)
        editor.keep_elsewhere = self._keep_edit
        editor.changed.connect(self._editor_changed)

    def _editor_saved(self, path: str, _preview) -> None:
        from .. import clip_edits

        if clip_edits.edited(path):
            self._edits_rev += 1
            self.editsChanged.emit()

    def _keep_edit(self, path: str, draft: dict) -> bool:
        """Done (or leaving the frame) in the editor on a clip's working frame: the edit stays with the clip (clip_edits.keep)."""
        from .. import clip_edits

        if not clip_edits.keep(path, draft):
            return False
        self._edits_rev += 1
        self.editsChanged.emit()
        return True

    def _editor_changed(self) -> None:
        from .. import clip_edits

        path = getattr(self._editor, "_path", "")
        if path and clip_edits.scope_of(path) == "clip":
            self._live.start()                     # the look being edited: the video shows it as it changes

    # -- the look on the video as it plays (clip_lut.py), and frames edited on their own when paused on them ------------------------
    tablesRevision = Property(int, lambda self: self._tables_rev, notify=tablesChanged)

    def _bump_tables(self) -> None:
        self._tables_rev += 1
        self.tablesChanged.emit()

    def _look_now(self, clip: str) -> dict:
        """The clip's look: as it is being edited, while the editor has its frame open; else as kept."""
        from .. import clip_edits

        editor = self._editor
        path = getattr(editor, "_path", "") if editor is not None else ""
        if path and getattr(editor, "_loaded", False) and clip_edits.scope_of(path) == "clip" and _same(clip_edits.clip_of(path), clip):
            return dict(getattr(editor, "_draft", {}) or {})
        return clip_edits.look(clip)

    def _made(self, key: str, target: Path, kind: str, settings: dict, frame: str = "") -> str:
        """The file for ``key`` when it is made; else it is asked for (``tablesChanged`` when it is in) and "" for now."""
        if target.is_file():
            return QUrl.fromLocalFile(str(target)).toString()
        if key in self._table_failed:
            return ""
        from . import raw_preview

        worker = raw_preview.executable()
        if not worker:
            return ""
        if self._maker is None:
            from .. import clip_lut

            self._maker = clip_lut.Maker(worker, str(self._tables_dir()), self._table_done.emit)
        self._maker.want(key, str(target), kind, settings, frame)
        return ""

    def _tables_dir(self) -> Path:
        from .. import clip_edits

        folder = clip_edits.edits_root() / "tables"
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def _worker_stamp(self) -> str:
        from . import raw_preview

        worker = raw_preview.executable() or ""
        try:
            return f"{worker}|{os.stat(worker).st_mtime_ns}"
        except OSError:
            return worker

    @Slot(str, result=str)
    def lookTable(self, clip: str) -> str:
        """The clip's look as a color table for the stage (a PNG's URL), or "" for none; while a new one is made, the one before."""
        import json
        from .. import clip_edits, clip_lut

        if not clip:
            return ""
        kept = clip_lut.table_settings(clip_edits.changes(self._look_now(clip)))
        if not kept:
            self._shown_table.pop(clip, None)
            return ""
        key = hashlib.sha1(json.dumps([kept, clip_lut.N, self._worker_stamp()], sort_keys=True).encode()).hexdigest()[:20]
        url = self._made(key, self._tables_dir() / f"table-{key}.png", "table", kept)
        if url:
            self._shown_table[clip] = url
            return url
        return self._shown_table.get(clip, "")

    @Slot(str, float, float, result=str)
    def frameStill(self, clip: str, position: float, frame_ms: float) -> str:
        """A frame edited on its own, developed, when ``position`` is on it: shown over the paused video ("" for none)."""
        import json
        from .. import clip_edits

        if not clip:
            return ""
        for ms, settings in clip_edits.frame_edits(clip).items():
            settings = clip_edits.frame_settings(settings)      # what Save takes into the clip on that frame
            if ms - 1 <= position < ms - 1 + max(1.0, frame_ms):
                frame = clip_edits.workspace(clip) / f"frame-{ms}.tif"
                try:
                    stat = frame.stat()
                except OSError:
                    return ""
                key = hashlib.sha1(json.dumps([settings, str(frame), stat.st_mtime_ns, self._worker_stamp()],
                                              sort_keys=True).encode()).hexdigest()[:20]
                return self._made(key, self._tables_dir() / f"still-{key}.png", "still", settings, str(frame))
        return ""

    def _table_arrived(self, key: str, error: str) -> None:
        if error:
            self._table_failed.add(key)
            import logging

            logging.getLogger(__name__).warning("A clip's edit could not be shown on its video: %s", error)
        self._bump_tables()

    def _sync_open_look(self, clip: str) -> None:
        """The look being edited right now (not saved yet) is the look a frame starts from, and the look shown on another frame."""
        from .. import clip_edits

        editor = self._editor
        path = getattr(editor, "_path", "") if editor is not None else ""
        if path and clip_edits.scope_of(path) == "clip" and _same(clip_edits.clip_of(path), clip):
            clip_edits.set_look(clip, dict(getattr(editor, "_draft", {}) or {}))

    editsRevision = Property(int, lambda self: self._edits_rev, notify=editsChanged)

    @Slot(str, result=str)
    def editClipOf(self, path: str) -> str:
        """The clip a file open in the editor belongs to ("" for any photo)."""
        from .. import clip_edits

        return clip_edits.clip_of(path)

    @Slot(str, str, result=bool)
    def isEditOf(self, path: str, clip: str) -> bool:
        """Whether ``path`` (the file open in the editor) is a working frame of ``clip``."""
        from .. import clip_edits

        return _same(clip_edits.clip_of(path), clip)

    @Slot(str, result=str)
    def editScopeOf(self, path: str) -> str:
        """"clip" (the clip's look), "frame" (one frame) or ""."""
        from .. import clip_edits

        return clip_edits.scope_of(path)

    @Slot(str, result=int)
    def editFrameMs(self, path: str) -> int:
        from .. import clip_edits

        return clip_edits.ms_of(path)

    @Slot(str, result="QVariantMap")
    def edits(self, clip: str) -> dict:
        """What the clip has to save: {"look": bool, "frames": [ms, ...], "any": bool}."""
        from .. import clip_edits

        return clip_edits.summary(clip) if clip else {"look": False, "frames": [], "any": False}

    @Slot(str, int, str)
    def prepareEdit(self, clip: str, ms: int, scope: str) -> None:
        """Make the working frame at ``ms`` for the editor (on a worker): ``editReady(clip, scope, path)`` or ``editFailed``."""
        if not clip or scope not in ("clip", "frame"):
            return
        self._sync_open_look(clip)
        self._pool.start(_PrepareEdit(self, clip, int(ms), scope))

    def _edit_prepared(self, clip: str, scope: str, path: str, error: str) -> None:
        if error:
            self.editFailed.emit(error)
        else:
            self._edits_rev += 1
            self.editsChanged.emit()
            self.editReady.emit(clip, scope, path)

    @Slot(str)
    def clearEdits(self, clip: str) -> None:
        from .. import clip_edits

        if self._editor is not None and _same(clip_edits.clip_of(getattr(self._editor, "_path", "")), clip):
            self._editor.cancel()
        clip_edits.clear(clip)
        self._edits_rev += 1
        self.editsChanged.emit()

    @Slot(str, int)
    def clearFrameEdit(self, clip: str, ms: int) -> None:
        from .. import clip_edits

        clip_edits.clear_frame(clip, ms)
        self._edits_rev += 1
        self.editsChanged.emit()

    # -- saving the edits into the clip ---------------------------------------------------------------------------------------------
    looking = Property(bool, lambda self: self._look is not None, notify=lookChanged)
    lookProgress = Property(float, lambda self: self._look_fraction, notify=lookChanged)
    lookClip = Property(str, lambda self: self._look.clip if self._look is not None else "", notify=lookChanged)

    def _frames_between(self, clip: str, start: float, end: float) -> int:
        info = info_cache().get(clip)
        index = self._index(clip)
        if index is not None and getattr(index, "frame_times_ms", None):
            return sum(1 for t in index.frame_times_ms if t >= start - 0.5 and (end <= 0 or t < end))
        length = (end if end > 0 else (info.duration_ms if info else 0)) - start
        return round(max(0, length) / 1000 * (info.fps if info and info.fps else 30))

    @Slot(str, float, float, bool)
    def saveEdited(self, clip: str, start: float, end: float, in_place: bool) -> None:
        """Write the clip with its edits (the look on every frame, each frame edit on its frame), from ``start`` to ``end`` ms (end 0:
        to the clip's end): beside it as a new clip ("_edit"), or, ``in_place``, as the clip itself (the original to the Recycle Bin).
        ``lookMade`` / ``editSaved`` or ``lookFailed``."""
        from . import raw_preview
        from .. import clip_edits
        from .clip_look import ClipLookJob, clip_settings, edited_name

        if self._look is not None or self._cutting or not clip:
            return
        worker = raw_preview.executable()
        if not worker:
            self.lookFailed.emit("Saving an edited clip needs the editor's worker, which comes with the installed app.")
            return
        self._sync_open_look(clip)
        settings, dropped = clip_settings(clip_edits.look(clip))
        frames = {ms: clip_edits.frame_settings(s) for ms, s in clip_edits.frame_edits(clip).items()
                  if ms >= start - 0.5 and (end <= 0 or ms < end)}
        if not settings and not frames:
            self.lookFailed.emit("This clip has no edits to save.")
            return
        info = info_cache().get(clip)
        source = Path(clip)
        if in_place:
            target = source.with_name(f"{source.stem}.saving-{os.getpid()}.mp4")
        else:
            target = edited_name(clip)
            if target.suffix.lower() not in (".mp4", ".m4v", ".mov"):
                target = edited_name(str(source.with_suffix(".mp4")))      # what is written is an MP4
        job = ClipLookJob(clip, settings, start, end, info.has_audio if info else True, self._frames_between(clip, start, end), worker,
                          str(target), self, frame_edits=frames)
        job.progress.connect(self._look_moved)
        job.finished.connect(lambda made: self._look_over(clip, made, "", in_place))
        job.failed.connect(lambda why: self._look_over(clip, "", why, in_place))
        self._look, self._look_fraction = job, 0.0
        self._look_left_out = dropped
        self.lookChanged.emit()
        job.start()

    @Slot()
    def cancelLook(self) -> None:
        if self._look is not None:
            job, self._look = self._look, None
            job.cancel()
            job.deleteLater()
            self.lookChanged.emit()

    def _look_moved(self, fraction: float) -> None:
        if fraction - self._look_fraction >= 0.01 or fraction >= 1:
            self._look_fraction = fraction
            self.lookChanged.emit()

    def _look_over(self, clip: str, made: str, why: str, in_place: bool = False) -> None:
        if self._look is None:
            return
        job, self._look = self._look, None
        job.deleteLater()
        left = self._look_left_out
        note = (" Left out of the look, as they belong to one frame: " + ", ".join(left) + ".") if left else ""
        if made and in_place:
            # the edited clip takes the clip's place: the viewer lets go of the clip first, then the original goes to the Recycle Bin
            self._replacing = clip
            self.lookChanged.emit()
            self.cuttingChanged.emit()
            self._pool.start(_Replace(self, clip, made, note))
            return
        self.lookChanged.emit()
        if made:
            self.lookMade.emit(clip, made, note)
        else:
            self.lookFailed.emit(why)

    def _replaced(self, clip: str, final: str, note: str, error: str) -> None:
        from .. import clip_edits

        self._replacing = ""
        if not error:
            clip_edits.clear(clip)                       # they are in the clip now
            self._indexes.pop(clip, None)
            self._trims.pop(clip, None)
            self._frame_files = {k: u for k, u in self._frame_files.items() if k[0] != clip}
            self._any_size = {k: u for k, u in self._any_size.items() if k[0] != clip}
            self._frame_asked = {k for k in self._frame_asked if k[0] != clip}
            with self._lock:
                self._asked.discard(clip)
            self._revision += 1
            self._edits_rev += 1
            self.revisionChanged.emit()
            self.editsChanged.emit()
            self.trimChanged.emit()
        self.cuttingChanged.emit()
        self.lookChanged.emit()
        if error:
            self.lookFailed.emit(error)
        else:
            self.editSaved.emit(clip, final, note)

    # The clip Save is rewriting: the viewer lets go of it meanwhile (a file being played cannot be moved to the Recycle Bin)
    replacing = Property(str, lambda self: self._replacing, notify=cuttingChanged)

    @Slot(str, float, float)
    def saveTrim(self, path: str, start: float, end: float) -> None:
        """Save (not Save as copy): the clip itself becomes the part from ``start`` to ``end`` (ms), on a worker; the original goes to
        the Recycle Bin. ``trimSaved`` or ``trimFailed``."""
        if not path or self._cutting:
            return
        self._cutting, self._cut_fraction, self._replacing = True, 0.0, path
        self.cuttingChanged.emit()
        self._pool.start(_SaveTrim(self, path, start, end, self._cut_mode == "exact"))

    def _trim_saved(self, clip: str, error: str) -> None:
        self._cutting, self._cut_fraction, self._replacing = False, 0.0, ""
        if not error:
            # what was known of the clip was of the old file: its index, its trim, its length
            self._indexes.pop(clip, None)
            self._trims.pop(clip, None)
            self._frame_files = {k: u for k, u in self._frame_files.items() if k[0] != clip}      # its frames: of the old file
            self._any_size = {k: u for k, u in self._any_size.items() if k[0] != clip}
            self._frame_asked = {k for k in self._frame_asked if k[0] != clip}
            with self._lock:
                self._asked.discard(clip)
            self._revision += 1
            self.revisionChanged.emit()
            self.trimChanged.emit()
        self.cuttingChanged.emit()
        if error:
            self.trimFailed.emit(error)
        else:
            self.trimSaved.emit(clip)

    @Slot(str, int, int, str)
    def saveFrame(self, path: str, ms: int, frame: int, fmt: str) -> None:
        """Save the frame at ``ms`` (frame number ``frame``, for its name) as a photo beside the clip, on a worker; ``frameSaved`` or
        ``frameFailed`` says how it went."""
        from .. import clip_edits

        if not path:
            return
        info = info_cache().get(path)
        frame_ms = 1000 / info.fps if info and info.fps else 1000 / 30
        settings = clip_edits.settings_at(path, ms, frame_ms)          # the photo takes the frame's edit with it (still editable)
        self._saving += 1
        self.savingChanged.emit()
        self._pool.start(_SaveFrame(self, path, ms, frame, fmt, settings))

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
        self.cancelLook()                       # a clip half written is not left behind
        if self._maker is not None:
            self._maker.close()
        info_cache().save()
        _drain_frames()
