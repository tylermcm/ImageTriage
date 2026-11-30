"""The photo list the QML grid shows: real files from the existing scanner, with decision, rating and sort/filter state.

A real folder's decisions and ratings come from the Widgets decision store through `set_annotation_loader` (decision_bridge.py), and every change is
announced on `annotationChanged` so the bridge can save it; `undo` steps back through the changes made in this folder. A photo's AI score is -1 until
the folder's saved AI report has been read (`ai_scores.py` calls `rescore`).
"""
from __future__ import annotations

import os
import threading
import zlib
from pathlib import Path

from PySide6.QtCore import Property, QAbstractListModel, QObject, QByteArray, QModelIndex, Qt, QTimer, Signal, Slot

from ..capture_times import natural_key
from ..formats import RAW_SUFFIXES, VIDEO_SUFFIXES
from ..grid_sections import FILLER, layout, sections_for
from ..formats import is_image_file_candidate, is_video_file_candidate
from ..path_keys import name_key, path_key
from ..scanner import format_scan_error, normalized_path_key, scan_child_folders, scan_folder
from .inspector_sample import sample_ai, sample_measured

PathRole, NameRole, ExtRole, RawRole, DecisionRole, RatingRole, AiRole, TitleRole, SelectedRole, FolderRole = (Qt.ItemDataRole.UserRole + n for n in range(1, 11))
# What the grid adds to a cell: what kind it is, the photo row it shows, and a section header's words.
KindRole, PhotoRowRole, SectionDetailRole, SectionCountRole, SectionStartRole = (Qt.ItemDataRole.UserRole + n for n in range(11, 16))
FolderNameRole = Qt.ItemDataRole.UserRole + 16      # the name of the folder a photo is in (shown on its card when photos of several folders are together)
VideoRole = Qt.ItemDataRole.UserRole + 17           # a video clip, not a photo (video.py): its card shows a play badge and the clip's length
CELL_PHOTO, CELL_FOLDER, CELL_HEADER, CELL_FILLER = range(4)

_DECISIONS = ("", "keep", "win", "rej", "rev", "", "keep", "")  # weights by position


def _slim_edits(folder: str) -> None:
    try:
        from ..ai_denoise import migrate_folder
        from ..photocraft_bridge import slim_folder_edits

        slim_folder_edits(folder)
        from ..ai_denoise import FOLDER, companions_readable
        from ..edit_storage import edit_root_for

        denoised = edit_root_for(folder) / FOLDER
        if denoised.is_dir() and any(".denoised." in name and not name.endswith(".json") for name in os.listdir(denoised))                 and companions_readable():
            migrate_folder(folder)                     # denoised raw copies become companions (once the worker reads them)
    except Exception:                                  # space is only reclaimed: a share that went away changes nothing
        pass


def _format_ok(row: dict, fmt: str) -> bool:
    """The grid's file filter: "all", "raw" (RAW photos), "jpg" (the other photos) or "video" (video clips)."""
    video = bool(row.get("video"))
    if fmt == "video":
        return video
    if fmt == "raw":
        return bool(row["raw"]) and not video
    if fmt == "jpg":
        return not row["raw"] and not video
    return True


def _title(row: dict) -> str:
    """The file name without its extension: the grid shows the format as a tag, so the name does not repeat it (R.bmp -> R)."""
    name, ext = row["name"], "." + str(row.get("ext", "")).lower()
    stem = name[: -len(ext)] if len(ext) > 1 and name.lower().endswith(ext) else name
    return stem or name                  # a file that is nothing but its extension keeps its name


def _path_key(path: str) -> str:
    return path_key(path)


# The orders the grid can be put in: (key, what the Sort menus call it).
SORTS = (("name", "Name"), ("captured", "Capture time"), ("modified", "Date modified"), ("size", "File size"),
         ("ai", "AI score"), ("rating", "Rating"), ("decision", "Decision"))
SORT_KEYS = tuple(key for key, _label in SORTS)


def _modified(row: dict) -> int:
    record = row.get("record")
    return int(record.identity_modified_ns) if record is not None else 0


def _size(row: dict) -> int:
    record = row.get("record")
    return int(record.identity_size) if record is not None else 0


_FOLDER_KEYS: dict[str, str] = {}


def member_key(path: str) -> str:
    """What a photo is called when it is looked up in a set of saved paths (a collection's members): its folder as the filesystem
    resolves it, and its name without regard to case.

    Only the folder is resolved, once per folder: resolving every photo costs a filesystem call each (a network round trip on a share),
    and a folder's photos all share the folder. Both sides of a comparison must be made here."""
    head, tail = os.path.split(path)
    folder = _FOLDER_KEYS.get(head)
    if folder is None:
        if len(_FOLDER_KEYS) > 4096:
            _FOLDER_KEYS.clear()
        folder = _FOLDER_KEYS[head] = normalized_path_key(head) if head else ""
    return os.path.join(folder, name_key(tail))


def _readable(folder: str) -> bool:
    """Can the folder be listed right now? Asked on a worker only: a share that is asleep holds the answer for many seconds."""
    try:
        with os.scandir(folder) as entries:
            next(entries, None)
    except OSError:
        return False
    return True


def _sample(name: str) -> tuple[str, int, int]:
    h = zlib.crc32(name.encode("utf-8", "replace"))
    return _DECISIONS[h % len(_DECISIONS)], (h >> 3) % 6, 40 + (h >> 7) % 60


# The 12 photos of the HTML mockup, used by --mock so the QML shell can be compared with it pixel for pixel.
_MOCK = (
    ("DSC_4201", "NEF", 74, 71, "Balanced", "Low", "1/500 \u00b7 f/8 \u00b7 ISO 100", "35 mm", "07:42", "keep", 3),
    ("DSC_4203", "NEF", 91, 88, "Balanced", "Low", "1/800 \u00b7 f/8 \u00b7 ISO 100", "50 mm", "08:05", "win", 5),
    ("DSC_4207", "NEF", 93, 90, "Balanced", "Low", "1/640 \u00b7 f/9 \u00b7 ISO 100", "24 mm", "08:31", "", 0),
    ("DSC_4210", "JPG", 58, 52, "Dark", "Medium", "1/125 \u00b7 f/4 \u00b7 ISO 400", "70 mm", "09:02", "rej", 1),
    ("DSC_4214", "NEF", 80, 83, "Balanced", "Low", "1/400 \u00b7 f/8 \u00b7 ISO 100", "28 mm", "09:20", "keep", 4),
    ("DSC_4219", "JPG", 41, 38, "Bright", "Low", "1/1000 \u00b7 f/5.6 \u00b7 ISO 100", "35 mm", "09:48", "rej", 2),
    ("DSC_4222", "NEF", 88, 86, "Balanced", "Low", "1/320 \u00b7 f/8 \u00b7 ISO 100", "24 mm", "10:12", "win", 5),
    ("DSC_4226", "NEF", 84, 79, "Balanced", "Low", "1/200 \u00b7 f/6.3 \u00b7 ISO 200", "40 mm", "10:40", "keep", 4),
    ("DSC_4231", "NEF", 69, 64, "Bright", "Medium", "1/160 \u00b7 f/5.6 \u00b7 ISO 800", "70 mm", "11:03", "rev", 3),
    ("DSC_4236", "JPG", 63, 60, "Balanced", "Low", "1/1250 \u00b7 f/8 \u00b7 ISO 100", "24 mm", "11:30", "", 0),
    ("DSC_4240", "NEF", 95, 92, "Balanced", "Low", "1/500 \u00b7 f/8 \u00b7 ISO 100", "35 mm", "12:08", "win", 5),
    ("DSC_4244", "NEF", 86, 82, "Balanced", "Low", "1/400 \u00b7 f/9 \u00b7 ISO 100", "24 mm", "12:36", "keep", 4),
)


class PhotoModel(QAbstractListModel):
    countsChanged = Signal()
    revisionChanged = Signal()
    folderChanged = Signal()
    subfoldersChanged = Signal()
    folderSummaryReady = Signal(str)
    scopeChanged = Signal()
    scopeAboutToChange = Signal(str, str)
    loadingChanged = Signal()
    annotationChanged = Signal(object)      # a row's decision or rating changed (the row dict, with its scanner record): save it
    undoChanged = Signal()
    loadErrorChanged = Signal()
    undoFailed = Signal(str)                         # a step could not be taken back; it stays on the history
    selectionChanged = Signal()             # the set of photos picked with Ctrl, Shift or Ctrl+A changed
    searchChanged = Signal()
    searchRequested = Signal(str)
    renameFinished = Signal(str, str, str)  # one photo was renamed from the grid (rename_one.py): old path, new path ("" when it failed), why it failed
    _loaded = Signal(object, str, int)      # `object`, not `list`: a list is copied row by row on its way through the signal
    _captureTimesRead = Signal(int, object)
    captureTimesChanged = Signal()          # the open folder's capture times were read (capture_times())
    _folderProbed = Signal(str, bool)
    virtualChanged = Signal()               # photos of several folders are shown together (`loadPaths`), or no longer

    # How often a folder that could not be read is asked whether it is back (on a worker, one question at a time).
    RECHECK_MS = 5000

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._all: list[dict] = []
        self._subfolders: list[dict] = []   # the open folder's child folders, shown as cards above its photos
        self._found_folders: dict[int, list[dict]] = {}
        self._follow_photo = False
        self._scan_errors: dict[int, str] = {}        # why a folder could not be read, by load token
        self._load_error = ""
        self._summaries: dict[str, str] = {}
        self._after_scan = None             # fn(folder), run on the scan thread beside the scan (the thumbnail service reads its file stats)
        self._annotation_loader = None      # fn(records) -> {path: {"decision", "rating", "annotation"}}, called off the UI thread
        self._next_undo_id = 0
        self._history: list[dict] = []      # what undo steps back through: {"path", "decision": (before, after), "rating": (before, after)}
        self._rows: list[dict] = []
        self._sections: list = []           # the day and hour sections of the shown photos (grid_sections.Section), when sorted by a time
        self._selected: set[str] = set()    # photos picked on purpose (by `_path_key`): empty means "just the one the grid is on", and a scope of every photo shown
        self._filter = "all"
        self._min_rate = 0
        self._fmt = "all"
        self._sort = "name"
        self._capture_times: dict[str, float] = {}     # path -> when it was taken, read on a worker the first time it is sorted by
        self._capture_times_for = None                 # the folder load those were read for
        self._folder_token = 0
        self._captureTimesRead.connect(self._capture_times_arrived)
        self._adv: dict | None = None      # the advanced-filters dialog's part of the query: {"decisions", "min_rating", "file", "rest"} (rest: filter_match.rest_of(query))
        self._matcher = None               # decides the rest of a query for the photos read from a folder (filter_match.FilterMatcher)
        self._search_text = ""
        self._search_matches: set[str] = set()
        self._search_status = ""
        self._folder = ""
        # Photos of several folders shown together (library search results, every photo of a collection): {"title", "kind", "paths",
        # "return" (the folder that was open), "folders", "unread"}. None while a folder is open.
        self._virtual: dict | None = None
        self._pending_virtual: dict[int, dict] = {}
        self._loading = False
        self._load_token = 0                # the newest loadFolder request: an older scan that finishes later is dropped
        self._load_cancel: threading.Event | None = None    # set when a newer loadFolder replaces the read that holds it
        self._revision = 0
        self._loaded.connect(self._apply_loaded)
        self._mock: dict[str, dict] = {}
        self._mock_path = ""
        self._scope_kind = ""           # "" (the folder), "collection", "winners", "person" or "best": what the grid is limited to
        self._scope_id = ""
        self._scope_pred = None
        self._row_of_path: dict[str, int] | None = None     # path -> shown row; made when first asked for, dropped on every rebuild
        self._row_of_key: dict[str, int] | None = None      # the same by normalised path (case and slashes), for paths another program wrote
        # A folder that could not be read (an offline share, an unplugged drive) is looked at again every few seconds and opened when it is back.
        self._recheck = QTimer(self)
        self._recheck.timeout.connect(self._probe_folder)
        self._probing = False
        self._folderProbed.connect(self._folder_probed)
        self.loadErrorChanged.connect(self._watch_unavailable)

    # -- model ------------------------------------------------------------------------------------------------------------
    def roleNames(self) -> dict:
        return {
            PathRole: QByteArray(b"path"), NameRole: QByteArray(b"name"), ExtRole: QByteArray(b"ext"), RawRole: QByteArray(b"isRaw"),
            DecisionRole: QByteArray(b"decision"), RatingRole: QByteArray(b"rating"), AiRole: QByteArray(b"ai"), TitleRole: QByteArray(b"title"), SelectedRole: QByteArray(b"selected"),
            FolderNameRole: QByteArray(b"folderName"), VideoRole: QByteArray(b"isVideo"),
        }

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._rows)

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or not 0 <= index.row() < len(self._rows):
            return None
        row = self._rows[index.row()]
        if role == PathRole:
            return row["path"]
        if role == NameRole:
            return row["name"]
        if role == TitleRole:
            return _title(row)
        if role == ExtRole:
            return row["ext"]
        if role == RawRole:
            return row["raw"]
        if role == VideoRole:
            return row.get("video", False)
        if role == DecisionRole:
            return row["decision"]
        if role == RatingRole:
            return row["rating"]
        if role == AiRole:
            return row["ai"]
        if role == SelectedRole:
            return _path_key(row["path"]) in self._selected
        if role == FolderNameRole:
            return os.path.basename(os.path.dirname(row["path"]))
        return None

    # -- loading -----------------------------------------------------------------------------------------------------------
    @Slot(str)
    def loadFolder(self, folder: str) -> None:
        self._load_token += 1               # a click on another folder while one is still being read wins
        token = self._load_token
        if self._load_cancel is not None:
            self._load_cancel.set()         # the read this one replaces stops at its next step instead of reading a folder nobody will see
        cancel = self._load_cancel = threading.Event()
        if not self._loading:
            self._loading = True
            self.loadingChanged.emit()

        def dropped() -> bool:
            if not cancel.is_set():
                return False
            self._found_folders.pop(token, None)
            self._scan_errors.pop(token, None)
            return True

        def work() -> None:
            if dropped():
                return
            primer = None
            if self._after_scan is not None:
                primer = threading.Thread(target=self._after_scan, args=(folder,), name="qml-prime", daemon=True)
                primer.start()
            try:
                self._found_folders[token] = [{"name": f.name, "path": f.path} for f in scan_child_folders(folder)]
            except Exception:
                self._found_folders[token] = []
            if dropped():
                return
            # the folder's RAW edits keep only what they need (no full-size PNGs, no pictures of earlier saves): on its own thread
            threading.Thread(target=_slim_edits, args=(folder,), name="qml-slim-edits", daemon=True).start()
            try:
                records = [r for r in scan_folder(folder) if not r.is_folder]
            except Exception as error:                 # an offline share or a folder we may not read: say so, do not show it as empty
                records = []
                self._scan_errors[token] = format_scan_error(error)
            if primer is not None:
                primer.join()
            if dropped():
                return
            rows = self._rows_of(records)
            if not dropped():
                self._loaded.emit(rows, folder, token)

        threading.Thread(target=work, name="qml-scan", daemon=True).start()

    def _rows_of(self, records: list) -> list[dict]:
        """The grid's rows for scanner records, with what the decision store holds for them. Runs on a scan thread."""
        saved: dict = {}
        if self._annotation_loader is not None and records:
            try:
                saved = self._annotation_loader(records)
            except Exception:                      # an unreadable store: the photos open with nothing decided
                saved = {}
        rows = []
        for record in records:
            suffix = Path(record.path).suffix.lower()
            # What the decision store holds for the photo (nothing is rated or decided until the user does it), and no AI score (-1)
            # until the folder's saved AI report is read
            mine = saved.get(record.path) or {}
            decision, rating, ai = mine.get("decision", ""), mine.get("rating", 0), -1
            rows.append({
                "path": record.path, "name": record.name, "ext": suffix.lstrip(".").upper() or "FILE",
                "raw": suffix in RAW_SUFFIXES, "video": suffix in VIDEO_SUFFIXES, "decision": decision, "rating": rating, "ai": ai,
                "companions": tuple(record.companion_paths), "record": record, "annotation": mine.get("annotation"),
                "key": member_key(record.path),
            })
        return rows

    # -- photos of several folders together --------------------------------------------------------------------------------------
    @Slot("QVariantList", str, str)
    def loadPaths(self, paths, title: str, kind: str = "search") -> None:
        """Show the photos at `paths`, wherever they are, together in the grid: library search results ("search"), every photo of a
        collection ("collection"), a person's photos ("person").

        Each folder that holds one of them is read by the scanner on a worker, so a row is the same bundle (RAW, JPEG, sidecars) with the
        same saved decision as when its folder is open, and decisions, ratings, file actions and the viewer work on it by its path. There
        is no open folder meanwhile: `folder_dir()` and `folderPath` are empty, which is how everything that works on one folder (the AI
        analysis, the folder's search index, its watcher, folder cards) is told there is none. `virtualReturn` is the folder to go back to."""
        paths = [str(p) for p in paths if p]
        self._load_token += 1
        token = self._load_token
        if self._load_cancel is not None:
            self._load_cancel.set()
        cancel = self._load_cancel = threading.Event()
        came_from = self._virtual["return"] if self._virtual is not None else self._folder
        info = {"title": str(title), "kind": str(kind), "paths": paths, "return": came_from, "folders": 0, "unread": 0}
        self._pending_virtual[token] = info
        wanted: dict[str, set[str]] = {}
        for path in paths:
            wanted.setdefault(os.path.dirname(path), set()).add(_path_key(path))
        # Photos that are not files (the sample page's, a test's) cannot be scanned: they are taken from the rows that are shown now.
        every = set().union(*wanted.values()) if wanted else set()
        carried = [dict(r) for r in self._all if r.get("record") is None and _path_key(r["path"]) in every]
        if not self._loading:
            self._loading = True
            self.loadingChanged.emit()

        def work() -> None:
            records = []
            for folder, keys in wanted.items():
                if cancel.is_set():
                    self._pending_virtual.pop(token, None)
                    return
                try:
                    found = [r for r in scan_folder(folder) if not r.is_folder]
                except Exception:
                    info["unread"] += 1                 # that folder is away: its photos are left out, and the header says so
                    continue
                mine = [r for r in found if _path_key(r.path) in keys or any(_path_key(c) in keys for c in r.companion_paths)]
                if mine:
                    info["folders"] += 1
                    records.extend(mine)
            rows = self._rows_of(records)
            have = {_path_key(r["path"]) for r in rows}
            rows.extend(r for r in carried if _path_key(r["path"]) not in have)
            if carried:
                info["folders"] = len({os.path.dirname(r["path"]) for r in rows})
                info["unread"] = 0
            if cancel.is_set():
                self._pending_virtual.pop(token, None)
                return
            self._loaded.emit(rows, f"virtual:{kind}:{title}", token)

        threading.Thread(target=work, name="qml-scan-paths", daemon=True).start()

    def virtual_return(self) -> str:
        """The folder that was open before photos of several folders were shown ("" when none was, or a folder is open now)."""
        return self._virtual["return"] if self._virtual is not None else ""

    def _virtual_detail(self) -> str:
        v = self._virtual
        if v is None:
            return ""
        count, folders = len(self._all), v["folders"]
        text = f"{count:,} photo{'s' if count != 1 else ''} from {folders:,} folder{'s' if folders != 1 else ''}"
        if v["unread"]:
            text += f" \u00b7 {v['unread']:,} folder{'s' if v['unread'] != 1 else ''} could not be read"
        return text

    isVirtual = Property(bool, lambda self: self._virtual is not None, notify=virtualChanged)
    virtualTitle = Property(str, lambda self: self._virtual["title"] if self._virtual else "", notify=virtualChanged)
    virtualKind = Property(str, lambda self: self._virtual["kind"] if self._virtual else "", notify=virtualChanged)
    virtualChip = Property(str, lambda self: {"search": "Library search", "collection": "Collection \u00b7 every folder", "person": "Person \u00b7 every folder"}.get(
        self._virtual["kind"], "Several folders") if self._virtual else "", notify=virtualChanged)
    virtualDetail = Property(str, lambda self: self._virtual_detail(), notify=virtualChanged)
    virtualReturn = Property(str, lambda self: self.virtual_return(), notify=virtualChanged)

    # -- a folder that could not be read ------------------------------------------------------------------------------------------
    def _watch_unavailable(self) -> None:
        if self._load_error and not self._mock:             # (the folder's own path is set a moment after the error is announced)
            self._recheck.start(self.RECHECK_MS)
        else:
            self._recheck.stop()

    def _probe_folder(self) -> None:
        """Ask, off the UI thread, whether the folder that could not be read can be listed now. One question at a time: the one
        before may still be waiting on a share that does not answer."""
        if self._probing or self._loading or not self._load_error or not self._folder:
            return
        self._probing = True
        folder = self._folder

        def work() -> None:
            back = _readable(folder)
            try:
                self._folderProbed.emit(folder, back)
            except RuntimeError:
                pass                                    # the model was destroyed meanwhile

        threading.Thread(target=work, name="qml-folder-probe", daemon=True).start()

    def _folder_probed(self, folder: str, back: bool) -> None:
        self._probing = False
        if back and folder == self._folder and self._load_error and not self._loading:
            self.reload()

    def loadMock(self, directory: str) -> None:
        """Open p01..p12.jpg from `directory` with the mockup's exact names, decisions, ratings and capture data."""
        rows = []
        self._mock = {}
        for index, m in enumerate(_MOCK, 1):
            path = os.path.join(directory, f"p{index:02d}.jpg")
            rows.append({"path": path, "name": m[0], "ext": m[1], "raw": m[1] == "NEF", "decision": m[9], "rating": m[10], "ai": m[2]})
            self._mock[m[0]] = {"focus": m[3], "expo": m[4], "noise": m[5], "exposure": m[6], "focal": m[7], "captured": f"2026-05-14 {m[8]}"}
        self._mock_path = "Photos (D:) / 2026 / Georgia trip"
        self._apply_loaded(rows, "Kutaisi, Georgia")

    def _apply_loaded(self, rows: list, folder: str, token: int = -1) -> None:
        if token != -1 and token != self._load_token:
            self._found_folders.pop(token, None)
            self._scan_errors.pop(token, None)
            self._pending_virtual.pop(token, None)
            return                          # superseded by a newer loadFolder: that one reports when it is done
        was_virtual = self._virtual is not None
        self._virtual = self._pending_virtual.pop(token, None) if token != -1 else None
        error = self._scan_errors.pop(token, "") if token != -1 else ""
        if error != self._load_error:
            self._load_error = error
            self.loadErrorChanged.emit()
        self._all = rows
        self._folder_token += 1                        # capture times read for the rows before these are not for these
        same_folder = folder == self._folder
        if folder != self._folder and self._selected:
            self._selected = set()
            self.selectionChanged.emit()
        if folder != self._folder:
            self._scope_kind, self._scope_id, self._scope_pred = "", "", None      # a collection or person is not a folder: opening one leaves it
        if folder != self._folder:
            self._history = []
            self._search_text, self._search_matches, self._search_status = "", set(), ""
            self.searchChanged.emit()
            self.undoChanged.emit()
        if token != -1:
            self._subfolders = self._found_folders.pop(token, [])
        else:
            self._subfolders = []
        self._summaries = {k: v for k, v in self._summaries.items() if os.path.dirname(k) == folder} if folder != self._folder else self._summaries
        self._folder = folder
        self._loading = False
        if self._matcher is not None:
            self._matcher.forget()                                   # what was read for the last folder's photos is dropped
        self._read_for_query()
        self._rebuild(follow=same_folder)
        self.subfoldersChanged.emit()
        if was_virtual or self._virtual is not None:
            self.virtualChanged.emit()
        self.folderChanged.emit()
        # Folder bindings reset the grid cursor. Only announce completion after
        # they have run, so LibraryNav's requested/restored photo wins that reset.
        self.loadingChanged.emit()

    def setRows(self, rows: list[dict], folder: str = "") -> None:
        """Replace everything at once (benchmarks, tests)."""
        self._apply_loaded(rows, folder)

    def _scoped(self) -> list[dict]:
        pred = self._scope_pred
        return self._all if pred is None else [r for r in self._all if pred(r)]

    def set_scope(self, kind: str = "", ident: str = "", predicate=None) -> None:
        """Limit the grid to the folder's photos that satisfy `predicate(row)` (a collection, the winners, a person, a shortlist).

        Collections and people can span folders; the shell only has the open folder's photos, so only those are shown."""
        if (kind, ident) != (self._scope_kind, self._scope_id):
            self.scopeAboutToChange.emit(kind, ident)
        self._scope_kind, self._scope_id, self._scope_pred = kind, ident, predicate
        self._rebuild()
        self.scopeChanged.emit()
        self.subfoldersChanged.emit()

    def _filtered(self) -> bool:
        """A filter (Winners, Keep, Rejected, a minimum rating, a file type or the advanced filters) is narrowing the grid."""
        return self._filter != "all" or self._min_rate > 0 or self._fmt != "all" or bool(self._adv) or bool(self._search_text.strip())

    def _filter_ok(self, decision: str) -> bool:
        """The bar's Keep filter is everything that was not rejected (winners, keeps and frames nobody decided on): what is left after a cull marks its
        rejects. The other filters match their own decision."""
        if self._filter == "all":
            return True
        if self._filter == "keep":
            return decision != "rej"
        if self._filter == "undecided":
            return decision == ""
        return decision == self._filter

    def _rebuild(self, follow: bool = False) -> None:
        """Filter and sort again. `follow` says the grid should stay on the photo it is on (results that arrive on their own:
        AI scores, search matches, a refresh, a new sort) and not on the position in the list, where another photo now is."""
        self._follow_photo = follow
        rows = [
            r for r in self._scoped()
            if self._filter_ok(r["decision"])
            and r["rating"] >= self._min_rate
            and _format_ok(r, self._fmt)
            and self._advanced_ok(r, self._adv)
            and self._search_ok(r)
        ]
        if self._sort == "name":
            rows.sort(key=lambda r: natural_key(r["name"]))
        elif self._sort == "captured":
            # Until the capture times have been read (on a worker) the order is by when the files were changed.
            self._want_capture_times()
            times = self._capture_times
            rows.sort(key=lambda r: (times.get(r["path"]) if r["path"] in times else _modified(r) / 1e9, natural_key(r["name"])))
        elif self._sort == "modified":
            rows.sort(key=lambda r: (_modified(r), natural_key(r["name"])))
        elif self._sort == "size":
            rows.sort(key=lambda r: (-_size(r), natural_key(r["name"])))
        elif self._sort == "ai":
            rows.sort(key=lambda r: -r["ai"])
        elif self._sort == "rating":
            rows.sort(key=lambda r: -r["rating"])
        elif self._sort == "decision":
            order = {"win": 0, "keep": 1, "rev": 2, "": 3, "rej": 4}
            rows.sort(key=lambda r: order.get(r["decision"], 3))
        sections = self._sections_of(rows)
        self.beginResetModel()
        self._rows = rows
        self._sections = sections
        self._row_of_path = self._row_of_key = None
        self.endResetModel()
        self.countsChanged.emit()
        self.subfoldersChanged.emit()
        self._bump()

    def _sections_of(self, rows: list[dict]) -> list:
        """Day (and hour) sections when the photos are in time order; none for the other orders, or when no photo has a time."""
        if self._sort == "captured":
            times = self._capture_times
            return sections_for([times[r["path"]] if r["path"] in times else _modified(r) / 1e9 for r in rows])
        if self._sort == "modified":
            return sections_for([_modified(r) / 1e9 for r in rows])
        return []

    def sections(self) -> list:
        """The sections the shown photos fall into (`grid_sections.Section`), in order; [] when the grid has no headers."""
        return self._sections

    # -- advanced filters (filters_model.py) -------------------------------------------------------------------------------
    def _search_ok(self, row: dict) -> bool:
        needle = self._search_text.strip().casefold()
        if not needle:
            return True
        paths = (row["path"], *row.get("companions", ()))
        return (needle in row["name"].casefold()
                or any(needle in os.path.basename(path).casefold() or _path_key(path) in self._search_matches for path in paths))

    @Slot(str)
    def setSearch(self, text: str) -> None:
        if text == self._search_text:
            return
        self._search_text, self._search_matches, self._search_status = text, set(), ""
        self._rebuild()
        self.searchChanged.emit()
        self.searchRequested.emit(text)

    def search_results(self, paths, status: str) -> None:
        self._search_matches = {_path_key(path) for path in paths}
        self._search_status = status
        self._rebuild(follow=True)
        self.searchChanged.emit()

    def set_search_status(self, status: str) -> None:
        """Change what the search box says is going on, and nothing else: the photos shown stay as they are."""
        if status != self._search_status:
            self._search_status = status
            self.searchChanged.emit()

    searchText = Property(str, lambda self: self._search_text, notify=searchChanged)
    searchStatus = Property(str, lambda self: self._search_status, notify=searchChanged)

    def _advanced_ok(self, row: dict, adv: dict | None) -> bool:
        if not adv:
            return True
        if adv["decisions"] is not None and row["decision"] not in adv["decisions"]:
            return False
        if row["rating"] < adv["min_rating"]:
            return False
        rest = adv.get("rest")
        if rest is not None and self._matcher is not None and row.get("record") is not None:
            return self._matcher.matches(row, rest)                  # a photo read from a folder: the Widgets' own rule decides the file type too (a RAW's JPEG, a PNG)
        return adv["file"] is None or (row["raw"] if adv["file"] == "raw" else not row["raw"])

    def set_matcher(self, matcher) -> None:
        """Hand over what decides the part of an Advanced filters query that is not decision, rating and RAW/JPEG (filter_match.py)."""
        self._matcher = matcher
        matcher.changed.connect(self.refilter)

    def has_records(self) -> bool:
        """Were these photos read from a folder (so a query can be decided on them), rather than being the sample page's?"""
        return any(r.get("record") is not None for r in self._all[:1])

    def refilter(self) -> None:
        """Decide the applied Advanced filters again (the capture data or the AI report they need has arrived)."""
        if self._adv:
            self._rebuild()

    def apply_advanced(self, spec: dict | None) -> None:
        self._adv = spec
        self._read_for_query()
        self._rebuild()

    def _read_for_query(self) -> None:
        rest = (self._adv or {}).get("rest")
        if rest is not None and rest.requires_metadata and self._matcher is not None:
            self._matcher.need_metadata(self._all)

    def count_matching(self, spec: dict | None) -> int:
        """How many of the folder's photos the dialog's filters keep (the rail's and bar's own filters are not counted)."""
        return sum(1 for r in self._all if self._advanced_ok(r, spec))

    def collect(self, *, row: int | None = None, decision: str | None = None, min_rating: int = 0) -> list[dict]:
        """Photos for sharing: the shown row `row`, or everything in the folder with `decision` and at least `min_rating` stars.

        Each is {"path", "name", "companions"}; a RAW's JPEG (and the like) travels with it."""
        if row is not None:
            source = [self._rows[row]] if 0 <= row < len(self._rows) else []
        else:
            source = [r for r in self._all if (decision is None or r["decision"] == decision) and r["rating"] >= min_rating]
        return [{"path": r["path"], "name": r["name"], "decision": r["decision"], "companions": tuple(r.get("companions", ()))} for r in source]

    # -- view state --------------------------------------------------------------------------------------------------------
    @Slot(str)
    def setFilter(self, decision: str) -> None:
        if decision != self._filter:
            self._filter = decision
            self._rebuild()

    @Slot(int)
    def setMinRating(self, value: int) -> None:
        if value != self._min_rate:
            self._min_rate = value
            self._rebuild()

    @Slot(str)
    def setFormat(self, fmt: str) -> None:
        if fmt != self._fmt:
            self._fmt = fmt
            self._rebuild()

    @Slot(str)
    def setSort(self, key: str) -> None:
        if key != self._sort and key in SORT_KEYS:
            self._sort = key
            self._rebuild(follow=True)

    # What the Sort menus list, in one place: [key, label].
    sortOptions = Property("QVariantList", lambda self: [list(option) for option in SORTS], constant=True)
    sortKeys = Property("QStringList", lambda self: list(SORT_KEYS), constant=True)

    def _want_capture_times(self) -> None:
        """Read the capture times of the open folder's photos once, on a worker; the grid is sorted again when they arrive."""
        if self._capture_times_for == self._folder_token or not self._all:
            return
        self._capture_times_for = token = self._folder_token
        self._capture_times = {}
        wanted = [(r["path"], _modified(r)) for r in self._all if r.get("record") is not None]
        if not wanted:
            return

        def work() -> None:
            from ..capture_times import capture_or_modified

            found = {}
            for path, modified in wanted:
                if self._folder_token != token:
                    return                              # another folder was opened meanwhile
                found[path] = capture_or_modified(path, modified)
            try:
                self._captureTimesRead.emit(token, found)
            except RuntimeError:
                pass                                    # the model was destroyed meanwhile

        threading.Thread(target=work, name="qml-capture-times", daemon=True).start()

    def _capture_times_arrived(self, token: int, found: dict) -> None:
        if token != self._folder_token:
            return
        self._capture_times = found
        self.captureTimesChanged.emit()
        if self._sort == "captured":
            self._rebuild(follow=True)

    def capture_times(self) -> dict[str, float]:
        """path -> when it was taken (read-only). Empty until the worker has read them: asking starts the read, `captureTimesChanged` says when."""
        self._want_capture_times()
        return self._capture_times

    @Slot()
    def clearFilters(self) -> None:
        self._filter, self._min_rate, self._fmt, self._adv = "all", 0, "all", None
        self.setSearch("")
        self._rebuild()

    @Slot(str, result=str)
    def folderSummary(self, path: str) -> str:
        """"42 photos, 3 folders" for a child folder, or "" until it has been counted (on a thread; ``folderSummaryReady`` says when)."""
        known = self._summaries.get(path)
        if known is not None:
            return known
        self._summaries[path] = ""

        def count() -> None:
            photos = folders = clips = 0
            try:
                with os.scandir(path) as entries:
                    for entry in entries:
                        try:
                            if entry.is_dir(follow_symlinks=False):
                                folders += 1
                            elif is_image_file_candidate(entry.name):
                                photos += 1
                            elif is_video_file_candidate(entry.name):
                                clips += 1
                        except OSError:
                            continue
            except OSError:
                self._summaries[path] = "Unavailable"
                self.folderSummaryReady.emit(path)
                return
            parts = [f"{photos} photo{'s' if photos != 1 else ''}"] if photos or not (folders or clips) else []
            if clips:
                parts.append(f"{clips} video{'s' if clips != 1 else ''}")
            if folders:
                parts.append(f"{folders} folder{'s' if folders != 1 else ''}")
            self._summaries[path] = ", ".join(parts)
            self.folderSummaryReady.emit(path)

        threading.Thread(target=count, name="qml-folder-count", daemon=True).start()
        return ""

    def set_after_scan(self, fn) -> None:
        self._after_scan = fn

    def set_annotation_loader(self, loader) -> None:
        """`loader(records)` returns {path: {"decision", "rating", "annotation"}} for the photos the decision store knows; it runs on the scan thread."""
        self._annotation_loader = loader

    def _record_change(self, target: dict, decision: tuple, rating: tuple) -> None:
        if decision[0] == decision[1] and rating[0] == rating[1]:
            return
        self._history.append({"path": target["path"], "decision": decision, "rating": rating})
        del self._history[:-200]
        self.undoChanged.emit()
        if target.get("record") is not None:
            self.annotationChanged.emit(target)

    # -- picking several photos ---------------------------------------------------------------------------------------------
    def _notify_selection(self, rows: list[int]) -> None:
        if rows:
            # One change for the span the rows lie in: one per row made Select All of a large folder emit tens of thousands.
            self.dataChanged.emit(self.index(min(rows)), self.index(max(rows)), [SelectedRole])
        self.selectionChanged.emit()

    def _selected_rows(self) -> list[int]:
        return [i for i, r in enumerate(self._rows) if _path_key(r["path"]) in self._selected]

    @Slot()
    def clearSelection(self) -> None:
        if not self._selected:
            return
        before = self._selected_rows()
        self._selected = set()
        self._notify_selection(before)

    @Slot(int, int)
    def toggleSelected(self, row: int, current: int = -1) -> None:
        """Ctrl+click: add the photo to the pick or take it out. With nothing picked yet the photo the grid was on (`current`) is picked first."""
        if not 0 <= row < len(self._rows):
            return
        changed = []
        if not self._selected and 0 <= current < len(self._rows) and current != row:
            self._selected.add(_path_key(self._rows[current]["path"]))
            changed.append(current)
        key = _path_key(self._rows[row]["path"])
        self._selected.symmetric_difference_update({key})
        changed.append(row)
        self._notify_selection(changed)

    @Slot(int, int)
    def selectRange(self, anchor: int, row: int) -> None:
        """Shift+click or Shift+arrow: pick every photo from `anchor` to `row`."""
        if not self._rows:
            return
        low, high = sorted((max(0, min(len(self._rows) - 1, anchor)), max(0, min(len(self._rows) - 1, row))))
        before = set(self._selected_rows())
        self._selected = {_path_key(self._rows[i]["path"]) for i in range(low, high + 1)}
        self._notify_selection(sorted(before | set(range(low, high + 1))))

    @Slot()
    def selectAll(self) -> None:
        if not self._rows:
            return
        self._selected = {_path_key(r["path"]) for r in self._rows}
        self._notify_selection(list(range(len(self._rows))))

    @Slot(int, result="QVariantList")
    def selectionRows(self, current: int) -> list:
        """The rows an action applies to: the ones picked on purpose, else the row the grid is on."""
        picked = self._selected_rows()
        return picked if picked else ([current] if 0 <= current < len(self._rows) else [])

    def scope_rows(self) -> list[dict]:
        """The photos a batch or a handoff takes: the ones picked on purpose, else every photo shown."""
        picked = self._selected_rows()
        return [self._rows[i] for i in picked] if picked else list(self._rows)

    picked = Property(int, lambda self: len(self._selected_rows()), notify=selectionChanged)

    @Slot(int, str, result="QVariantMap")
    def renameCheck(self, row: int, name: str) -> dict:
        """What the grid's rename field shows under a name being typed: {"error", "warning", "same"}. The disk is not looked at."""
        from .rename_one import check

        item = self.row_at(row)
        if item is None:
            return {"error": "There is no photo to rename.", "warning": "", "same": False}
        return check(item["path"], name)

    @Slot(result=bool)
    def resetFollowsPhoto(self) -> bool:
        """Asked by the grid while the list is being rebuilt: stay on the same photo (True) or the same position (False)."""
        return self._follow_photo
    # Why the open folder could not be read ("" when it could): an offline share or a folder we may not open is not an empty folder.
    loadError = Property(str, lambda self: self._load_error, notify=loadErrorChanged)

    def _decide_many(self, rows: list[int], decision: str | None = None, rating: int | None = None) -> None:
        """Set a decision or a rating on several photos as one step (Ctrl+Z takes all of them back). It clears when every one already has it."""
        targets = [self._rows[i] for i in rows if 0 <= i < len(self._rows)]
        if not targets:
            return
        field, value = ("decision", decision) if decision is not None else ("rating", rating)
        new = "" if field == "decision" else 0
        if not all(t[field] == value for t in targets):
            new = value
        before = {t["path"]: (t["decision"], t["rating"]) for t in targets}
        for t in targets:
            t[field] = new
        inside = [i for i in rows if 0 <= i < len(self._rows)]
        self.dataChanged.emit(self.index(min(inside)), self.index(max(inside)), [DecisionRole if field == "decision" else RatingRole])
        self.countsChanged.emit()
        self._bump()
        changed = [t for t in targets if before[t["path"]] != (t["decision"], t["rating"])]
        for t in changed:
            if t.get("record") is not None:
                self.annotationChanged.emit(t)
        if not changed:
            return

        def undo() -> bool:
            for t in changed:
                mine = next((r for r in self._all if r["path"] == t["path"]), None)
                if mine is not None:
                    mine["decision"], mine["rating"] = before[t["path"]]
                    if mine.get("record") is not None:
                        self.annotationChanged.emit(mine)
            self._rebuild()
            return True

        self.push_undo(f"{field} of {len(changed)} photos", undo)

    @Slot("QVariantList", str)
    def setDecisionMany(self, rows: list, decision: str) -> None:
        if len(rows) == 1:
            self.setDecision(int(rows[0]), decision)
        else:
            self._decide_many([int(r) for r in rows], decision=decision)

    @Slot("QVariantList", int)
    def setRatingMany(self, rows: list, value: int) -> None:
        if len(rows) == 1:
            self.setRating(int(rows[0]), value)
        else:
            self._decide_many([int(r) for r in rows], rating=value)

    @Slot(int, str)
    def setDecision(self, row: int, decision: str) -> None:
        if not 0 <= row < len(self._rows):
            return
        target = self._rows[row]
        before = target["decision"]
        target["decision"] = "" if before == decision else decision
        index = self.index(row)
        self.dataChanged.emit(index, index, [DecisionRole])
        self.countsChanged.emit()
        self._bump()
        self._record_change(target, (before, target["decision"]), (target["rating"],) * 2)

    def update_decision_values(self, values: dict[str, str], *, publish: bool = True) -> dict[str, str]:
        """Set exact values (never toggle), optionally deferring expensive UI notifications.

        Annotation writes still enter the existing background persistence queue.
        The caller groups these changes into one undo entry after its final batch.
        """
        previous = {}
        for target in self._all:
            path = target["path"]
            if path not in values or target["decision"] == values[path]:
                continue
            previous[path] = target["decision"]
            target["decision"] = values[path]
            if target.get("record") is not None:
                self.annotationChanged.emit(target)
        if publish and previous:
            self.publish_decision_values()
        return previous

    def publish_decision_values(self) -> None:
        """Refresh views once after a group of exact decision updates."""
        if self._rows:
            self.dataChanged.emit(self.index(0), self.index(len(self._rows) - 1), [DecisionRole])
        self.countsChanged.emit()
        self._bump()

    @Slot(int, int)
    def setRating(self, row: int, value: int) -> None:
        if not 0 <= row < len(self._rows):
            return
        target = self._rows[row]
        before = target["rating"]
        target["rating"] = 0 if before == value else value
        index = self.index(row)
        self.dataChanged.emit(index, index, [RatingRole])
        self._bump()
        self._record_change(target, (target["decision"],) * 2, (before, target["rating"]))

    canUndo = Property(bool, lambda self: bool(self._history), notify=undoChanged)

    def push_undo(self, label: str, undo_fn) -> int:
        """Add a step that is not a decision or a rating (a delete, a move): `undo_fn()` takes it back and returns True when it did. Returns the step's id."""
        self._next_undo_id += 1
        self._history.append({"id": self._next_undo_id, "label": label, "call": undo_fn})
        del self._history[:-200]
        self.undoChanged.emit()
        return self._next_undo_id

    def undo_entry(self, entry_id: int) -> bool:
        """Take back one specific step (a toast's Undo button), wherever it is in the history."""
        for i, step in enumerate(self._history):
            if step.get("id") == entry_id:
                try:
                    done = bool(step["call"]())
                except OSError:
                    done = False
                if done:  # a step that could not be taken back stays, so it can be tried again
                    self._history = [other for other in self._history if other is not step]
                    self.undoChanged.emit()
                return done
        return False

    @Slot(result=str)
    def undo(self) -> str:
        """Step back the last change made in this folder (a decision, a rating, a delete or a move); returns what it undid ("" when there is nothing)."""
        while self._history:
            step = self._history[-1]
            if "call" in step:
                try:
                    done = bool(step["call"]())
                except OSError:
                    done = False
                if not done:
                    # Leave it on the history and stop: falling through would take back an older, unrelated change.
                    self.undoFailed.emit(step["label"])
                    return ""
                self._history.pop()
                self.undoChanged.emit()
                return step["label"]
            self._history.pop()
            self.undoChanged.emit()
            target = next((r for r in self._all if r["path"] == step["path"]), None)
            if target is None:
                continue                           # the photo is gone (moved or deleted): its change cannot be taken back
            target["decision"], target["rating"] = step["decision"][0], step["rating"][0]
            self._rebuild()
            self.countsChanged.emit()
            self._bump()
            if target.get("record") is not None:
                self.annotationChanged.emit(target)
            what = "decision" if step["decision"][0] != step["decision"][1] else "rating"
            return f"{what} of {target['name']}"
        return ""

    def remove_paths(self, paths) -> None:
        """Take photos out of the list (they were deleted or moved away) without reading the folder again."""
        gone = {_path_key(p) for p in paths}
        self._all = [r for r in self._all if _path_key(r["path"]) not in gone]
        self._history = [h for h in self._history if "call" in h or _path_key(h["path"]) not in gone]
        self._row_of_path = self._row_of_key = None
        self._rebuild()
        self.countsChanged.emit()
        self._bump()
        self.undoChanged.emit()

    @Slot(str, str)
    def add_beside(self, beside: str, path: str) -> None:
        """Put a file the app has just made (a frame saved from a clip) in the list right after ``beside``, without reading the folder
        again. Sorted by name or date it stays there too: it is named after the clip and has the clip's file times."""
        from ..models import ImageRecord

        if not path or self._row_of_path_any(path):
            return
        try:
            stat = os.stat(path)
        except OSError:
            return
        record = ImageRecord(path=path, name=os.path.basename(path), size=stat.st_size, modified_ns=stat.st_mtime_ns,
                             primary_size=stat.st_size, primary_modified_ns=stat.st_mtime_ns)
        row = self._rows_of([record])[0]
        key = _path_key(beside)
        at = next((i + 1 for i, r in enumerate(self._all) if _path_key(r["path"]) == key), len(self._all))
        self._all.insert(at, row)
        self._row_of_path = self._row_of_key = None
        self._rebuild()
        self.countsChanged.emit()
        self._bump()

    def file_changed(self, path: str) -> None:
        """A file the app rewrote where it was (a clip saved trimmed): its row takes the file's new size and time, so its thumbnail,
        length and size are read again, without reading the folder again."""
        import dataclasses

        try:
            stat = os.stat(path)
        except OSError:
            return
        key = _path_key(path)
        for row in self._all:
            record = row.get("record")
            if _path_key(row["path"]) != key or record is None:
                continue
            grew = stat.st_size - record.identity_size
            row["record"] = dataclasses.replace(record, size=max(0, record.size + grew), modified_ns=max(record.modified_ns, stat.st_mtime_ns),
                                                primary_size=stat.st_size, primary_modified_ns=stat.st_mtime_ns)
        self._bump()

    def _row_of_path_any(self, path: str) -> bool:
        key = _path_key(path)
        return any(_path_key(r["path"]) == key for r in self._all)

    @Slot()
    def reload(self) -> None:
        """Read the open folder again (after files came back or went away)."""
        if self._virtual is not None:
            self.loadPaths(self._virtual["paths"], self._virtual["title"], self._virtual["kind"])      # the same photos, wherever they are now
        elif self._folder and not self._mock:
            self.loadFolder(self._folder)

    def _bump(self) -> None:
        self._revision += 1
        self.revisionChanged.emit()

    @Slot(int, result="QVariantMap")
    def get(self, row: int) -> dict:
        """Everything the inspector shows for one row: the row and its position. The capture data, the Quality and the AI tab are not here (`captureData`,
        `inspection` and `aiScores` answer those) except for the mockup's twelve photos, which carry theirs."""
        if not 0 <= row < len(self._rows):
            return {}
        item = self._rows[row]
        detail = dict(item, isRaw=item["raw"], title=_title(item), position=row + 1, count=len(self._rows))
        mock = self._mock.get(item["name"])
        if mock:
            detail["capture"] = {"ready": True, "camera": "Nikon Z 6", "lens": "24-70 mm f/4 S", "exposure": mock["exposure"], "focal": mock["focal"],
                                 "captured": mock["captured"], "pixels": "6048 \u00d7 4024"}
            group = [{"path": self._rows[(row + n) % len(self._rows)]["path"], "row": (row + n) % len(self._rows), "current": n == 0} for n in range(4)]
            detail.update(mock, measured=sample_measured(mock["focus"], mock["expo"], mock["noise"]),
                          aiCall=sample_ai(item["ai"], item["decision"], mock["focus"], mock["expo"], group))
        detail.pop("record", None)           # Python objects: QML has no use for them
        detail.pop("annotation", None)
        detail.pop("key", None)
        return detail

    def all_rows(self) -> list[dict]:
        """Every photo of the open folder, shown or not (the list itself: do not change it)."""
        return self._all

    def folder_dir(self) -> str:
        """The folder on the disk the shown photos were read from ("" for the mockup's sample page)."""
        return "" if self._mock or self._virtual is not None else self._folder

    def rescore(self, score_of) -> None:
        """Give every photo its AI score: `score_of(row)` is 0..100, or None for a photo the AI has not scored (it gets -1)."""
        for row in self._all:
            value = score_of(row)
            row["ai"] = -1 if value is None else int(value)
        if self._sort == "ai" or self._adv:                         # the order, or what an applied filter keeps, may follow the scores
            self._rebuild(follow=True)
        elif self._rows:
            self.dataChanged.emit(self.index(0), self.index(len(self._rows) - 1), [AiRole])
            self._bump()

    def row_at(self, row: int) -> dict | None:
        """The shown row `row` as the model holds it (path, name, decision, rating, and the scanner's `record` for real folders)."""
        return self._rows[row] if 0 <= row < len(self._rows) else None

    @Slot(str, result=int)
    def rowForPath(self, path: str) -> int:
        return self.row_for_path(path)

    def row_for_path(self, path: str) -> int:
        """Where `path` is among the shown photos, or -1 (a path written with other slashes or capitals still finds its photo)."""
        if self._row_of_path is None:
            self._row_of_path = {r["path"]: i for i, r in enumerate(self._rows)}
        row = self._row_of_path.get(path)
        if row is not None:
            return row
        if self._row_of_key is None:
            self._row_of_key = {_path_key(r["path"]): i for i, r in enumerate(self._rows)}
        return self._row_of_key.get(_path_key(path), -1)

    # -- properties for the bar and header ---------------------------------------------------------------------------------
    def _count(self, decision: str) -> int:
        return sum(1 for r in self._scoped() if r["decision"] == decision)

    revision = Property(int, lambda self: self._revision, notify=revisionChanged)
    total = Property(int, lambda self: len(self._scoped()), notify=countsChanged)
    scopeKind = Property(str, lambda self: self._scope_kind, notify=scopeChanged)
    scopeId = Property(str, lambda self: self._scope_id, notify=scopeChanged)
    shown = Property(int, lambda self: len(self._rows), notify=countsChanged)
    winCount = Property(int, lambda self: self._count("win"), notify=countsChanged)
    keepCount = Property(int, lambda self: sum(1 for r in self._scoped() if r["decision"] != "rej"), notify=countsChanged)   # what the Keep filter shows: everything not rejected
    rejCount = Property(int, lambda self: self._count("rej"), notify=countsChanged)
    undecidedCount = Property(int, lambda self: self._count(""), notify=countsChanged)      # nothing decided yet: what is left to go through
    loading = Property(bool, lambda self: self._loading, notify=loadingChanged)
    subfolders = Property(list, lambda self: [] if self._scope_kind else list(self._subfolders), notify=subfoldersChanged)   # photo filters must not remove navigation into child folders
    # Photos of several folders shown together are not a folder: its name and path are empty then (`virtualTitle` names what is shown).
    folderName = Property(str, lambda self: "" if self._virtual is not None else os.path.basename(self._folder.rstrip("/\\")) or self._folder, notify=folderChanged)
    leafName = Property(str, lambda self: "Kutaisi" if self._mock else "" if self._virtual is not None else os.path.basename(self._folder.rstrip("/\\")), notify=folderChanged)
    folderPath = Property(str, lambda self: "" if self._virtual is not None else self._mock_path or self._folder, notify=folderChanged)


class GridModel(QAbstractListModel):
    """What the grid shows: the open folder's child folders first, then its photos, in one list so they fill the grid side by side.

    Without sections the photo rows are the PhotoModel's own, shifted by the number of folders (``folders``). When the photos are in
    time order they come in day and hour sections (`PhotoModel.sections`): each section starts a new row of the grid with a header
    cell, and the row it ends in is filled out with empty cells (`grid_sections.layout`), so the view stays a uniform grid. Which
    cell a photo is in then depends on how many columns the grid has (`setColumns`). Everything else in the shell keeps asking the
    PhotoModel for photo rows; the grid translates with `indexOfRow` and `rowAt`."""

    foldersChanged = Signal()
    sectionsChanged = Signal()

    def __init__(self, photos: PhotoModel, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._photos = photos
        self._n = 0
        self._columns = 1
        self._cells: list[int] | None = None           # the cells after the folders when there are sections; None: photo rows, one after another
        self._index_of_row: list[int] = []
        self._sections: list = []
        self._own_reset = False
        photos.modelAboutToBeReset.connect(self.beginResetModel)
        photos.modelReset.connect(self._reset)
        photos.dataChanged.connect(self._changed)

    def _folders(self) -> list[dict]:
        return self._photos.subfolders

    def _lay_out(self) -> None:
        self._n = len(self._folders())
        self._sections = list(self._photos.sections())
        if self._sections:
            self._cells, self._index_of_row = layout(self._sections, self._columns, self._n)
        else:
            self._cells, self._index_of_row = None, []

    def _reset(self) -> None:
        self._lay_out()
        self.endResetModel()
        self.foldersChanged.emit()
        self.sectionsChanged.emit()

    @Slot(int)
    def setColumns(self, columns: int) -> None:
        """How many cells a row of the grid has. Sections start on a new row, so their cells are laid out again when it changes."""
        columns = max(1, int(columns))
        if columns == self._columns:
            return
        self._columns = columns
        if self._cells is None:
            return
        self._own_reset = True
        self.beginResetModel()
        self._lay_out()
        self.endResetModel()
        self._own_reset = False
        self.sectionsChanged.emit()

    @Slot(result=bool)
    def resetFollowsPhoto(self) -> bool:
        """Asked by the grid while the list is being rebuilt: stay on the same photo (True) or the same position (False)."""
        return self._own_reset or self._photos.resetFollowsPhoto()

    def _changed(self, top: QModelIndex, bottom: QModelIndex, roles) -> None:
        if self._cells is None:
            if self._n + self._photos.rowCount() != self.rowCount():
                return                                      # a reset is on its way
            self.dataChanged.emit(self.index(top.row() + self._n), self.index(bottom.row() + self._n), roles)
        elif bottom.row() < len(self._index_of_row):
            self.dataChanged.emit(self.index(self._index_of_row[top.row()]), self.index(self._index_of_row[bottom.row()]), roles)

    def roleNames(self) -> dict:
        names = dict(self._photos.roleNames())
        names[FolderRole] = QByteArray(b"isFolder")
        names[KindRole] = QByteArray(b"cellKind")
        names[PhotoRowRole] = QByteArray(b"photoRow")
        names[SectionDetailRole] = QByteArray(b"sectionDetail")
        names[SectionCountRole] = QByteArray(b"sectionCount")
        names[SectionStartRole] = QByteArray(b"sectionStart")
        return names

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        if parent.isValid():
            return 0
        return self._n + (self._photos.rowCount() if self._cells is None else len(self._cells))

    def _cell(self, row: int) -> int:
        """What cell `row` (at or after the folders) shows: a photo row, FILLER, or a header as -2 - section."""
        if self._cells is None:
            return row - self._n
        return self._cells[row - self._n] if row - self._n < len(self._cells) else FILLER

    _BLANK = {PathRole: "", NameRole: "", TitleRole: "", ExtRole: "", RawRole: False, VideoRole: False, DecisionRole: "", RatingRole: 0, AiRole: -1, SelectedRole: False,
              FolderRole: False, FolderNameRole: "", PhotoRowRole: -1, SectionDetailRole: "", SectionCountRole: 0, SectionStartRole: -1}

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        row = index.row()
        if row >= self._n:
            cell = self._cell(row)
            if cell >= 0:
                if role == FolderRole:
                    return False
                if role == KindRole:
                    return CELL_PHOTO
                if role == PhotoRowRole:
                    return cell
                if role in (SectionDetailRole, SectionCountRole, SectionStartRole):
                    return self._BLANK.get(role)
                return self._photos.data(self._photos.index(cell), role)
            if cell == FILLER:
                return CELL_FILLER if role == KindRole else self._BLANK.get(role)
            section = self._sections[-2 - cell]
            if role == KindRole:
                return CELL_HEADER
            if role in (NameRole, TitleRole):
                return section.title
            if role == SectionDetailRole:
                return section.detail
            if role == SectionCountRole:
                return section.count
            if role == SectionStartRole:
                return section.start
            return self._BLANK.get(role)
        folder = self._folders()[row] if row < len(self._folders()) else {"name": "", "path": ""}
        if role in (PathRole,):
            return folder["path"]
        if role in (NameRole, TitleRole):
            return folder["name"]
        if role == FolderRole:
            return True
        if role == KindRole:
            return CELL_FOLDER
        return self._BLANK.get(role)

    # -- photo rows and grid cells -------------------------------------------------------------------------------------------
    @Slot(int, result=int)
    def rowAt(self, index: int) -> int:
        """The photo row the cell `index` shows. A folder card answers its place before the photos (below zero); a header or an empty cell -1."""
        if index < self._n or self._cells is None:
            return index - self._n
        cell = self._cell(index) if index < self.rowCount() else FILLER
        return cell if cell >= 0 else -1

    @Slot(int, result=int)
    def indexOfRow(self, row: int) -> int:
        """The cell that shows the photo row `row` (a row below zero is a folder card, as `rowAt` answers it)."""
        if row < 0 or self._cells is None:
            return row + self._n
        if not self._index_of_row:
            return self._n
        return self._index_of_row[min(row, len(self._index_of_row) - 1)]

    def _stop(self, index: int) -> bool:
        """Can the cursor be on this cell? (A photo or a folder card; not a header or an empty cell.)"""
        return 0 <= index < self.rowCount() and (index < self._n or self._cell(index) >= 0)

    @Slot(int, int, result=int)
    def landing(self, index: int, origin: int) -> int:
        """Where a move of the cursor from `origin` to `index` ends: on `index`, or, when that is a header or an empty cell, on the
        photo meant. One step along a row goes on in its direction; a jump (a row up or down, a page, Home, End) takes the photo
        before an empty cell and the photo after a header. `origin` when there is nowhere to go."""
        count = self.rowCount()
        if count == 0:
            return -1
        index = max(0, min(count - 1, index))
        if self._cells is None or self._stop(index):
            return index
        if abs(index - origin) == 1:
            step = 1 if index > origin else -1
        else:
            step = -1 if self._cell(index) == FILLER else 1
        at = index
        while 0 <= at < count and not self._stop(at):
            at += step
        if 0 <= at < count:
            return at
        at = index
        while 0 <= at < count and not self._stop(at):          # nothing that way (a header that opens the list): the other way
            at -= step
        return at if 0 <= at < count and abs(index - origin) != 1 else origin

    folders = Property(int, lambda self: self._n, notify=foldersChanged)
    sectioned = Property(bool, lambda self: self._cells is not None, notify=sectionsChanged)
