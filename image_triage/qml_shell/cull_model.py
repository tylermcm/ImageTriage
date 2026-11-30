"""The Cull window and the AI Center (mockup: scripts/qml_parity/cull.dc.html).

What is real here: the wording and the rules the cull follows (reason names, thresholds and their measured defaults from
`cascade.model.CascadeSettings`, the CPU-ranking warning from `cascade.launch`), the ranking-on-CPU setting (`ai/cascade_rank_on_cpu`),
rejecting frames (the grid's own decision), and everything the AI Center shows about this PC: whether the AI runtime is installed and starts, the
graphics card, the Visual C++ runtime and the three models, and the buttons that install, repair and remove them (`ai_center.py`). What is **Sample**:
the analysis itself (a scripted run that flags frames by a hash of their names, nothing is measured). In `--mock` and the tests the AI Center is
the mockup's scripted one.
See docs/qml_unwired.md, section "Cull window and AI Center".
"""
from __future__ import annotations

import threading
import json
import time
import zlib

from PySide6.QtCore import Property, QObject, Qt, QTimer, Signal, Slot

from ..ai_setup_plan import format_mb
from ..app_identity import user_settings
from ..cascade.launch import CPU_SECONDS_PER_FRAME_FAST, CPU_SECONDS_PER_FRAME_LAPTOP
from ..cascade.model import CascadeSettings
from ..cascade.rankers.spec import MANIQA, QREALIGN
from ..cascade import controls as cascade_controls
from .ai_center import STATE_WORDS, TORCH_MODELS, AiCenterBackend
from .cull_real import CullRun, outcomes_from_bundle, outcomes_from_result, reason_of, stacks_of

CPU_KEY = "ai/cascade_rank_on_cpu"
SENS_KEY = "ai/cascade_default_strictness"          # new, the shell's: how strict the Cull window starts (the Widgets app has no such choice)
_D = CascadeSettings()
# Measured defaults ("Balanced"); the other two are presets around them.
PRESETS = {
    "careful": {"split": _D.split_jump, "dup": _D.duplicate_distance, "soft": 30, "clip": 15, "blown": 50, "blink": 70,
                "rdist": 6, "ssim": 75, "rwin": _D.repeat_window, "rounds": 1},
    "balanced": {"split": _D.split_jump, "dup": _D.duplicate_distance, "soft": round(_D.soft_ratio * 100), "clip": round(_D.clip_floor * 100),
                 "blown": round(_D.blown_out * 100), "blink": 60,
                 "rdist": _D.repeat_distance, "ssim": round(_D.ssim_threshold * 100), "rwin": _D.repeat_window, "rounds": 1},
    "strict": {"split": _D.split_jump, "dup": _D.duplicate_distance, "soft": 50, "clip": 7, "blown": 35, "blink": 50,
               "rdist": 12, "ssim": 58, "rwin": _D.repeat_window, "rounds": 2},
}
PEOPLE_MEMORY_KEY = "ai/people_across_folders"       # whether named people are recognised in other folders (on unless switched off)
REVIEW_KEYS = ("filter", "sort", "restored", "sel", "applied")      # what a kept review holds, besides the scroll position
SENS_TEXT = {
    "careful": "Flags only the clearest problems. Fewer frames are flagged, so fewer good ones get caught by mistake.",
    "balanced": "The settings measured on two reviewed albums. Some frames you would have kept still get flagged, which is why nothing is ever hidden.",
    "strict": "Flags borderline frames too. Expect to restore a few.",
}
REASONS = {
    "native_reject": ("Other rejects", "#e0614f", True),
    "native_quality": ("Low quality", "#d9b650", True),
    "native_exposure": ("Exposure", "#e08a4a", True),
    "native_blank": ("Blank frame", "#e0614f", True),
    "native_burst": ("Better burst shot", "#6fb1d8", True),
    "native_scene": ("Better scene shot", "#c79bea", True),
    "native_bracket": ("Other bracket exposure", "#6fb1d8", True),
    "native_review": ("Needs review", "#d9b650", False),
    "blink": ("Eyes closed", "#c79bea", True),
    "soft": ("Soft", "#d9b650", True),
    "clipped": ("Clipped", "#e08a4a", True),
    "blown_out": ("Blown out", "#e0614f", True),
    "duplicate": ("Near-duplicate", "#6fb1d8", False),
}
REJECTS = tuple(key for key, (_, _, reject) in REASONS.items() if reject)
APPLIABLE = REJECTS + ("duplicate",)      # what the Apply page can act on: the problems, and the near-duplicates (off until chosen, they are only suggestions)
GROUP_WHY = {"blink": "A blink on the main face", "soft": "Much softer than the best frame of the stack",
             "native_quality": "Below the quality floor set for this analysis",
             "native_exposure": "Black, blown-out, washed-out or unusable shadows",
             "native_blank": "A featureless or blank frame",
             "native_burst": "A higher-ranked shot was kept from the same burst",
             "native_scene": "A higher-ranked shot or burst was kept from the same scene",
             "native_bracket": "A better-exposed frame was kept from the bracket",
             "native_reject": "The culler marked these frames as Reject. Your manual choices are protected.",
             "native_review": "The culler asks you to review these frames. They are never applied as Rejects.",
             "clipped": "Many more clipped pixels than its stack-mates", "blown_out": "Mostly pure white or black",
             "duplicate": "Almost identical to a better frame in its stack. Only a suggestion, so it is off until you turn it on"}
# What --mock flags (the mockup's names); other folders are flagged by a hash of the name.
_MOCK_FLAGS = {"DSC_4207": "clipped", "DSC_4210": "soft", "DSC_4219": "blown_out", "DSC_4226": "blink", "DSC_4236": "duplicate"}
_STACK_SIZES = (1, 2, 3, 2, 2, 2)
# The help lines say what the number means in plain words. The picture-hash distances (split, dup, rdist) are stored as how many of
# the 64 bits of two pictures' hashes differ, and shown as a percentage of 64: "how different", 0% the same picture, 100% nothing alike.
_HASH_KEYS = ("split", "dup", "rdist")
TUNES = (("split", "Stack split", "How different two shots in a row must look before a new stack starts. 0% is the same picture and 100% nothing alike. Lower makes more, smaller stacks.", 8, 32),
         ("dup", "Near-duplicate distance", "Shots in a stack that differ by this much or less are suggested as duplicates. Lower means only almost identical shots count.", 2, 16),
         ("soft", "Soft below", "Flag a shot as blurry when it is less than this sharp compared with the sharpest shot in its stack. 50% means half as sharp.", 20, 70),
         ("clip", "Clipped above", "Flag a shot when more than this percentage of its pixels are pure white or pure black, and it has far more of them than the cleanest shot in its stack.", 5, 30),
         ("blown", "Blown out from", "A shot with at least this percentage of pure white or pure black pixels counts as blown out. A stack where every shot is blown out gets no pick.", 25, 70),
         ("blink", "Eyes closed from", "Flag a shot when someone's eyes look at least this closed. 0% is wide open and 100% fully shut. Lower also catches half blinks.", 40, 90),
         ("rdist", "Repeat distance", "Catches a shot you took again later of the same scene, however much time passed. Shots that differ by this much or less count as repeats. Off turns the check off.", 0, 24),
         ("ssim", "Same-framing match", "Also counts a shot as a repeat when its layout matches an earlier shot at least this closely, even if the camera moved slightly. 100% is a perfect match.", 40, 95),
         ("rwin", "Compare with the last", "How many of the shots taken just before it each shot is checked against for repeats. More reaches further back but takes longer.", 2, 30),
         ("rounds", "Repeat passes", "How many times the repeat check runs. A second pass can find repeats that only show once the first pass has set some shots aside.", 1, 3))
STAGES = ("Reading capture times and brackets", "Reading previews", "Checking for closed eyes", "Deciding")


def _fmt(key: str, v: int) -> str:
    """A slider's value with its unit, short enough for the value column beside the slider."""
    if key in ("soft", "clip", "blown", "ssim", "blink"):
        return f"{v}%"
    if key == "rdist" and v == 0:
        return "Off"
    if key in _HASH_KEYS:
        return f"{round(v * 100 / 64)}%"
    if key == "rwin":
        return f"{v} shots"
    if key == "rounds":
        return "1 pass" if v == 1 else f"{v} passes"
    return str(v)


class CullModel(QObject):
    changed = Signal()
    reviewRowsAboutToChange = Signal()
    reviewRowsChanged = Signal()
    applyingChanged = Signal()
    gridChanged = Signal()
    runFinished = Signal()              # a real analysis has written its report: the inspector's AI tab reads it again
    _savedLoaded = Signal(int, object, str)
    _timesLoaded = Signal(int, object)
    _dataDeleted = Signal(int, str)
    _nativeLoaded = Signal(int, object, str)    # token, (saved profile, engine defaults) or None, error: sent from the loading thread
    _nativeValidated = Signal(int, object, str)
    _reviewLoaded = Signal(int, str, object)      # token, the saved report's identity, the review kept for it (or None): from the loading thread
    _reviewIdentified = Signal(int, str)          # token, the identity of the report a run has just written
    _peopleMemoryRead = Signal(int, object)       # token, the names remembered across folders: from the reading thread
    _peopleMemoryForgot = Signal(bool)
    nativeSettingsSaved = Signal()

    def __init__(self, photos, memory: bool = False, parent: QObject | None = None, ai: AiCenterBackend | None = None, toasts=None, files=None) -> None:
        super().__init__(parent)
        self._photos = photos
        self._memory = memory
        self._toasts = toasts
        self._files = files                       # file_actions.FileActions: "move them to the recycle bin"
        self._real = False                        # the results on screen are the cascade's own (a run, or a report saved with the folder), not the script's
        self._outcomes: dict = {}
        self._picks: set[str] = set()
        self._t0 = 0.0
        self._token = 0
        self._run_token = -1                      # the value of `_token` when the analysis now running (or last run) was started
        self._run_notes: list[str] = []           # what the last run skipped and why, shown above the results
        self._extra_notes: dict[str, str] = {}    # "search" / "people": why the background index did not run or could not finish
        self._testing_before_run = False          # Start was pressed and waits for the unasked runtime test
        self._run_device = ""                     # where the rankers really ran ("the graphics card", "the CPU"), as the worker reported it
        self._face_wanted = False                 # the People pass waits for both the cull and the search index of this run
        self._extras_token = -1
        # Where the review was left (cull_review_store.py): kept per folder, for the report it was made on, and never for another one.
        self._review_id = ""                      # the identity of the report the shown results came from ("" until it is known: nothing is kept)
        self._review_pending = None               # (identity, kept review) read with a folder's saved results, until they are shown
        self._review_top = 0                      # the first stack in view in the review list, and a counter the list follows to scroll there
        self._review_top_rev = 0
        self._review_restoring = False
        self._review_seq = 0                      # the newest write asked for: an older one that reaches the disk later is dropped
        self._review_lock = threading.Lock()
        self._review_timer = QTimer(self)
        self._review_timer.setSingleShot(True)
        self._review_timer.setInterval(400)
        self._review_timer.timeout.connect(self._write_review)
        self._reviewLoaded.connect(self._review_arrived, Qt.ConnectionType.QueuedConnection)
        self._reviewIdentified.connect(self._review_identified, Qt.ConnectionType.QueuedConnection)
        self._people_memory = None                # the names remembered across folders, once read (None: not read)
        self._people_store_exists = False
        self._peopleMemoryRead.connect(self._people_memory_arrived, Qt.ConnectionType.QueuedConnection)
        self._peopleMemoryForgot.connect(self._people_memory_forgot, Qt.ConnectionType.QueuedConnection)
        self._native_load_failed = False          # the native defaults could not be read: not asked again on every redraw
        self._native_load = None                  # the read of the native defaults now running on its own thread (it starts the engine's Python)
        self._native_load_token = 0               # a result carrying an older token was overtaken or abandoned, and is dropped
        self._nativeLoaded.connect(self._native_arrived, Qt.ConnectionType.QueuedConnection)
        self._native_save = None
        self._native_save_token = 0
        self._native_validated_text = None
        self._native_after_save = ""
        self._nativeValidated.connect(self._native_saved, Qt.ConnectionType.QueuedConnection)
        self._flag_map: dict[str, str] = {}
        self._flags_rev = 0
        self._grid_sig = None
        self._grid_rev = 0
        self._run = None
        self._apply_job = None
        self._apply_timer = QTimer(self)
        self._apply_timer.setSingleShot(True)
        self._apply_timer.timeout.connect(self._apply_next)
        self._settings = None if memory else user_settings()
        from .cull_native import enabled
        self._native = not memory and enabled(self._settings)
        self._native_progress = ("Starting analysis", 0, 0)
        self._native_error = ""
        self._native_controls = None
        cpu = False if memory else bool(self._settings.value(CPU_KEY, False, type=bool))
        self._s = self._defaults(cpu)
        sens = "balanced" if memory else str(self._settings.value(SENS_KEY, "balanced", str))
        if sens in PRESETS:
            self._s.update(sens=sens, vals=dict(PRESETS[sens]))
        self._ai = None if memory else (ai or AiCenterBackend(parent=self))     # what is really installed; None means the mockup's scripted AI Center
        self._ai_state: dict | None = None
        if self._ai is not None:                  # until the first look at the machine nothing is assumed (the scripted defaults say "installed")
            self._ai_state = self._ai.state()
            self._s.update(rt="checking", faceOk=False, gpu=False, vcOld=False, models={"quality": False, "appeal": False})
        self._flags = {}
        self._stacks: list[list[dict]] = []
        self._review_rows = []
        self._times: dict[str, str] = {}
        self._times_started = False                  # a real folder's capture times are being read (or have been): once per set of stacks
        self._times_gen = 0
        self._timer = QTimer(self)
        self._timer.setInterval(120)
        self._timer.timeout.connect(self._tick)
        self._install = QTimer(self)
        self._install.setInterval(200)
        self._install.timeout.connect(self._install_tick)
        self._view: dict = {}
        self._rev = 0
        self._rebuild()
        if self._ai is not None:
            self._ai.changed.connect(self._on_ai)
            self._ai.refresh()
        if not memory:
            if self._native:
                from .cull_native import NativeCullRun
                self._run = NativeCullRun(self._settings, self)
                self._run.progress.connect(self._native_progress_changed)
            else:
                self._run = CullRun(self)
            self._run.stage.connect(self._run_stage)
            self._run.finished.connect(self._run_finished)
            self._run.failed.connect(self._run_failed)
            self._run.cancelled.connect(self._run_cancelled)
            self._savedLoaded.connect(self._saved_arrived)
            self._dataDeleted.connect(self._data_deleted)
            self._timesLoaded.connect(self._times_arrived)
            photos.folderChanged.connect(self._folder_changed)
        photos.countsChanged.connect(self._decisions_changed)

    def _on_ai(self) -> None:
        """What the machine really has changed (or an install moved on): the Cull window and the AI Center follow."""
        a = self._ai.state()
        self._ai_state = a
        m = a["models"]
        installed = lambda key: key not in m or m[key]["state"] == "ready"      # a model the look did not report is not called missing
        self._set(rt=a["rt"], rtp=a["pct"] / 100, vcOld=a["vcOld"], gpu=a["gpuUsable"], faceOk=m["face"]["state"] == "ready",
                  searchOk=installed("search"), peopleOk=installed("people"),
                  models={"quality": m["quality"]["state"] == "ready", "appeal": m["appeal"]["state"] == "ready"})
        if a["gpuUsable"] and not self._s["rankTouched"] and not self._s["rank"]:
            self._set(rank=True)                        # a graphics card was found: ranking is cheap, so it starts on (until the person has chosen)

    @staticmethod
    def _defaults(cpu: bool = False) -> dict:
        return {"window": "", "page": "prep", "sens": "balanced", "vals": dict(PRESETS["balanced"]), "tune": False, "eyes": True, "semantic": True, "rank": False, "rankTouched": False,
                "cpuAsk": False, "cpuDefault": cpu, "rt": "ready", "rtp": 0.0, "vcOld": False, "gpu": False, "faceOk": True, "searchOk": True, "peopleOk": True, "models": {"quality": True, "appeal": False},
                "stage": 0, "p": 0.0, "running": False, "done": False, "hidden": False, "ranked": False, "filter": "all", "sort": "stack", "sel": "", "restored": {},
                "act": "reject", "inc": {**{r: True for r in REJECTS}, "duplicate": False}, "applied": None, "runs": True, "back": False, "eyesRan": False,
                "adv": cascade_controls.defaults(), "advOpen": False}

    # -- helpers -----------------------------------------------------------------------------------------------------------------
    @property
    def _flags(self) -> dict[str, str]:
        return self._flag_map

    @_flags.setter
    def _flags(self, value: dict[str, str]) -> None:
        self._flag_map = value
        self._flag_decided = set()                # flagged frames decided since (see _decisions_changed)
        self._flags_rev += 1                      # the grid redraws its flags only when this (or what was restored) changes

    def _row_of(self, path: str) -> dict | None:
        """The photo's row, without copying the folder: among the shown photos first, else anywhere in the folder."""
        index = self._photos.row_for_path(path)
        if index >= 0:
            return self._photos.row_at(index)
        return next((r for r in self._photos.all_rows() if r["path"] == path), None)

    def _decisions_changed(self) -> None:
        """A decision was made in the grid: a flagged frame that is now decided loses its flag there. One that was decided and is then
        undecided again (un-rejected, cleared, undone) was looked at and kept: it is restored, so it is not dimmed and flagged again."""
        if self._flag_map and self._s["done"]:
            decided = getattr(self, "_flag_decided", set())
            restored = dict(self._s["restored"])
            for path in self._flag_map:
                if restored.get(path):
                    continue
                row = self._row_of(path)
                if row is None:
                    continue
                if row["decision"]:
                    decided.add(path)
                elif path in decided:
                    decided.discard(path)
                    restored[path] = True
            self._flag_decided = decided
            if restored != self._s["restored"]:
                self._set(restored=restored)
            self._grid_rev += 1
            self.gridChanged.emit()

    def _rows(self) -> list[dict]:
        return self._photos.collect()

    def _frame_time(self, path: str) -> str:
        """When a frame was taken, "HH:MM": the sample page's invented times, or (for a real folder) the capture times read from the files
        on a worker thread, which the page picks up when they have arrived (blank until then)."""
        if self._memory:
            if not self._times:
                for i in range(self._photos.shown):
                    d = self._photos.get(i)
                    self._times[d["path"]] = str(d.get("capture", {}).get("captured", ""))[11:]
            return self._times.get(path, "")
        if not self._times_started:
            self._times_started = True
            self._times_gen += 1
            generation, paths = self._times_gen, [r["path"] for r in self._rows()]

            def work() -> None:
                from ..metadata import load_capture_metadata

                found: dict[str, str] = {}
                for p in paths:
                    try:
                        found[p] = load_capture_metadata(p).captured_at[11:]
                    except Exception:
                        found[p] = ""
                self._timesLoaded.emit(generation, found)

            threading.Thread(target=work, name="qml-cull-times", daemon=True).start()
        return self._times.get(path, "")

    def _times_arrived(self, generation: int, found: dict) -> None:
        if generation == self._times_gen:
            self._times = found
            self._rebuild()

    def _build_stacks(self) -> None:
        rows = self._rows()
        self._times = {}
        self._times_started = False
        stacks, i, n = [], 0, 0
        while i < len(rows):
            size = _STACK_SIZES[n % len(_STACK_SIZES)]
            stacks.append(rows[i:i + size])
            i += size
            n += 1
        self._stacks = stacks

    def _assign_flags(self) -> None:
        s = self._s
        out: dict[str, str] = {}
        for r in self._rows():
            if r["decision"] == "win":                  # frames you marked as winners are never flagged
                continue
            reason = _MOCK_FLAGS.get(r["name"]) if self._memory else None
            if not self._memory:
                h = zlib.crc32(r["name"].encode("utf-8", "replace")) % 14
                reason = ("soft", "clipped", "blown_out", "blink", "duplicate")[h] if h < 5 else None
            if reason == "blink" and not s["eyesRan"]:
                reason = None
            if reason:
                out[r["path"]] = reason
        self._flags = out

    def _eta_text(self, s: dict, secs: int) -> str:
        if not self._real:
            return f"about {max(1, round((4 - s['stage'] - s['p']) * secs / 4))} s left"
        done = (s["stage"] + s["p"]) / 4
        if done < 0.05:
            return "working out the time left"
        left = (time.monotonic() - self._t0) * (1 - done) / done
        return f"about {int(left // 60)} min {int(left % 60):02d} s left" if left >= 90 else f"about {max(1, round(left))} s left"

    def _active_flags(self) -> list[tuple[dict, str]]:
        s = self._s
        by_path = {r["path"]: r for r in self._rows()}
        return [(by_path[p], r) for p, r in self._flags.items() if p in by_path and not s["restored"].get(p)]

    def _apply_ids(self) -> list[str]:
        protected = set(self._protected_paths())
        return [r["path"] for r, reason in self._active_flags() if reason in APPLIABLE and self._s["inc"].get(reason) and r["path"] not in protected]

    def flagFor(self, path: str) -> dict:
        reason = self._flags.get(path)
        if not self._s["done"] or not reason or self._s["restored"].get(path):
            return {}
        label, color, _rej = REASONS[reason]
        return {"label": label, "color": color}

    def flagInfo(self, path: str) -> dict:
        """The reason this frame is flagged for (label, colour) while the flag stands, else nothing."""
        reason = self._flags.get(path)
        if not self._s["done"] or not reason or self._s["restored"].get(path):
            return {}
        row = self._row_of(path)
        if row is None or row["decision"]:
            return {}
        return {"label": REASONS[reason][0], "color": REASONS[reason][1]}

    @Slot(str, bool)
    def restorePath(self, path: str, on: bool) -> None:
        if self._flags.get(path):
            r = dict(self._s["restored"])
            r[path] = on
            self._set(restored=r)

    @Slot(str)
    def reviewFrame(self, path: str) -> None:
        self._set(window="cull", hidden=False, page="rev", sel=path, filter="all")

    @Slot(str, result="QVariantMap")
    def gridFlag(self, path: str) -> dict:
        """What the grid draws on a flagged frame: its reason and colour (nothing for a frame that was decided, restored or not flagged)."""
        # Asked once per visible cell each time the flags change, so it must not walk the folder: the flag is looked up first (most
        # frames have none), and the row comes from the model's own path index.
        if not self._flag_map.get(path) or not self._s["done"] or self._s["restored"].get(path):
            return {}
        row = self._row_of(path)
        if row is None or row["decision"]:
            return {}
        return self.flagFor(path)

    def _reason_text(self, path: str, reason: str) -> dict:
        if self._real:
            o = self._outcomes.get(path)
            rows = [("Stack", f"{o.stack_size} frame{'s' if o.stack_size != 1 else ''}"), ("Place in its stack", str(o.stack_rank))] if o else []
            return {"why": o.summary if o else "", "rows": [{"k": k, "v": x} for k, x in rows]}
        v = self._s["vals"]
        why = {"blink": f"Eyes closed on the main face. Its blink score is 0.82 and frames are flagged from {v['blink'] / 100:.2f}. Dimmed, not removed.",
               "soft": f"Centre sharpness is 31% of the sharpest frame in its stack; frames are flagged below {v['soft']}%. Dimmed, not removed.",
               "clipped": f"14% of its pixels are clipped, against 4% in the cleanest frame of its stack. Flagged above twice that and above {v['clip']}%.",
               "blown_out": f"47% of its pixels are at maximum. From {v['blown']}% a frame counts as blown out.",
               "duplicate": f"Near-identical to its neighbor: only 9% different (suggested from {_fmt('dup', v['dup'])} or less). The other frame is the more evenly exposed. This is a suggestion, not a rejection."}[reason]
        rows = {"blink": [("Blink score", "0.82"), ("Flagged from", f"{v['blink'] / 100:.2f}")], "soft": [("Sharpness vs best", "31%"), ("Flagged below", f"{v['soft']}%")],
                "clipped": [("Clipped pixels", "14%"), ("Cleanest in stack", "4%")], "blown_out": [("Pixels at maximum", "47%"), ("Blown out from", f"{v['blown']}%")],
                "duplicate": [("How different", "9%"), ("Suggested from", _fmt("dup", v["dup"]))]}[reason]
        return {"why": why, "rows": [{"k": k, "v": x} for k, x in rows]}

    def _score_view(self, path: str) -> dict:
        """The selected frame's recorded scores for the detail card: what the report (or the run that just ended) really holds, each with
        its scale; a value that was not kept reads "not recorded". The scripted sample has no recorded scores and shows none."""
        outcome = self._outcomes.get(path) if self._real else None
        details = getattr(outcome, "details", None)
        if not details:
            return {"scores": [], "stage": "", "device": ""}
        return {"scores": details["rows"], "stage": details["stage"], "device": details["device"]}

    # -- the view the QML draws --------------------------------------------------------------------------------------------------
    def _rebuild(self) -> None:
        s = self._s
        rows = self._rows()
        n = len(rows)
        flagged = self._active_flags()
        cnt = lambda r: sum(1 for _row, x in flagged if x == r)
        apply_ids = self._apply_ids()
        rt_ready = s["rt"] == "ready"
        eyes_on = rt_ready and s["faceOk"] and s["eyes"]
        rank_has = s["models"]["quality"] and s["models"]["appeal"]
        rank_possible = self._ai_state is None or self._ai_state.get("torchSupported", True) is not False   # no PyTorch on Intel Macs
        secs = max(2, round(n * 0.25))
        v = s["vals"]
        page = s["page"]
        idx = {"prep": 0, "run": 1, "rev": 2, "apply": 3, "done": 3}[page]
        folder = self._photos.folderName or "this folder"
        steps = [("Prepare", "Cleanup and eyes check" if (s["running"] or s["done"]) and eyes_on else ("Cleanup only" if s["running"] or s["done"] else "Choose what runs")),
                 ("Analyze", "Running…" if s["running"] else ("Finished" if s["done"] else "Not started")),
                 ("Review", f"{len(flagged)} flagged" if s["done"] else "After the analysis"),
                 ("Apply", f"{len(s['applied']['ids'])} applied" if s["applied"] else "Your decision")]
        titles = {"prep": ("Cull this folder", f"{n} photos in {folder}. Finds the frames nobody would keep, groups near-identical shots into stacks, and tells you why. You make every choice."),
                  "run": ("Analyzing…", "Reading previews only. Your photos are not changed."),
                  "rev": ("What it found", "Flagged frames are dimmed in the grid, never hidden or removed. Pick a frame to see why, and restore any you want to keep."),
                  "apply": ("Apply the flags", "Nothing has changed yet. Choose what should happen to the frames below."), "done": ("Applied", "")}
        rank_desc = ("Suggests the strongest one or two frames in each stack, using two AI models for quality and appeal. They are suggestions only: nothing is selected for you. "
                     if rank_has else "Suggests the strongest frames in each stack. The Appeal model is not installed yet. ") + \
                    ("Graphics card found: about 1 second per frame." if s["gpu"] else "No usable graphics card, so it is slow: 7 seconds to over a minute per frame.")
        if not rank_possible:
            rank_desc = "Ranking needs PyTorch, which has no build for Intel Macs, so it is not available on this Mac. The cleanup and stacks work."
        rt_desc = {"ready": "Finds the faces in each frame and checks whether anyone has their eyes closed, with a face model that runs on this PC, about 40 ms per frame. Cheap, so it runs whenever the AI runtime is set up.",
                   "missing": "Needs the AI runtime, a one-time download. The cleanup works without it.", "installing": "Setting up the AI runtime…",
                   "error": "The AI runtime could not be set up.", "checking": "Looking at what is installed…"}[s["rt"]]
        if rt_ready and not s["faceOk"]:
            rt_desc = "The face model is not installed yet (about 4 MB). Install it in the AI Center and the eyes check runs."
        if self._ai_state is not None and self._ai_state.get("removing"):
            rt_desc = "The AI runtime is being removed…"
        rtp = round(s["rtp"] * 100)
        rt_step = (self._ai_state["step"] if self._ai_state is not None else
                   ("Downloading the Python runtime" if s["rtp"] < 0.3 else "Installing packages" if s["rtp"] < 0.75 else "Checking that it starts") + f" · {rtp}%")
        est = secs + (2 if eyes_on else 0) + (round(n * (0.8 if s["gpu"] else 7) * 0.4) if s["rank"] and (s["gpu"] or s["cpuDefault"]) and rank_has and rank_possible else 0)
        est_text = f"About {est} seconds for {n} photos" + (", eyes check included" if eyes_on else "") + ("" if s["rank"] else ". Ranking is off")
        stage_right = lambda i: "Done" if s["stage"] > i else (f"{round(s['p'] * n)} of {n}" if s["stage"] == i else ("Skipped" if i == 2 and not eyes_on else ""))
        stages = [{"label": lab, "right": stage_right(i), "state": "done" if s["stage"] > i else ("cur" if s["stage"] == i and s["running"] else ("skip" if i == 2 and not eyes_on else "")),
                   "pp": round(s["p"] * 100) if s["stage"] == i else 0} for i, lab in enumerate(STAGES)]
        run_pct = round(min(1.0, (s["stage"] + s["p"]) / 4) * 100)
        cur_stage = STAGES[min(3, s["stage"])]
        notes = []
        if not eyes_on:
            notes.append("The eyes-closed check is switched off for this run." if rt_ready and s["faceOk"] else
                         "The eyes-closed check was skipped: the face model is not installed. The cleanup runs without it." if rt_ready else
                         "The eyes-closed check was skipped: the AI runtime is not set up. The cleanup runs without it.")
        if not s["rank"]:
            notes.append("Ranking is off. Cleanup and stacks only.")
        if rt_ready and s["semantic"] and not s["searchOk"]:
            notes.append("Semantic search is skipped: the search model is not installed. The AI Center installs it.")
        if eyes_on and not s["peopleOk"]:
            notes.append("People will not be updated: the face recognizer is not installed. The AI Center installs it.")
        # review
        chips = [{"key": "all", "label": "All flags", "n": len(flagged), "color": "", "dot": False}]
        chips += [{"key": r, "label": REASONS[r][0], "n": cnt(r), "color": REASONS[r][1], "dot": True} for r in REASONS if cnt(r)]
        for c in chips:
            c["on"] = s["filter"] == c["key"]
        stacks_out = []
        if page in ("rev", "apply"):
            shown = 0
            for si, st in enumerate(self._stacks):
                have = [x for x in st if self._flags.get(x["path"]) and not s["restored"].get(x["path"])]
                if s["filter"] != "all" and not any(self._flags.get(x["path"]) == s["filter"] and not s["restored"].get(x["path"]) for x in st):
                    continue
                if len(self._stacks) > 40 and not have and s["filter"] == "all":
                    continue
                frames = []
                firsts = [x["path"] for x in st if not (self._flags.get(x["path"]) and not s["restored"].get(x["path"]))]
                for x in st:
                    reason = self._flags.get(x["path"])
                    on = bool(reason) and not s["restored"].get(x["path"])
                    frames.append({"path": x["path"], "name": x["name"], "flagged": on, "badge": REASONS[reason][0] if on else "", "color": REASONS[reason][1] if on else "",
                                   "restored": bool(reason) and not on,
                                   "rank": "1st choice" if ((x["path"] in self._picks and not on) if self._real else (s["ranked"] and len(st) > 1 and not on and bool(firsts) and x["path"] == firsts[0])) else ""})
                stacks_out.append({"title": f"Stack {si + 1}", "meta": f"{len(st)} {'frame' if len(st) == 1 else 'frames'}" + (f" · {self._frame_time(st[0]['path'])}" if self._frame_time(st[0]['path']) else ""), "frames": frames})
                shown += 1
            if s["sort"] == "reason":
                # Keep stack context, but put only matching flagged photos under
                # each reason heading; a mixed stack can appear in two sections.
                by_reason = []
                for reason in sorted(REASONS, key=lambda r: REASONS[r][0].lower()):
                    if s["filter"] not in ("all", reason):
                        continue
                    for stack in stacks_out:
                        frames = [f for f in stack["frames"] if f["flagged"] and self._flags.get(f["path"]) == reason]
                        if frames:
                            by_reason.append(dict(stack, title=REASONS[reason][0] + " · " + stack["title"], frames=frames))
                stacks_out = by_reason
        if stacks_out != self._review_rows:
            self.reviewRowsAboutToChange.emit()
            self._review_rows = stacks_out
            self.reviewRowsChanged.emit()
        det = {"has": False, "path": "", "flagged": False, "color": "", "name": "", "title": "", "why": "", "rows": [], "canRestore": False, "restoreLabel": "",
               "scores": [], "stage": "", "device": ""}
        sel = next((r for r in rows if r["path"] == s["sel"]), None)
        if sel is not None:
            reason = self._flags.get(sel["path"])
            on = bool(reason) and not s["restored"].get(sel["path"])
            si = next((i for i, st in enumerate(self._stacks) if any(x["path"] == sel["path"] for x in st)), 0)
            info = self._reason_text(sel["path"], reason) if reason else {"why": "", "rows": []}
            lab = REASONS[reason][0] if reason else ""
            det = {"has": True, "path": sel["path"], "flagged": on, "color": REASONS[reason][1] if on else "", "name": sel["name"],
                   "title": sel["name"] + " · " + (lab if on else ("Restored" if reason else "Looks fine")),
                   "why": info["why"] if on else ("You restored this frame. It is no longer flagged or dimmed." if reason else
                                                  (self._outcomes[sel["path"]].summary if self._real and sel["path"] in self._outcomes else "No rule flagged this frame.")
                                                  + (" It is the suggested first choice of its stack. Nothing is selected for you." if (sel["path"] in self._picks if self._real else s["ranked"]) else "")),
                   "rows": info["rows"] + [{"k": "Stack", "v": f"{si + 1} of {len(self._stacks)}"}, {"k": "Taken", "v": self._frame_time(sel["path"])}],
                   **self._score_view(sel["path"]),
                   "reason": reason or "", "canRestore": bool(reason), "restoreLabel": "Flag again" if s["restored"].get(sel["path"]) else ("Keep both" if reason == "duplicate" else "Restore")}
        groups = [{"key": r, "label": REASONS[r][0], "color": REASONS[r][1], "n": cnt(r), "why": GROUP_WHY[r], "on": bool(s["inc"].get(r)),
                   "thumbs": [row["path"] for row, x in flagged if x == r][:4]} for r in APPLIABLE if cnt(r)]
        applied = s["applied"]
        done_title = "Nothing was changed" if not applied else (f"{len(applied['ids'])} frames moved to the recycle bin" if applied["act"] == "bin" and self._real and self._files is not None else f"{len(applied['ids'])} frames marked as Rejects")
        binned = bool(applied) and applied["act"] == "bin" and self._real and self._files is not None
        done_body = ("They are in Safe Trash; Undo brings them back, or open File › Safe Trash later. Your winners were not touched." if binned else "They are marked red in the grid and listed under Rejected. Your winners were not touched."
                     + (" Moving files to the recycle bin is not connected yet, so they were rejected instead." if applied and applied["act"] == "bin" and not (self._real and self._files is not None) else ""))
        opts = [{"key": "reject", "label": "Mark them as Rejects", "desc": "Sets their decision to Reject. The files stay where they are, and Ctrl+Z undoes it.", "rec": True},
                {"key": "bin", "label": "Move them to the recycle bin", "desc": "Moves each file, with its paired RAW or JPG and sidecars, to Safe Trash. Undo brings them back during this session; File › Safe Trash restores them later." + ("" if self._real and self._files is not None else " (Not connected yet: they are marked as Rejects.)"), "rec": False},
                {"key": "none", "label": "Keep them as flags only", "desc": "Nothing changes on disk or in your decisions. They stay dimmed in the grid.", "rec": False}]
        for o in opts:
            o["on"] = s["act"] == o["key"]
        n_ap = len(apply_ids)
        self._view = {
            "native": self._native, "nativeError": self._native_error,
            "window": s["window"], "page": page, "title": titles[page][0], "sub": titles[page][1], "folder": folder,
            "steps": [{"n": i + 1, "label": lab, "sub": sub, "state": "done" if (page == "done" and i == 3) or i < idx else ("cur" if i == idx else "")} for i, (lab, sub) in enumerate(steps)],
            "centerDot": "ok" if rt_ready else ("bad" if s["rt"] == "error" else "warn"),
            "centerText": self._center_text(s["rt"]),
            "eyes": {"on": eyes_on, "desc": rt_desc},
            "semantic": {"on": s["semantic"] and rt_ready and s["searchOk"], "desc": (
                "Needs the AI runtime, a one-time download." if not rt_ready else
                "The search model is not installed yet (about 98 MB). Install it in the AI Center and the folder can be searched in plain words." if not s["searchOk"] else
                "Reads every photo once with a small image model on this PC, so you can search the folder in plain words afterwards "
                "(\"red lanterns\", \"a dog on a beach\"). It runs in the background after the cleanup and does not hold up the review.")},
            "rt": {"state": s["rt"], "pct": rtp, "step": rt_step,
                **self._rt_error()},
            "rank": {"on": s["rank"], "desc": rank_desc, "canSetup": not rank_has, "ask": s["cpuAsk"]},
            # A preset is "on" only while every slider still has its values: after a change the strictness is Custom.
            "sens": [{"key": k, "label": k.capitalize(), "on": s["sens"] == k and v == PRESETS[k]} for k in ("careful", "balanced", "strict")],
            "sensCustom": v != PRESETS[s["sens"]],
            "sensText": SENS_TEXT[s["sens"]] if v == PRESETS[s["sens"]] else f"Custom: your own thresholds, started from {s['sens'].capitalize()}. They are shown in Fine-tune.",
            "tuneOpen": s["tune"], "tuneLabel": "Hide fine-tuning" if s["tune"] else "Fine-tune",
            # "texts": the value as shown at every slider position, so a drag shows it before the value is set on release
            "tunes": [{"key": k, "label": lab, "help": h, "min": lo, "max": hi, "raw": v[k], "val": _fmt(k, v[k]), "texts": [_fmt(k, x) for x in range(lo, hi + 1)],
                       "def": _fmt(k, PRESETS["balanced"][k]), "isDefault": v[k] == PRESETS["balanced"][k]} for k, lab, h, lo, hi in TUNES],
            "advOpen": s["advOpen"], "advanced": cascade_controls.view(s["adv"]), "advChanged": s["adv"] != cascade_controls.defaults(),
            "reviewTop": self._review_top, "reviewTopRev": self._review_top_rev,
            "estimate": est_text, "stages": stages, "runLine": f"{cur_stage} · {round(s['p'] * n)} of {n}", "runPct": run_pct,
            "runEta": self._eta_text(s, secs), "notes": notes,
            "tiles": [{"n": n, "l": "Frames"}, {"n": len(self._stacks), "l": "Stacks"}, {"n": sum(cnt(r) for r in REJECTS), "l": "Flagged"}, {"n": cnt("duplicate"), "l": "Near-duplicates"},
                      self._people_tile()],
            "chips": chips, "stacks": stacks_out, "sort": s["sort"], "noRows": not stacks_out, "det": det,
            "revNote": self._review_footer(s), "runNotes": self._review_notes(s),
            "applyCount": n_ap, "opts": opts, "groups": groups,
            "applyLabel": (f"Move {n_ap} to the recycle bin" if s["act"] == "bin" and self._real and self._files is not None else f"Mark {n_ap} as Rejects") if s["act"] in ("reject", "bin") else "Keep as flags",
            "applyNote": "Nothing is deleted. You can undo this." if s["act"] != "none" else "Nothing will change.",
            "doneTitle": done_title, "doneBody": done_body, "canUndo": bool(applied and ("entry" not in applied or applied["entry"])),
            "mini": s["running"] and s["hidden"] and s["window"] == "", "miniLine": f"{cur_stage} · {round(s['p'] * n)} of {n}",
            "center": self._center(s, rt_ready, rtp, rt_step, flagged, applied) if self._ai_state is not None else {"rtDot": "ok" if rt_ready else ("bad" if s["rt"] == "error" else "warn"), "rtState": {"ready": "Installed", "missing": "Not set up", "installing": "Installing…", "error": "Needs attention", "checking": "Checking…"}[s["rt"]],
                       "rtInstalling": s["rt"] == "installing", "rtPct": rtp, "rtStep": rt_step, "rtRemoving": False, "rtRemoveShow": s["rt"] in ("ready", "error"),
                       "rtDesc": {"ready": "Python 3.13 with the packages the cull needs. It lives in Image Triage’s own folder and can be removed at any time.",
                                  "missing": "The cleanup works without it. The eyes-closed check and ranking need it: a one-time download of about a minute.", "installing": "Setting up…",
                                  "error": "It was installed but does not start on this PC."}[s["rt"]],
                       "rtBtn": "Cancel" if s["rt"] == "installing" else ("Set up AI" if s["rt"] == "missing" else "Repair"), "rtPrimary": s["rt"] == "missing", "rtBtnShow": True,
                       "gpuDot": "ok" if s["gpu"] else "warn", "gpuState": "Found" if s["gpu"] else "Not found",
                       "gpuDesc": "NVIDIA GeForce RTX 4070. Ranking takes about 1 second per frame." if s["gpu"] else "Ranking would run on the CPU: 7 seconds to over a minute per frame. The cleanup and the eyes check do not need a graphics card.",
                       "vcShow": s["vcOld"], "vcFound": "Visual C++ 14.36 (2023)", "vcNeeded": "14.40",
                       "models": (sample := [self._sample_model(k, name, on, desc) for k, name, on, desc in (
                           ("face", "Face model (eyes-closed check)", rt_ready, "MediaPipe face landmarks. Runs on the CPU."),
                           ("quality", "Quality ranker", s["models"]["quality"], "Scores technical quality. Downloaded on first use."),
                           ("appeal", "Appeal ranker", s["models"]["appeal"], "Scores how appealing a frame is. Downloaded on first use; best with a graphics card."))]),
                       "groups": self._model_groups(sample),
                       "cpu": s["cpuDefault"], "defSens": s["sens"], "runs": self._runs(flagged, applied) if s["runs"] else [], "noRuns": not s["runs"]},
        }
        if self._native:
            label, done, total = self._native_progress
            label = label[:1].upper() + label[1:]
            progress_line = f"{label} · {done} of {total}" if total else label
            percent = round(100 * done / total) if total else 0
            self._view.update(estimate="Uses the saved CLI-Culler profile. Timing depends on the runtime and the shoot.",
                              stages=[{"label": label, "right": f"{done} of {total}" if total else "Working…",
                                       "state": "cur" if s["running"] else "", "pp": percent}],
                              runLine=progress_line, miniLine=progress_line,
                              runPct=percent, runEta="Current stage", notes=[],
                              nativeSettings=self._native_settings_text())
            self._view["nativeError"] = self._native_error
            self._view["nativeGroups"] = self._native_controls.groups() if self._native_controls else []
            self._view["nativeReady"] = self._native_controls is not None
            self._view["nativeLoading"] = self._native_load is not None       # the engine is being asked for its defaults (off the UI thread)
            self._view["nativeSaving"] = self._native_save is not None
            self._view["nativeDirty"] = bool(self._native_controls and self._native_controls.dirty)
            self._view["nativeDevice"] = str(self._settings.value("ai/cli_culler_device", "auto")) if self._settings else "auto"
            if self._native_controls:
                controls = self._native_controls
                from .native_cull_controls import PRESETS as native_presets
                values = tuple(controls.value(k) for k in ("gates.clip_region_reject", "gates.blur_ratio", "blink_threshold"))
                self._view["nativePreset"] = next((list(native_presets).index(k) for k, v in native_presets.items() if values == v), -1)
                self._view["nativeFeatures"] = [
                    {"key": "cleanup", "title": "Cleanup and stacks", "description": "Groups captures into bursts, brackets and scenes, then checks exposure, clipping and sharpness. Your photos stay unchanged.", "icon": "stack", "on": True, "fixed": True},
                    {"key": "faces", "title": "Face and eyes-closed check", "description": "Finds prominent faces and checks closed eyes. The selected thresholds are available in Fine-tune.", "icon": "eye", "on": controls.value("models.faces"), "fixed": False},
                    {"key": "search", "title": "Semantic search", "description": "Makes this folder searchable in everyday words, such as ‘red lanterns’ or ‘a dog on a beach’.", "icon": "search", "on": controls.value("models.search"), "fixed": False},
                    {"key": "ranking", "title": "Ranking · optional", "description": "Compares frames using technical quality and appeal. Keep counts and quality thresholds stay at your saved values.", "icon": "bars", "on": controls.value("models.maniqa") or controls.value("models.appeal"), "fixed": False}]
            self._view["revNote"] = "The culler's decisions are suggestions. Review them before Apply." + (f" Ranking ran on {self._run_device}." if self._run_device and s["done"] else "")
        self._rev += 1
        self.changed.emit()
        # The grid asks every visible cell for its flag when this fires, so it fires only when a flag could have changed (not on each
        # progress step of a run).
        grid = (s["running"], s["done"], self._flags_rev, frozenset(p for p, on in s["restored"].items() if on))
        if grid != self._grid_sig:
            self._grid_sig = grid
            self._grid_rev += 1
            self.gridChanged.emit()

    def _review_notes(self, s: dict) -> list[str]:
        """What the review page says above the results: everything the run skipped or could not do, in the run's own words."""
        if not (s["done"] and self._real):
            return []
        notes: list[str] = []
        applied = s["applied"]
        if applied and applied.get("kept"):
            count = len(applied["ids"])
            what = "moved to the recycle bin" if applied["act"] == "bin" else "marked as Rejects"
            notes.append(f"You applied these results{' on ' + applied['when'] if applied.get('when') else ''}: {count} frame{'s' if count != 1 else ''} {what}. "
                         "This review is shown as you left it.")
        for note in [*self._run_notes, *self._extra_notes.values()]:
            if note and note not in notes:
                notes.append(note)
        return notes

    def _review_footer(self, s: dict) -> str:
        if s["ranked"]:
            return "Ranking suggestions are marked 1st choice. Nothing is selected for you." + (f" Ranking ran on {self._run_device}." if self._run_device and self._real else "")
        if self._real and any(note.startswith("Ranking skipped") for note in self._run_notes):
            return "Ranking did not run; the reason is above the results. These are the cleanup's results only."
        return "Cleanup only. Turn on ranking in Run again to get suggestions."

    def _people_tile(self) -> dict:
        """How many people the folder's face index holds, and how many faces they come from: the way to tell whether face detection did anything.
        Read from the same database the People page uses (the shared folder database); 0 when the folder has no face index yet."""
        folder = self._photos.folder_dir() if self._real else ""
        people = faces = 0
        if folder and self._s["done"]:
            try:
                import sqlite3

                from ..aiculler_workflow import aiculler_db_path, build_aiculler_workflow_paths
                from ..people_search import list_person_clusters

                db = aiculler_db_path(build_aiculler_workflow_paths(folder, resolve=False))
                stamp = (str(db), db.stat().st_mtime_ns) if db.exists() else None
                cached = getattr(self, "_people_cache", None)
                if stamp is not None and cached is not None and cached[0] == stamp:
                    people, faces = cached[1]
                elif stamp is not None:
                    connection = sqlite3.connect(str(db), timeout=2)
                    try:
                        clusters = list(list_person_clusters(connection))
                    finally:
                        connection.close()
                    people, faces = len(clusters), sum(c.face_count for c in clusters)
                    self._people_cache = (stamp, (people, faces))
            except Exception:
                people = faces = 0
        looking = getattr(self, "_face_task", None) is not None or getattr(self, "_semantic_task", None) is not None or (self._face_wanted and self._extras_token == self._token)
        return {"n": people, "l": "People" + (f" · {faces} faces" if faces else (" · looking…" if looking else (" · not updated" if self._extra_notes.get("people") else "")))}

    @staticmethod
    def _clip_files():
        """The search model's graph and tokenizer where the model store put them (the managed install), or (None, None) when it is not installed.
        (`default_aiculler_runtime` points at an older cache folder and cannot be used to find them.)"""
        try:
            from ..ai_model import resolve_aiculler_clip_model_installation

            folder = resolve_aiculler_clip_model_installation().install_dir
            graph, tokenizer = folder / "onnx" / "model.onnx", folder / "tokenizer.json"
            return (graph, tokenizer) if graph.exists() and tokenizer.exists() else (None, None)
        except Exception:
            return None, None

    def _semantic_finished(self, folder: str, token: int, indexed: int, ready_total: int) -> None:
        """The folder is indexed: the face pass reuses those embeddings (a cheap person pre-filter), then finds and clusters the faces."""
        if token != getattr(self, "_semantic_token", -1):
            return
        self._semantic_task = None
        self._maybe_start_face()

    def _maybe_start_face(self) -> None:
        """Start the People pass once the cull and the search index of this run have both ended. The cull finds the faces of every frame it
        keeps and the People pass reads them from the shared cache, so run one after the other they do not analyse the same photos twice
        (or save the cache over each other)."""
        if not self._face_wanted or self._extras_token != self._token:
            return
        if self._s["running"] or getattr(self, "_semantic_task", None) is not None:
            return
        self._face_wanted = False
        self._start_face(self._photos.folder_dir())

    def _people_note(self, text: str) -> None:
        self._extra_notes["people"] = "People were not updated: " + text
        self._rebuild()

    def _start_face(self, folder: str) -> None:
        try:
            from pathlib import Path

            from PySide6.QtCore import QThreadPool

            from ..aiculler_workflow import aiculler_db_path, build_aiculler_workflow_paths
            from ..face_index import FaceFolderIndexTask
            from ..face_stack import face_cache_path

            paths = build_aiculler_workflow_paths(folder, resolve=False)
            db = aiculler_db_path(paths)
            text_model, tokenizer = self._clip_files()
            if text_model is None:
                self._people_note("finding people uses the search model, which is not installed. Install it in the AI Center.")
                return
            if not db.exists():
                self._people_note("this folder has no search index yet. Run the analysis with Semantic search switched on.")
                return
            from ..cascade.launch import face_recognizer_missing

            missing = face_recognizer_missing()         # never downloaded from inside a run (166 MB, and nobody was asked)
            if missing:
                self._people_note(missing)
                return
            previous = getattr(self, "_face_task", None)
            if previous is not None:
                previous.cancel()
            self._face_token = getattr(self, "_face_token", 0) + 1
            task = FaceFolderIndexTask(
                folder=folder, token=self._face_token, db_path=db, clip_text_model=text_model, clip_tokenizer=tokenizer,
                clip_fallback_text_model=None, device="auto", face_cache_path=face_cache_path(paths.artifacts_dir),
            )
            task.signals.finished.connect(self._face_finished)
            task.signals.failed.connect(self._face_failed)
            self._face_task = task
            if getattr(self, "_face_pool", None) is None:
                self._face_pool = QThreadPool()
                self._face_pool.setMaxThreadCount(1)
            self._face_pool.start(task)
            self._rebuild()                         # the People tile says it is looking
        except Exception as error:
            self._face_task = None
            self._people_note(f"the face index could not start ({error}).")

    def _face_finished(self, folder: str, token: int, faces_indexed: int, people_count: int) -> None:
        if token != getattr(self, "_face_token", -1):
            return
        self._face_task = None
        self._people_cache = None
        self._rebuild()                             # the People tile now counts them

    def _semantic_failed(self, folder: str, token: int, message: str) -> None:
        if token != getattr(self, "_semantic_token", -1):
            return                                  # an index that was replaced by a newer one
        self._semantic_task = None
        self._extra_notes["search"] = f"Semantic search could not finish: {message}"
        if self._face_wanted and self._extras_token == self._token:
            self._face_wanted = False
            self._extra_notes["people"] = "People were not updated: the search index they are found with could not be built."
        self._rebuild()

    def _face_failed(self, folder: str, token: int, message: str) -> None:
        if token != getattr(self, "_face_token", -1):
            return
        self._face_task = None
        self._people_note(message)

    def _rt_error(self) -> dict:
        """Show the actual failure; registry age alone cannot identify its cause."""
        a = self._ai_state
        if a is None:
            return {"errVc": True, "errTitle": "Windows needs a newer Visual C++ runtime",
                    "errBody": "The AI runtime could not start. This PC has Visual C++ 14.36 (2023); it needs 14.40 or newer. Install the latest x64 Redistributable, then check again."}
        from ..ai_platform import looks_like_dll_failure

        dll_failure = looks_like_dll_failure(a["error"])
        return {"errVc": dll_failure,
                "errTitle": "A Windows library failed to load" if dll_failure else "The AI runtime could not start",
                "errBody": a["error"] or "It was installed but does not start on this PC. Repair reinstalls it; the AI Center shows what failed."}

    def _center_text(self, rt: str) -> str:
        """The Cull window's word for the AI runtime. "Ready" is only said of a runtime that was run: files on disk are "installed"."""
        a = self._ai_state
        if a is not None and a.get("removing"):
            return "Removing…"
        if a is not None and rt == "ready":
            probe = a.get("probe")
            if a.get("probing"):
                return "Testing…"
            if probe is None:
                return "Installed, not tested" if a.get("canTest") else "Ready"     # nothing here can run it: the earlier wording
            if not probe.get("ok"):
                return "Needs attention"
            return "Ready" if probe.get("honoured") else "Ready on the CPU only"
        return {"ready": "Ready", "missing": "Not set up", "installing": "Installing…", "error": "Needs attention", "checking": "Checking…"}[rt]

    @staticmethod
    def _probe_reason(probe: dict) -> str:
        """Why a test failed, in the runtime's own words (its message, then the detail it gave)."""
        parts = [str(probe.get("message") or "").strip(), str(probe.get("detail") or "").strip()]
        return " ".join(part for part in parts if part) or "It gave no reason."

    def _center(self, s: dict, rt_ready: bool, rtp: int, rt_step: str, flagged, applied) -> dict:
        """The AI Center for this PC: every state, size and sentence comes from `ai_center.AiCenterBackend.state()`."""
        a = self._ai_state
        rt = a["rt"]
        gpu_s = round(MANIQA.seconds_per_frame_gpu + QREALIGN.seconds_per_frame_gpu)
        probe, probing, can_test = a.get("probe"), bool(a.get("probing")), bool(a.get("canTest"))
        cpu_line = (f"Ranking would run on the CPU: {CPU_SECONDS_PER_FRAME_FAST} seconds to over a minute per frame. "
                    "The cleanup and the eyes check do not need a graphics card.")
        gpu_state = "Found" if a["gpuFound"] else "Not found"
        if probe is not None and probe.get("ok") and not probe.get("honoured"):
            # Asked for, and really tried: never shown as usable, and never quietly swapped for the CPU.
            gpu_desc = (f"{a['gpuName'] or 'The graphics card'} cannot be used by the AI runtime: {self._probe_reason(probe)} "
                        f"The test then ran on the CPU. {cpu_line}")
            gpu_tone, gpu_state = "warn", "Not usable"
        elif a["gpuUsable"]:
            gpu_desc = f"{a['gpuName']}. Ranking takes about {gpu_s} second{'s' if gpu_s != 1 else ''} per frame."
            gpu_tone = "ok"
            if probe is not None and probe.get("ok") and str(probe.get("device", "")).startswith("cuda"):
                gpu_desc += f" Tested: the AI runtime ran a computation on {probe.get('deviceName') or 'it'}."
                gpu_state = "Working"
            elif rt == "ready" and can_test:
                gpu_desc += " The graphics card build is installed but has not been tested: Test runtime checks that it can really use this card."
                gpu_state = "Found, not tested"
        elif a["gpuFound"] and a["variant"] == "cpu":
            gpu_desc = f"{a['gpuName']} was found, but the installed AI runtime is the CPU build, so ranking runs on the CPU. Repair the runtime to add the graphics card build."
            gpu_tone = "warn"
        elif a["gpuFound"]:
            gpu_desc = f"{a['gpuName']}. Set up AI installs the build that uses it, and ranking takes about {gpu_s} second{'s' if gpu_s != 1 else ''} per frame."
            gpu_tone = "ok"
        else:
            gpu_desc = cpu_line
            gpu_tone = "warn"
        python = a["python"]
        rt_desc = {"ready": f"Python {python} with the packages the cull needs. It lives in Image Triage’s own folder and can be removed at any time.",
                   "missing": "The cleanup works without it. The eyes-closed check and ranking need it: a one-time download that Set up AI shows the size of first.",
                   "installing": "Setting up. If you cancel, the next setup downloads it again from the start.",
                   "error": a["error"] or "It was installed but does not start on this PC.",
                   "checking": "Looking at what is installed…"}[rt]
        rt_state = {"ready": "Installed", "missing": "Not set up", "installing": "Installing…", "error": "Needs attention", "checking": "Checking…"}[rt]
        rt_dot = {"ready": "ok", "error": "bad"}.get(rt, "warn")
        if rt == "ready" and probing:
            rt_state, rt_dot = "Testing…", "warn"
            rt_desc = "Starting the AI runtime and running a small computation on the device ranking would use. This can take a minute the first time."
        elif rt == "ready" and probe is not None:
            torch = f"PyTorch {probe['torch']}" if probe.get("torch") else "PyTorch"
            if not probe.get("ok"):
                rt_state, rt_dot = "Test failed", "bad"
                rt_desc = f"Tested: the AI runtime did not work. {self._probe_reason(probe)}"
            elif probe.get("honoured"):
                on_card = str(probe.get("device", "")).startswith("cuda")
                where = f"the graphics card ({probe['deviceName']})" if on_card and probe.get("deviceName") else ("the graphics card" if on_card else "the CPU")
                rt_state = "Working"
                rt_desc = f"Tested: it started, and {torch} ran a computation on {where}. " + rt_desc
            else:
                rt_state, rt_dot = "Working on the CPU only", "warn"
                rt_desc = (f"Tested: the graphics card was requested but could not be used, so {torch} ran on the CPU instead. "
                           f"{self._probe_reason(probe)}")
        elif rt == "ready" and can_test:
            rt_state = "Installed, not tested"
            rt_desc += " Its files are in place, but it has not been run in this session: Test runtime starts it and reports the device it really uses."
        removing = bool(a.get("removing"))
        if removing:
            rt_state, rt_dot = "Removing…", "warn"
            rt_desc = "Deleting the AI runtime from this PC. The models you installed are kept."
        elif rt == "missing" and a.get("removed"):
            freed = int(a["removed"].get("freed", 0) or 0)
            rt_desc = (f"Removed{': ' + format_mb(max(1, round(freed / 1e6))) + ' freed' if freed else ''}. The models you installed are still on this PC. " + rt_desc)
        models = []
        for key, name, desc in (
                ("face", "Face model (eyes-closed check)", "MediaPipe face landmarks. Runs on the CPU."),
                ("quality", "Quality ranker", "Scores technical quality (MANIQA)."),
                ("appeal", "Appeal ranker", "Scores how appealing a frame is (Q-ReAlign). Best with a graphics card."),
                ("search", "Search model (semantic search)", "Reads each photo once so the folder can be searched in plain words (TinyCLIP). People uses it too."),
                ("people", "Face recognizer (People)", "Groups the faces found in a folder into people (AdaFace). Runs on the CPU."),
                ("denoise", "AI Denoise", "Detail > Denoise: removes noise from the raw sensor data (RawNIND). Runs on the CPU."),
                ("superres", "Super Resolution", "Detail > Super Resolution: doubles the size of a developed photo (Real-ESRGAN x2 and x4)."),
                ("birefnet", "Subject masks", "Select Subject and Background, and the edges of People masks (BiRefNet)."),
                ("sam", "Click select", "Selects the object you click, and splits People masks into persons (SAM 2.1)."),
                ("depth", "Depth", "Depth for Lens Blur and depth masks (Depth Anything V2)."),
                ("oneformer", "Scene regions", "Sky, landscape and people regions (OneFormer).")):
            m = a["models"].get(key)
            if m is None:
                continue
            if key in TORCH_MODELS[2:] and a.get("torchSupported", True) is False:
                continue                            # an Intel Mac: no PyTorch, so these could be installed but never run
            size = format_mb(m["mb"]) if m["mb"] else ""
            ready = m["state"] == "ready"
            queued = bool(m.get("queued"))
            if m["busy"]:
                state, tone = m["verb"] + "…", "warn"
            elif queued:
                state, tone = "Waiting", "warn"
            elif m["error"]:
                state, tone = "Failed", "bad"
            else:
                state, tone = STATE_WORDS.get(m["state"], "Not installed"), "ok" if ready else ("warn" if m["state"] == "missing" else "bad")
            # Denoise and Super Resolution download from Image Triage's own release (editor_models.DOWNLOAD_BASE) like the others.
            text = desc + (f" {size}." if size and key == "face" else (f" {size}, downloaded when you install it." if size else ""))
            if m["error"]:
                text = m["error"]
            elif not ready and m["state"] not in ("missing",) and m["problem"]:
                text = m["problem"] + " Repair downloads it again."
            elif key == "face" and rt != "ready" and ready:
                text += " It runs once the AI runtime is set up."
            if queued:
                text += " Starts when the one before it is done."
            if m.get("kept") and not ready and not m["busy"]:
                # Only said when the bytes are really on disk (`ai_model_store.bundle_partial_bytes`).
                text += f" An interrupted download is kept ({format_mb(max(1, round(m['kept'] / 1e6)))} so far): the next try continues from there."
            models.append({"key": key, "name": name, "on": ready, "desc": text, "state": state, "tone": tone, "size": size, "mb": int(m["mb"] or 0),
                           "btn": "Cancel" if m["busy"] or queued else ("Try again" if m["error"] else ("Install" if m["state"] == "missing" else ("Repair" if not ready else "Remove"))),
                           "pick": False, "queued": queued, "error": bool(m["error"]),
                           "primary": not m["busy"] and not queued and (m["state"] == "missing" or bool(m["error"])), "busy": m["busy"], "pct": m["pct"], "step": m["step"],
                           # an install asked for while something runs waits its turn; a removal, and anything while the runtime is deleted, waits for nothing to run
                           "confirm": ready and not m["busy"], "locked": a["busy"] and not m["busy"] and (ready or bool(a.get("removing")))})
        return {"rtDot": rt_dot, "rtState": rt_state,
                "rtTestShow": rt == "ready" and can_test and (probing or not a["busy"]), "rtTesting": probing,
                "rtTestBtn": "Cancel test" if probing else ("Test again" if probe is not None else "Test runtime"),
                "rtInstalling": rt == "installing", "rtPct": a.get("removePct", 0) if removing else a["pct"], "rtStep": a.get("removeStep", "") if removing else a["step"], "rtDesc": rt_desc,
                "rtRemoving": removing, "rtRemoveShow": bool(a.get("canRemove")) and rt in ("ready", "error") and not a["busy"],
                "rtBtn": "Cancel" if rt == "installing" else ("Set up AI" if rt == "missing" else "Repair"), "rtPrimary": rt == "missing", "rtBtnShow": rt != "checking" and not (a["busy"] and rt != "installing"),
                "gpuDot": "ok" if gpu_tone == "ok" else "warn", "gpuState": gpu_state, "gpuDesc": gpu_desc,
                "vcShow": a["vcOld"], "vcFound": f"Visual C++ {a['vcFound']}", "vcNeeded": "14.40",
                "models": models, "groups": self._model_groups(models), "cpu": s["cpuDefault"], "defSens": s["sens"] if self._settings is None else str(self._settings.value(SENS_KEY, "balanced", str)),
                "dataFolder": self._photos.folderName if self._photos.folder_dir() else "",
                "peopleMemory": self._people_memory_view(),
                "runs": self._runs(flagged, applied) if s["runs"] else [], "noRuns": not s["runs"] or not self._runs(flagged, applied)}

    # The AI Center's model cards: each installs what it lacks with one button, and its dropdown lists the models to pick from.
    MODEL_GROUPS = (
        ("cull", "Culling", "The eyes-closed check, and the two rankers that pick the best frame of each group.", ("face", "quality", "appeal")),
        ("search", "Search and People", "Searching a folder in plain words, and grouping the faces in it into people.", ("search", "people")),
        ("editor", "RAW editor", "AI Denoise, Super Resolution, and the masks and depth the editor's tools use.",
         ("denoise", "superres", "birefnet", "sam", "depth", "oneformer")),
    )

    @classmethod
    def _model_groups(cls, models: list[dict]) -> list[dict]:
        by_key = {m["key"]: m for m in models}
        groups = []
        for key, name, desc, keys in cls.MODEL_GROUPS:
            rows = [by_key[k] for k in keys if k in by_key]
            if not rows:
                continue
            ready = sum(1 for m in rows if m["on"])
            busy = next((m for m in rows if m.get("busy")), None)
            waiting = sum(1 for m in rows if m.get("queued"))
            todo = [m for m in rows if not m["on"] and not m.get("busy") and not m.get("queued")]
            todo_mb = sum(int(m.get("mb", 0) or 0) for m in todo)
            if busy is not None or waiting:
                state, tone = "Installing…", "warn"
            elif ready == len(rows):
                state, tone = "Installed", "ok"
            elif any(m.get("error") for m in rows):
                state, tone = "Failed", "bad"
            else:
                state, tone = ("Not installed" if ready == 0 else f"{ready} of {len(rows)} installed"), "warn"
            text = desc + (f" {format_mb(todo_mb)} to download." if todo and todo_mb else "")
            step = busy["step"] if busy is not None else ""
            if waiting:
                step = (step + " · " if step else "") + f"{waiting} more waiting"
            groups.append({"key": key, "name": name, "desc": text, "state": state, "tone": tone, "rows": rows, "count": f"{ready} of {len(rows)}",
                           "btn": "Cancel" if busy is not None or waiting else ("" if not todo else ("Install all" if ready == 0 else f"Install {len(todo)} more")),
                           "todo": [m["key"] for m in todo], "primary": bool(todo) and busy is None and not waiting,
                           "busy": busy is not None or bool(waiting), "pct": busy["pct"] if busy is not None else 0, "step": step})
        return groups

    @staticmethod
    def _sample_model(key: str, name: str, on: bool, desc: str) -> dict:
        """A model row of the scripted AI Center, in the shape the real one has."""
        return {"key": key, "name": name, "on": on, "desc": desc, "state": "Installed" if on else "Not installed", "tone": "ok" if on else "warn",
                "btn": ("Repair" if key == "face" else "Remove") if on else "Install", "primary": not on, "busy": False, "pct": 0, "step": "", "confirm": on and key != "face",
                "queued": False, "error": False, "mb": 0, "locked": False}

    def _runs(self, flagged, applied) -> list[dict]:
        cur = {"folder": self._photos.folderName or "This folder", "when": "Today", "frames": len(self._rows()), "flagged": len(flagged) if self._s["done"] else 0,
               "did": (f"Applied: {len(applied['ids'])} marked Rejects" if applied else ("Waiting for you" if self._s["done"] else "Not run yet")), "current": True}
        if self._ai is not None:                  # the real AI Center: only the run made in this window, not invented earlier ones
            return [cur] if self._s["done"] or applied else []
        return [cur, {"folder": "Georgia trip / Batumi", "when": "Yesterday", "frames": 188, "flagged": 23, "did": "Restored 4, rejected 19", "current": False},
                {"folder": "Wedding 2026", "when": "Mon 12 Oct", "frames": 1284, "flagged": 142, "did": "Marked 131 as Rejects", "current": False}]

    view = Property("QVariantMap", lambda self: self._view, notify=changed)
    reviewRows = Property("QVariantList", lambda self: self._review_rows, notify=reviewRowsChanged)

    def _native_settings_text(self) -> str:
        if self._native_controls is not None:
            return json.dumps(self._native_controls.draft, indent=2)
        if not self._native_load_failed and self._native_load is None:
            self._start_native_load()               # after a failure it is not started again on every redraw (see `_native_arrived`)
        return "{}"

    def _start_native_load(self) -> None:
        """Read the native defaults away from the UI thread: it starts the engine's Python, which takes seconds (30 at worst).

        The thread touches no QObject: the saved profile is read from the settings here, and the result comes back through a queued
        signal with the token it was started under."""
        from .native_cull_controls import NativeDefaultsRead

        try:
            saved = self._settings.value("ai/cli_culler_settings_json", "", type=str) if self._settings is not None else ""
        except Exception as error:
            self._native_load_failed, self._native_error = True, str(error)
            return
        self._native_load_token += 1
        token, job = self._native_load_token, NativeDefaultsRead()
        self._native_load = job

        def work() -> None:
            from .. import cli_culler_runtime

            try:
                runtime = cli_culler_runtime.load_native_runtime()
                selected = cli_culler_runtime.native_settings_from_text(saved, runtime)
                payload, error = (selected, job.read(runtime["python"])), ""
            except Exception as exc:
                payload, error = None, str(exc) or type(exc).__name__
            if job.cancelled:
                return
            try:
                self._nativeLoaded.emit(token, payload, error)
            except RuntimeError:
                pass                                # the model was destroyed while the engine was starting

        threading.Thread(target=work, name="qml-cull-native-settings", daemon=True).start()

    def _native_arrived(self, token: int, payload, error: str) -> None:
        if token != self._native_load_token or self._native_load is None:
            return                                  # overtaken by a newer request, or abandoned (shutdown, a profile saved meanwhile)
        self._native_load = None
        if payload is None:
            self._native_load_failed = True         # kept until the person asks again (opening the window, Start, Save)
            self._native_error = error
        else:
            from .native_cull_controls import NativeCullControls

            self._native_controls = NativeCullControls(*payload)
            self._native_error = ""
        self._rebuild()

    def _cancel_native_load(self) -> None:
        """Abandon the read now running: its result is dropped and its Python process is ended."""
        self._native_load_token += 1
        job, self._native_load = self._native_load, None
        if job is not None:
            job.cancel()

    @Slot(str, result=bool)
    def saveNativeSettings(self, text: str) -> bool:
        try:
            value = json.loads(text)
            if not isinstance(value, dict):
                raise ValueError("Culling settings must be a JSON object")
        except Exception as error:
            self._native_error = str(error)
            self._rebuild()
            return False
        canonical = json.dumps(value, sort_keys=True)
        if self._native_save is not None:
            return False
        if canonical == self._native_validated_text:
            if self._native_controls is not None:
                self._native_controls.draft = value
                self._native_controls.dirty = False
            self._native_error = ""
            self._rebuild()
            return True
        from .native_cull_controls import NativeDefaultsRead
        self._native_save_token += 1
        token, job = self._native_save_token, NativeDefaultsRead()
        self._native_save = job
        self._native_save_folder = self._photos.folder_dir()
        draft_before = json.dumps(self._native_controls.draft, sort_keys=True) if self._native_controls else None
        self._cancel_native_load()
        self._native_load_failed = True
        self._native_error = ""

        def work():
            from ..cli_culler_runtime import load_native_runtime
            try:
                job.validate(load_native_runtime()["python"], value)
                error = ""
            except Exception as exc:
                error = str(exc) or type(exc).__name__
            if not job.cancelled:
                try:
                    self._nativeValidated.emit(token, (value, draft_before), error)
                except RuntimeError:
                    pass

        threading.Thread(target=work, name="qml-cull-save-settings", daemon=True).start()
        self._rebuild()
        return False                              # not saved yet: Start/Close resume only after validation

    def _native_saved(self, token, payload, error):
        if token != self._native_save_token or self._native_save is None:
            return
        self._native_save = None
        value, draft_before = payload
        if self._native_controls is not None:
            self._native_load_failed = False
        action, self._native_after_save = self._native_after_save, ""
        if not error:
            try:
                self._settings.setValue("ai/cli_culler_settings_json", json.dumps(value))
                self._native_validated_text = json.dumps(value, sort_keys=True)
                self._native_load_failed = False
                if self._native_controls is not None:
                    if json.dumps(self._native_controls.draft, sort_keys=True) == draft_before:
                        self._native_controls.draft = value
                        self._native_controls.dirty = False
                    else:
                        action = ""               # edits made during validation remain unsaved
                else:
                    self._native_load_failed = False
            except Exception as exc:
                error = str(exc)
        self._native_error = error
        self._rebuild()
        if not error:
            self.nativeSettingsSaved.emit()
            if action == "start" and self._photos.folder_dir() == self._native_save_folder:
                self._start_real()
            elif action == "close":
                self.close()

    @Slot(str, "QVariant")
    def setNativeValue(self, key, value):
        try:
            self._native_controls.set(key, value)
            self._native_error = ""
        except (ValueError, TypeError) as error:
            self._native_error = str(error)
        self._rebuild()

    @Slot(str)
    def resetNativeGroup(self, group):
        """Put one group of native settings back to the engine's defaults (they leave the profile). Saved like any other edit."""
        if not self._native_controls:
            return
        try:
            self._native_controls.reset_group(group)
            self._native_error = ""
        except ValueError as error:
            self._native_error = str(error)
        self._rebuild()

    @Slot(str)
    def setNativePreset(self, name):
        if name in ("careful", "balanced", "strict") and self._native_controls:
            self._native_controls.preset(name)
            self._rebuild()

    @Slot(str)
    def toggleNativeFeature(self, name):
        if not self._native_controls:
            return
        controls = self._native_controls
        if name in ("faces", "search"):
            controls.set("models." + name, not controls.value("models." + name))
        elif name == "ranking":
            on = not (controls.value("models.maniqa") or controls.value("models.appeal"))
            controls.set("models.maniqa", on)
            controls.set("models.appeal", on)
        self._rebuild()

    @Slot(result=bool)
    def saveNativeDraft(self):
        if self._native_controls is None:           # not read yet, or unreadable: an empty profile must not replace the saved one
            if self._native_load is None:
                self._native_load_failed = False    # asked for by the person (Start, Close, Save): try the engine again
                self._native_error = "Reading the culling settings again. Try again in a moment."
            else:
                self._native_error = "The culling settings are still loading. Try again in a moment."
            self._rebuild()
            return False
        return self.saveNativeSettings(json.dumps(self._native_controls.draft, indent=2))

    @Slot(str)
    def setNativeDevice(self, device):
        if device in ("auto", "cpu", "cuda") and self._settings:
            self._settings.setValue("ai/cli_culler_device", device)
            self._rebuild()

    @Slot(str, int, int)
    def _native_progress_changed(self, label, done, total):
        if not self._s["running"]:
            return
        self._native_progress = (label, done, total)
        self._set(stage=0, p=done / total if total else 0.0)

    def shutdown(self):
        # Finish accepted decision changes before DecisionBridge flushes its queue.
        self._apply_timer.stop()
        while self._apply_job is not None:
            self._apply_next(schedule=False)
        if self._review_timer.isActive():           # a change of the last moments is written before the app goes
            self._review_timer.stop()
            self._write_review(wait=True)
        self._cancel_native_load()                  # never waited for: the thread is a daemon and its Python process is ended here
        self._native_save_token += 1
        if self._native_save is not None:
            self._native_save.cancel()
            self._native_save = None
        self._native_after_save = ""
        self._native_load_failed = True             # and a late redraw does not start another
        if self._run is not None:
            self._run.cancel()
            if self._native:
                self._run.shutdown()
    flagRev = Property(int, lambda self: self._grid_rev, notify=gridChanged)

    def _set(self, **kw) -> None:
        watched = [key for key in REVIEW_KEYS if key in kw]
        before = {key: self._s.get(key) for key in watched}
        self._s.update(kw)
        self._rebuild()
        if any(before[key] != self._s.get(key) for key in watched):
            self._review_changed()

    # -- where the review was left, kept for the next time the folder's results are shown ---------------------------------------------
    def _review_state(self) -> dict:
        s = self._s
        applied = s["applied"]
        if applied and not applied.get("when"):
            applied["when"] = time.strftime("%Y-%m-%d %H:%M")
        return {"filter": s["filter"], "sort": s["sort"], "restored": [path for path, on in s["restored"].items() if on], "sel": s["sel"],
                "top": self._review_top, "applied": {"act": applied["act"], "ids": list(applied["ids"]), "when": applied["when"]} if applied else None}

    def _review_changed(self) -> None:
        """Something the review keeps has changed: write it shortly (not once per click), for the report on screen only."""
        if self._memory or self._review_restoring or not self._review_id or not (self._real and self._s["done"]):
            return
        self._review_timer.start()

    def _write_review(self, wait: bool = False, folder: str = "") -> None:
        folder, identity = folder or self._photos.folder_dir(), self._review_id
        if self._memory or not folder or not identity or not (self._real and self._s["done"]):
            return
        state = self._review_state()
        self._review_seq += 1
        seq = self._review_seq

        def work() -> None:
            from .. import cull_review_store

            with self._review_lock:
                if seq == self._review_seq:         # a newer write was asked for meanwhile: this one is out of date
                    cull_review_store.save(folder, identity, state)

        if wait:
            work()
        else:
            threading.Thread(target=work, name="qml-cull-review-save", daemon=True).start()

    def _forget_review(self, folder: str) -> None:
        """The folder's results were cleared or deleted: what was kept about reviewing them goes too."""
        self._review_timer.stop()
        self._review_id, self._review_pending, self._review_top = "", None, 0
        self._review_seq += 1                       # a write still on its way is dropped
        if self._memory or not folder:
            return

        def work() -> None:
            from .. import cull_review_store

            with self._review_lock:
                cull_review_store.forget(folder)

        threading.Thread(target=work, name="qml-cull-review-forget", daemon=True).start()

    def _review_arrived(self, token: int, identity: str, state) -> None:
        if token == self._token:
            self._review_pending = (identity, state)

    def _adopt_review(self) -> None:
        """A folder's saved results are on screen: put the review back where it was left, if it was left on this very report."""
        pending, self._review_pending = self._review_pending, None
        if pending is None:
            return
        self._review_id, state = pending
        if not state or not self._review_id:
            return
        flags = self._flags
        paths = {row["path"] for row in self._rows()}
        applied = state["applied"]
        self._review_restoring = True               # putting it back is not a change to write again
        try:
            self._review_top = state["top"]
            self._review_top_rev += 1
            self._set(filter=state["filter"] if state["filter"] == "all" or state["filter"] in flags.values() else "all", sort=state["sort"],
                      restored={path: True for path in state["restored"] if path in flags},
                      sel=state["sel"] if state["sel"] in paths else self._s["sel"],
                      # Kept so the window can say it was applied; the undo step of that session is gone, so it offers none.
                      applied={"ids": [path for path in applied["ids"] if path in paths], "prev": {}, "act": applied["act"], "entry": 0,
                               "when": applied["when"], "kept": True} if applied else None)
        finally:
            self._review_restoring = False

    def _identify_report(self) -> None:
        """A run has just written a new report: find its identity (off the UI thread), so a review of it can be kept."""
        folder, token = self._photos.folder_dir(), self._token
        self._review_id = ""
        if self._memory or not folder:
            return

        def work() -> None:
            from .. import cull_review_store

            self._reviewIdentified.emit(token, cull_review_store.report_identity(folder))

        threading.Thread(target=work, name="qml-cull-review-id", daemon=True).start()

    def _review_identified(self, token: int, identity: str) -> None:
        if token != self._token or not (self._real and self._s["done"]):
            return
        self._review_id = identity
        self._review_changed()                      # what was done while the identity was being read is kept now

    @Slot(int)
    def setReviewTop(self, index: int) -> None:
        """The review list was scrolled: `index` is the first stack in view. Kept without redrawing anything."""
        index = max(0, int(index))
        if index != self._review_top:
            self._review_top = index
            self._review_changed()

    # -- windows -----------------------------------------------------------------------------------------------------------------
    @Slot()
    def openCull(self) -> None:
        s = self._s
        page = "run" if s["running"] else ("rev" if s["done"] else "prep")
        if s["window"] != "cull":
            self._native_load_failed = False        # opening the window is a reason to try the native settings again
        self._set(window="cull", hidden=False, page=page, back=False)

    @Slot()
    def openReview(self) -> None:
        self._set(window="cull", hidden=False, page="rev" if self._s["done"] else "prep")

    @Slot()
    def openCenter(self) -> None:
        self._set(window="center", back=self._s["window"] == "cull")
        self._read_people_memory()

    # -- the people remembered across folders (people_identities.py) ---------------------------------------------------------------------
    def _read_people_memory(self) -> None:
        """Count the remembered people on a worker thread (it opens the store's file); the AI Center's row follows."""
        from .. import people_identities

        if self._memory:
            self._people_memory = None
            return
        # Read even while it is switched off: what is remembered can still be forgotten then.
        store = people_identities.active() or people_identities.IdentityStore(people_identities.default_path())
        self._people_memory_token = getattr(self, "_people_memory_token", 0) + 1
        token = self._people_memory_token

        def work() -> None:
            try:
                names = store.names()
            except Exception:
                names = []
            self._peopleMemoryRead.emit(token, names)

        threading.Thread(target=work, name="qml-people-memory", daemon=True).start()

    def _people_memory_arrived(self, token: int, names) -> None:
        if token == getattr(self, "_people_memory_token", 0):
            self._people_memory = list(names)
            self._rebuild()

    def _people_memory_view(self) -> dict:
        """The AI Center's row: whether names carry across folders, and how many people are remembered."""
        from .. import people_identities

        if self._memory or self._settings is None:
            return {"show": False, "on": False, "count": 0, "desc": "", "canForget": False}
        on = people_identities.active() is not None
        names = getattr(self, "_people_memory", None) or []
        count = len(names)
        if not on:
            desc = "Off. A person named in one folder is not recognised in another. People already remembered stay until you forget them."
        elif count:
            shown = ", ".join(names[:4]) + (f" and {count - 4} more" if count > 4 else "")
            desc = (f"{count} named {'person' if count == 1 else 'people'} remembered ({shown}), so they are recognised by name in other folders. "
                    "Their names and face data are kept on this PC only, and are never part of an export or a PocketDrop transfer.")
        else:
            desc = ("Nobody is remembered yet. When you name a person in Tag People, they are recognised by name in other folders. "
                    "Names and face data are kept on this PC only, and are never part of an export or a PocketDrop transfer.")
        return {"show": True, "on": on, "count": count, "desc": desc, "canForget": count > 0 or self._people_store_exists}

    @Slot(bool)
    def setPeopleMemory(self, on: bool) -> None:
        """Switch recognising named people across folders on or off. Off stops reading and writing the store; it does not delete it."""
        from .. import people_identities

        if self._memory or self._settings is None:
            return
        self._settings.setValue(PEOPLE_MEMORY_KEY, bool(on))
        if on:
            people_identities.enable()
        else:
            people_identities.disable()
        self._read_people_memory()
        self._rebuild()

    @Slot(result="QVariantMap")
    def forgetPeopleText(self) -> dict:
        count = len(getattr(self, "_people_memory", None) or [])
        return {"title": "Forget everyone remembered across folders?", "confirm": "Forget everyone",
                "body": f"This deletes the {count} named {'person' if count == 1 else 'people'} Image Triage remembers so they can be recognised in other folders, "
                        "with their face data. The names you gave inside each folder stay in that folder. It cannot be undone; naming someone again remembers them again."}

    @Slot()
    def forgetPeople(self) -> None:
        """Delete the store of people remembered across folders, off the UI thread."""
        from .. import people_identities

        store = people_identities.active() or (people_identities.IdentityStore(people_identities.default_path()) if not self._memory else None)
        if store is None:
            return
        self._people_memory_token = getattr(self, "_people_memory_token", 0) + 1      # a read still on its way saw them before they went

        def work() -> None:
            try:
                done = store.clear()
            except Exception:
                done = False
            self._peopleMemoryForgot.emit(done)

        threading.Thread(target=work, name="qml-people-forget", daemon=True).start()

    def _people_memory_forgot(self, done: bool) -> None:
        self._people_memory, self._people_store_exists = [], not done
        if self._toasts is not None:
            if done:
                self._toasts.push("success", "Remembered people forgotten", "Nobody is recognised across folders until you name them again.")
            else:
                self._toasts.push("error", "The remembered people could not be deleted", "The file is in use. Close other Image Triage windows and try again.")
        self._rebuild()

    @Slot()
    def close(self) -> None:
        if self._apply_job is not None:
            return
        if self._native and self._native_controls and self._native_controls.dirty:
            if not self.saveNativeDraft():
                if self._native_save is not None:
                    self._native_after_save = "close"
                return
        self._install.stop()
        if self._s["window"] == "center" and self._s["back"]:
            self._set(window="cull", back=False)
        else:
            self._set(window="", cpuAsk=False, back=False)

    @Slot()
    def hide(self) -> None:
        if self._apply_job is not None:
            return
        self._set(window="", hidden=True)

    # -- prepare ----------------------------------------------------------------------------------------------------------------
    @Slot()
    def toggleEyes(self) -> None:
        self._set(eyes=not self._s["eyes"])

    @Slot()
    def toggleRank(self) -> None:
        s = self._s
        s["rankTouched"] = True
        if s["rank"]:
            self._set(rank=False)
        elif not s["gpu"] and not s["cpuDefault"]:
            self._set(cpuAsk=True)
        else:
            self._set(rank=True)

    @Slot()
    def toggleSemantic(self) -> None:
        self._set(semantic=not self._s["semantic"])

    @Slot(bool)
    def answerCpu(self, yes: bool) -> None:
        self._s["rankTouched"] = True
        self._set(rank=yes, cpuAsk=False)

    @Slot(str)
    def setSens(self, key: str) -> None:
        if key in PRESETS:
            self._set(sens=key, vals=dict(PRESETS[key]))

    @Slot()
    def toggleTune(self) -> None:
        self._set(tune=not self._s["tune"])

    # -- the cascade settings the ten sliders do not cover (cascade/controls.py); they hold for this session, like the sliders ----------
    @Slot()
    def toggleAdvanced(self) -> None:
        self._set(advOpen=not self._s["advOpen"])

    @Slot(str, "QVariant")
    def setAdvanced(self, key: str, value) -> None:
        """Set one advanced cascade setting. A value its control cannot hold is refused and said, never clamped silently."""
        try:
            checked = cascade_controls.checked(key, value)
        except (ValueError, TypeError) as error:
            if self._toasts is not None:
                self._toasts.push("error", "That value cannot be used", str(error))
            return
        self._set(adv={**self._s["adv"], key: checked})

    @Slot()
    def resetAdvanced(self) -> None:
        self._set(adv=cascade_controls.defaults())

    @Slot(str, int)
    def setVal(self, key: str, value: int) -> None:
        vals = dict(self._s["vals"])
        vals[key] = int(value)
        self._set(vals=vals)

    @Slot()
    def resetTune(self) -> None:
        self._set(sens="balanced", vals=dict(PRESETS["balanced"]))

    @Slot(bool)
    def setCpuDefault(self, on: bool) -> None:
        if self._settings is not None:
            self._settings.setValue(CPU_KEY, on)
        self._set(cpuDefault=on)

    @Slot(str)
    def setDefaultSens(self, key: str) -> None:
        """The AI Center's "How strict by default": kept for the next run, and the Cull window moves to it too."""
        if key in PRESETS:
            if self._settings is not None:
                self._settings.setValue(SENS_KEY, key)
            self.setSens(key)

    # -- the AI runtime and the models: real in the app (ai_center.py), scripted in --mock and the tests -------------------------------
    @Slot(result="QVariantMap")
    def setupPlan(self) -> dict:
        """The words of the card that asks before the AI runtime is downloaded: what it is, and how big."""
        repair = self._s["rt"] in ("ready", "error")
        if self._ai is None:
            mb, gpu = 2900, False
        else:
            plan = self._ai.runtime_plan(repair)
            mb, gpu = plan["mb"], plan["variant"] == "gpu"
        size = format_mb(mb)
        build = "the build that uses your graphics card" if gpu else "the CPU build"
        if repair:
            return {"title": "Repair the AI runtime?", "confirm": "Repair", "body": f"This installs it again from scratch: a download of about {size} ({build}, with PyTorch). Your photos, "
                                                                                    "decisions and results are not touched, and the runtime you have now stays until the new one works."}
        return {"title": "Set up AI?", "confirm": "Download and set up", "body": f"This downloads about {size} ({build}, with PyTorch for the ranking models, and the face model for the eyes check) "
                                                                               "and installs it in Image Triage’s own folder. Nothing is uploaded, and you can remove it at any time."}

    @Slot()
    def setupRuntime(self) -> None:
        if self._ai is not None:
            if self._s["rt"] in ("ready", "error"):
                self._ai.repairRuntime()
            else:
                self._ai.setupRuntime()
            return
        self._set(rt="installing", rtp=0.0)
        self._install.start()

    @Slot(str, str)
    def installModelFile(self, key: str, path: str) -> None:
        """An editor model's "Install from file…", with the file the window's picker chose."""
        if self._ai is not None and hasattr(self._ai, "installModelFile"):
            self._ai.installModelFile(key, path)

    @Slot(str)
    def installGroup(self, key: str) -> None:
        """A model card's Install: every model of the group not installed yet, one after another."""
        group = next((g for g in self._view.get("center", {}).get("groups", []) if g["key"] == key), None)
        if group is None:
            return
        if self._ai is not None:
            self._ai.installModels(list(group["todo"]))
        else:
            for k in group["todo"]:
                self.toggleModel(k)

    @Slot(str)
    def cancelModel(self, key: str) -> None:
        """A model's Cancel: a waiting one leaves the queue, the running one stops and the next starts."""
        if self._ai is not None:
            self._ai.cancelModel(key)

    @Slot(str)
    def modelAction(self, key: str) -> None:
        """A model row's button: install, repair or remove (the real ones), or the mockup's scripted toggle."""
        if self._ai is not None:
            self._ai.modelAction(key)
        else:
            self.toggleModel(key)

    def _model_removal_text(self, key: str) -> dict:
        """What the confirm card says before a ranker's files are deleted."""
        row = next((m for m in self._view.get("center", {}).get("models", []) if m["key"] == key), None)
        if key == "face":
            return {"title": "Remove the face model?", "body": "This deletes its files from this PC. The cull's eyes-closed check needs it and is off until it is "
                    "installed again (Set up AI or Install does that, a 4 MB download). Your photos are not touched."}
        return {"title": f"Remove the {row['name'] if row else 'model'}?", "body": f"This deletes its files from this PC{' and frees ' + row['size'] if row and row.get('size') else ''}. Your photos are not touched, and " + "you can install it again any time."}

    @Slot(str, result="QVariantMap")
    def removeText(self, key: str) -> dict:
        return self._model_removal_text(key)

    def _runtime_in_use(self) -> str:
        """Why the AI runtime cannot be removed right now ("" when it can): something of this window is running on it."""
        if self._s["running"] or bool(self._run is not None and getattr(self._run, "alive", False)):
            return "An analysis is still running. Wait for it to finish, or cancel it, then remove the runtime."
        if getattr(self, "_semantic_task", None) is not None or getattr(self, "_face_task", None) is not None:
            return "The search index or the faces of this folder are still being built. Wait for that to finish, then remove the runtime."
        return self._ai.can_remove_runtime() if self._ai is not None else ""

    @Slot(result="QVariantMap")
    def removeRuntimeText(self) -> dict:
        """The words of the card that asks before the AI runtime is deleted: what goes, how much it frees, and what stays."""
        a = self._ai_state or {}
        size = int(a.get("runtimeBytes", 0) or 0)
        freed = f" and frees about {format_mb(max(1, round(size / 1e6)))}" if size else ""
        kept = [m["name"] for m in self._view.get("center", {}).get("models", []) if m.get("on")]
        models = ("The models you installed stay on this PC (" + ", ".join(kept) + "); each has its own Remove button here."
                  if kept else "No models are installed, so nothing else is left behind.")
        return {"title": "Remove the AI runtime?", "confirm": "Remove",
                "body": f"This deletes the AI runtime (Python packages with PyTorch) from Image Triage’s own folder{freed}. {models} "
                        "The eyes-closed check, ranking, search and AI masks stop working until you set it up again, which downloads it again. "
                        "Your photos, decisions and saved results are not touched."}

    @Slot()
    def removeRuntime(self) -> None:
        """Remove the AI runtime. Refused, with the reason, while anything is running on it."""
        if self._ai is None:                        # the scripted AI Center
            self._set(rt="missing", rtp=0.0)
            return
        reason = self._runtime_in_use()
        if reason:
            if self._toasts is not None:
                self._toasts.push("error", "The AI runtime is in use", reason)
            return
        self._ai.removeRuntime()

    def _install_tick(self) -> None:
        p = self._s["rtp"] + 0.06
        if p >= 1:
            self._install.stop()
            self._set(rt="error" if self._s["vcOld"] else "ready", rtp=1.0)
        else:
            self._set(rtp=p)

    @Slot()
    def cancelSetup(self) -> None:
        if self._ai is not None:
            self._ai.cancel()
            return
        self._install.stop()
        self._set(rt="missing", rtp=0.0)

    @Slot()
    def testRuntime(self) -> None:
        """The AI Center's "Test runtime": really start the runtime (off the UI thread) instead of trusting the files on disk."""
        if self._ai is not None:
            self._ai.testRuntime()

    @Slot()
    def recheckRuntime(self) -> None:
        if self._ai is not None:
            self._ai.recheck()
            return
        self._set(rt="ready", vcOld=False)

    @Slot(str)
    def toggleModel(self, key: str) -> None:
        if key == "face":
            self.setupRuntime()
            return
        m = dict(self._s["models"])
        m[key] = not m[key]
        self._set(models=m)

    @Slot()
    def clearRuns(self) -> None:
        """Clear all results. In the app that forgets what this window found and applied (the frames you rejected stay rejected: your decisions are not results)."""
        if self._ai is not None:
            self._timer.stop()
            if self._run is not None and self._s["running"]:
                self._run.cancel()                  # its late end is ignored (the token below)
            self._token += 1
            self._face_wanted = False
            self._run_notes, self._extra_notes, self._run_device = [], {}, ""
            self._flags, self._outcomes, self._picks, self._stacks, self._real = {}, {}, set(), [], False
            self._forget_review(self._photos.folder_dir())
            self._set(runs=False, done=False, running=False, applied=None, restored={}, sel="", stage=0, p=0.0, page="prep", ranked=False)
            return
        self._set(runs=False)

    # -- the AI data kept with the open folder ----------------------------------------------------------------------------------
    @Slot(result="QVariantMap")
    def deleteDataText(self) -> dict:
        """The words of the card that asks before a folder's AI data is deleted."""
        name = self._photos.folderName or "this folder"
        return {"title": f"Delete the AI data for {name}?", "confirm": "Delete",
                "body": "This deletes what the analysis saved in a hidden folder beside these photos: its results, the search index, and the faces "
                        "and names found in them. Your photos and your decisions are not touched. It cannot be undone; analysing the folder again makes new data."}

    @Slot()
    def deleteFolderData(self) -> None:
        """Delete everything the AI keeps beside the open folder's photos (results, search index, faces and names)."""
        folder = self._photos.folder_dir()
        if self._memory or not folder:
            return
        busy = (self._s["running"] or bool(self._run is not None and getattr(self._run, "alive", False)) or self._apply_job is not None
                or getattr(self, "_semantic_task", None) is not None or getattr(self, "_face_task", None) is not None)
        if busy:
            if self._toasts is not None:
                self._toasts.push("error", "The AI data is in use", "An analysis of this folder is still working. Wait for it to finish, or cancel it, then delete.")
            return
        self._token += 1
        token = self._token
        self._face_wanted = False
        self._run_notes, self._extra_notes, self._run_device = [], {}, ""
        self._flags, self._outcomes, self._picks, self._stacks, self._real = {}, {}, set(), [], False
        self._forget_review(folder)
        self._set(done=False, running=False, applied=None, restored={}, sel="", stage=0, p=0.0, page="prep", ranked=False)

        def work() -> None:
            error = ""
            try:
                from ..ai_workflow import reset_hidden_ai_review_cache

                reset_hidden_ai_review_cache(folder, clear_logs=True)
                from .. import people_identities

                store = people_identities.active()
                if store is not None:               # what this folder's faces contributed to the people remembered across folders goes too
                    store.forget_source(people_identities.source_key(folder))
            except Exception as exc:
                error = str(exc) or type(exc).__name__
            self._dataDeleted.emit(token, error)

        threading.Thread(target=work, name="qml-cull-delete-data", daemon=True).start()

    def _data_deleted(self, token: int, error: str) -> None:
        self._people_cache = None
        if self._toasts is not None:
            if error:
                self._toasts.push("error", "Some AI data could not be deleted", error)
            else:
                self._toasts.push("success", "The folder's AI data was deleted", "Results, search index and faces are gone. Your photos and decisions were not touched.")
        self.runFinished.emit()                     # the inspector reads the folder again and finds no report
        self._rebuild()

    # -- the run (scripted) ------------------------------------------------------------------------------------------------------
    @Slot()
    def start(self) -> None:
        if getattr(self._photos, "isVirtual", False):
            # Photos of several folders are shown together: an analysis reads and writes one folder, and there is none open.
            if self._toasts is not None:
                self._toasts.push("info", "Open a folder first", "Photos from several folders are shown; the analysis works on one folder.")
            return
        s = self._s
        if self._run is not None and any(r.get("record") is not None for r in self._photos.all_rows()):
            self._start_real()
            return
        if not self._memory:
            # The scripted run below is the mockup's (flags from a hash of the names). On a real folder there is nothing to script:
            # a folder with no photos to read simply has nothing to analyse.
            if self._toasts is not None:
                self._toasts.push("error", "Nothing to analyse", "This folder has no photos the analysis can read.")
            return
        self._real = False
        self._build_stacks()
        self._set(page="run", running=True, done=False, stage=0, p=0.0, hidden=False, restored={}, applied=None, ranked=s["rank"], eyesRan=s["rt"] == "ready" and s["faceOk"] and s["eyes"], sel="", filter="all")
        self._timer.start()

    def _tick(self) -> None:
        s = self._s
        if not s["running"]:
            self._timer.stop()
            return
        p, st = s["p"] + 0.09, s["stage"]
        if p >= 1:
            p, st = 0.0, st + 1
            if st == 2 and not (s["eyesRan"]):
                st = 3
        if st >= 4:
            self._timer.stop()
            self._assign_flags()
            first = next((r for r, _x in self._active_flags()), None)
            self._set(running=False, done=True, stage=4, p=1.0, page=s["page"] if s["hidden"] else "rev", sel=first["path"] if first else "")
            return
        self._set(stage=st, p=p)


    # -- the real run: the shared cascade ---------------------------------------------------------------------------------
    def _ranking_decision(self):
        """Which of the eyes check and the two rankers run: the Widgets' own rule (`cascade.launch.decide_ranking`) with what this window's switches say."""
        from dataclasses import replace

        from ..cascade.launch import decide_ranking

        s = self._s
        a = self._ai_state or {}
        device = ("cuda" if s["gpu"] else "cpu") if s["rt"] == "ready" else None
        decision = decide_ranking(device, bool(s["rank"] and not s["gpu"]), quality_installed=bool(s["models"]["quality"]), appeal_installed=bool(s["models"]["appeal"]))
        if self._ai_state is not None and self._ai_state.get("torchSupported", True) is False:
            decision = decision.without_ranking("Ranking needs PyTorch, which has no build for Intel Macs.")
        elif not (s["rank"] and decision.use_rankers):
            decision = decision.without_ranking(decision.note if s["rank"] else "")
        if not (s["eyes"] and s["faceOk"]):
            decision = replace(decision, use_blink=False)
        from ..ai_runtime_packages import unavailable_modules

        if "mediapipe" in unavailable_modules():
            decision = replace(decision, use_blink=False)             # the eyes-closed check has no MediaPipe build here (Intel Macs)
        return replace(decision, ask_cpu_confirmation=False)          # this window asked already

    def _protected_paths(self) -> list[str]:
        """Frames already marked as winners are never flagged (the cascade keeps them, with all their files)."""
        out = []
        for r in self._photos.all_rows():
            if r["decision"] == "win":
                out.append(r["path"])
                out.extend(r.get("companions", ()))
        return out

    def _start_after_test(self) -> None:
        self._testing_before_run = False
        self._on_ai()                                 # what the test found decides the device before the run is built
        if self._run is not None and not self._s["running"] and any(r.get("record") is not None for r in self._photos.all_rows()):
            self._start_real()

    def _start_real(self) -> None:
        if getattr(self._run, "alive", False):
            # The analysis that was cancelled (or belongs to the folder just left) has not stopped yet. Starting over it would let its late
            # end land on the new run.
            if self._toasts is not None:
                self._toasts.push("error", "The previous analysis is still stopping", "Try again in a moment.")
            return
        if self._native:
            if not self.saveNativeDraft():
                if self._native_save is not None:
                    self._native_after_save = "start"
                return
            self._real, self._outcomes, self._picks, self._flags, self._stacks = True, {}, set(), {}, []
            self._token += 1
            self._run_token = self._token
            self._face_wanted = False
            self._run_notes, self._extra_notes, self._run_device = [], {}, ""
            self._t0 = time.monotonic()
            self._native_progress = ("Starting CLI-Culler", 0, 0)
            self._set(page="run", running=True, done=False, stage=0, p=0.0, hidden=False,
                      restored={}, applied=None, ranked=False, eyesRan=False, sel="", filter="all")
            try:
                self._run.start(folder=self._photos.folder_dir())
            except Exception as error:
                self._fail(str(error))
            return
        wanted = self._ranking_decision()
        if self._ai is not None and (wanted.use_rankers or wanted.use_blink) and self._ai.needs_test():
            # Test the runtime first, unasked: which device ranking can really use is decided from a run of it, not from files.
            if not self._testing_before_run:
                self._testing_before_run = True
                if self._toasts is not None:
                    self._toasts.push("info", "Checking the AI runtime", "The analysis starts as soon as it answers.")
                self._ai.ensure_tested(self._start_after_test)
            return
        s = self._s
        v = s["vals"]
        cascade = CascadeSettings(split_jump=v["split"], duplicate_distance=v["dup"], soft_ratio=v["soft"] / 100, clip_floor=v["clip"] / 100, blown_out=v["blown"] / 100,
                                   repeat_distance=v["rdist"], ssim_threshold=v["ssim"] / 100, repeat_window=v["rwin"], repeat_rounds=v["rounds"],
                                   **cascade_controls.settings_kwargs(s["adv"]))
        # photos only: video clips are culled by hand (the AI reads pictures; a clip would only come back unread)
        records = [r["record"] for r in self._photos.all_rows() if r.get("record") is not None and not r.get("video")]
        decision = self._ranking_decision()
        self._real, self._outcomes, self._picks, self._flags, self._stacks = True, {}, set(), {}, []
        self._token += 1
        self._run_token = self._token
        self._face_wanted = False
        self._run_notes, self._extra_notes, self._run_device = [], {}, ""
        self._t0 = time.monotonic()
        self._set(page="run", running=True, done=False, stage=0, p=0.0, hidden=False, restored={}, applied=None, ranked=decision.use_rankers,
                  eyesRan=decision.use_blink, sel="", filter="all")
        try:
            self._run.start(folder=self._photos.folder_dir(), records=records, cascade=cascade, blink_threshold=v["blink"] / 100, decision=decision,
                            protected=self._protected_paths())
        except Exception as exc:
            self._fail(str(exc))
            return
        if s["rt"] == "ready":
            # The People pass needs the faces the cull finds and the search index: it starts when both have ended (`_maybe_start_face`).
            self._extras_token = self._token
            self._face_wanted = bool(s["eyes"] and s["faceOk"])
            if s["semantic"]:
                self._start_semantic(records)
            elif self._face_wanted:
                # Semantic search is switched off, so nothing is indexed for this run; People can still use an index made earlier.
                self._extra_notes["people"] = "Semantic search is switched off for this run, so People only covers photos that were indexed before."

    def _start_semantic(self, records: list) -> None:
        """Semantic search for the folder: the shared background indexer (TinyCLIP embeddings into the folder's aiculler database), started
        beside the cull. Best effort: without the runtime or the image model it stays quiet, and filename search remains the fallback."""
        folder = self._photos.folder_dir()
        if not folder or not records:
            return
        try:
            from pathlib import Path

            from PySide6.QtCore import QThreadPool

            from ..aiculler_workflow import aiculler_db_path, build_aiculler_workflow_paths
            from ..semantic_index import SEMANTIC_EMBEDDING_DIM, SemanticFolderIndexTask, compute_semantic_model_identity

            model, _tokenizer = self._clip_files()
            if model is None:
                self._extra_notes["search"] = "Semantic search was skipped: the search model is not installed. Install it in the AI Center, then run the analysis again."
                return
            fallback = None
            identity = compute_semantic_model_identity(model, embedding_dim=SEMANTIC_EMBEDDING_DIM, fallback_model=fallback)
            previous = getattr(self, "_semantic_task", None)
            if previous is not None:
                previous.cancel()
            self._semantic_token = getattr(self, "_semantic_token", 0) + 1
            task = SemanticFolderIndexTask(
                folder=folder, token=self._semantic_token, records=tuple(records),
                db_path=aiculler_db_path(build_aiculler_workflow_paths(folder, resolve=False)),
                clip_vision_model=model, clip_fallback_model=fallback, model_identity=identity,
                device="auto", expected_dim=SEMANTIC_EMBEDDING_DIM,
            )
            self._semantic_task = task
            task.signals.finished.connect(self._semantic_finished)
            task.signals.failed.connect(self._semantic_failed)
            if getattr(self, "_semantic_pool", None) is None:
                self._semantic_pool = QThreadPool()
                self._semantic_pool.setMaxThreadCount(1)
            self._semantic_pool.start(task)
        except Exception as error:                  # the cull itself is not affected, but the person is told search was not built
            self._semantic_task = None
            self._extra_notes["search"] = f"Semantic search could not start: {error}"

    def _run_stage(self, stage: int, fraction: float) -> None:
        if self._s["running"]:
            self._set(stage=stage, p=fraction)

    def _stale_run(self) -> bool:
        """The run that has just ended is not the one this window is waiting for: another folder was opened (or the results were cleared)
        after it started. Its end must not touch what the window shows now, which may be the next folder's saved results."""
        return self._run_token != self._token or not self._s["running"]

    def _run_finished(self, result, eyes: bool, ranked: bool) -> None:
        if self._stale_run():
            return
        if result is None:
            self._fail("The analysis gave no result.")
            return
        s = self._s
        self._run_notes = [str(note) for note in getattr(self._run, "notes", ()) if note]
        self._run_device = str(getattr(self._run, "device_text", "") or "")
        self._apply_outcomes(outcomes_from_bundle(result, self._rows()) if self._native
                             else outcomes_from_result(result, getattr(self._run, "measures", None), getattr(self._run, "summary", None)))
        first = next((r for r, _x in self._active_flags()), None)
        self._set(running=False, done=True, stage=4, p=1.0, page=s["page"] if s["hidden"] else "rev", sel=first["path"] if first else "", ranked=ranked, eyesRan=eyes)
        self._review_top, self._review_top_rev = 0, self._review_top_rev + 1
        self._identify_report()                     # a new report: the review of it starts fresh and is kept under its own identity
        self.runFinished.emit()
        self._maybe_start_face()
        if self._toasts is not None and s["hidden"]:
            self._toasts.push("success", "The analysis has finished", f"{len(self._active_flags())} frames are flagged.", "Review", self.openCull)

    def _run_failed(self, message: str) -> None:
        if not self._stale_run():
            self._fail(message)

    def _fail(self, message: str) -> None:
        self._real = False
        self._face_wanted = False
        self._set(running=False, done=False, page="prep", hidden=False, stage=0, p=0.0)
        if self._toasts is not None:
            self._toasts.push("error", "The analysis could not finish", message)

    def _run_cancelled(self) -> None:
        if self._stale_run():
            return
        self._real = False
        self._face_wanted = False
        self._set(running=False, done=False, page="prep", hidden=False, stage=0, p=0.0)

    def _apply_outcomes(self, outcomes: dict) -> None:
        """What the cascade decided becomes the window's flags, stacks and suggestions."""
        rows = self._rows()
        self._outcomes = outcomes
        self._flags = {path: reason for path, o in outcomes.items() if (reason := reason_of(o))}
        self._picks = {path for path, o in outcomes.items() if o.role == "pick"}
        self._stacks = stacks_of(rows, outcomes)
        self._times = {}
        self._times_started = False
        self._real = True

    # -- results saved with the folder -------------------------------------------------------------------------------------------
    def _folder_changed(self) -> None:
        """A folder was opened: forget the last folder's results and look for ones saved beside this folder."""
        folder_now = self._photos.folder_dir()
        same_folder, self._folder_seen = folder_now == getattr(self, "_folder_seen", None), folder_now
        if self._s["running"]:
            if same_folder:
                return                                  # the open folder was only read again (a refresh): the analysis of it carries on
            self._run.cancel()
        if self._review_timer.isActive():           # the folder being left: its last change is written under its own name first
            self._review_timer.stop()
            self._write_review(wait=True, folder=getattr(self, "_review_folder", ""))
        self._token += 1
        token = self._token
        self._face_wanted = False
        self._run_notes, self._extra_notes, self._run_device = [], {}, ""
        self._real, self._outcomes, self._picks, self._flags, self._stacks = False, {}, set(), {}, []
        self._review_id, self._review_pending, self._review_top, self._review_folder = "", None, 0, folder_now
        self._set(done=False, running=False, page="prep", restored={}, applied=None, sel="", filter="all", sort="stack", ranked=False, stage=0, p=0.0)
        folder = self._photos.folder_dir()
        rows = list(self._photos.all_rows())
        if not folder or not rows:
            return

        import threading

        def work() -> None:
            from .ai_scores import load_bundle_shared

            bundle = load_bundle_shared(folder)             # the inspector's AI tab asks for the same report: it is read once for both
            note = str((getattr(bundle, "summary", None) or {}).get("note") or "") if bundle is not None else ""
            if bundle is not None:
                from .. import cull_review_store

                identity = cull_review_store.report_identity(folder)
                self._reviewLoaded.emit(token, identity, cull_review_store.load(folder, identity))      # before the results: it is applied with them
            self._savedLoaded.emit(token, outcomes_from_bundle(bundle, rows) if bundle is not None else {}, note)

        threading.Thread(target=work, name="qml-cull-saved", daemon=True).start()

    def _saved_arrived(self, token: int, outcomes: dict, note: str = "") -> None:
        if token != self._token or self._s["running"] or not outcomes:
            return
        self._run_notes = [note] if note else []
        self._apply_outcomes(outcomes)
        self._set(done=True, page="prep", stage=4, p=1.0, ranked=any(o.ranked for o in outcomes.values()), eyesRan=any("blink" in o.flags for o in outcomes.values()))
        self._adopt_review()

    @Slot()
    def cancelRun(self) -> None:
        if self._run is not None and self._run.running:
            self._run.cancel()                          # the window goes back to Prepare when the run says it has stopped
            return
        self._timer.stop()
        self._set(running=False, page="prep", hidden=False, stage=0, p=0.0)

    @property
    def analyzing(self) -> bool:
        return bool(self._s["running"])

    aiState = Property(int, lambda self: 1 if self._s["running"] else (2 if self._s["done"] else 0), notify=gridChanged)

    # -- review ------------------------------------------------------------------------------------------------------------------
    @Slot(str)
    def setFilter(self, key: str) -> None:
        self._set(filter=key)

    @Slot(str)
    def setReviewSort(self, key: str) -> None:
        if key in ("stack", "reason"):
            self._set(sort=key)

    @Slot(str)
    def pick(self, path: str) -> None:
        self._set(sel=path)

    @Slot()
    def toggleRestore(self) -> None:
        path = self._s["sel"]
        if path and self._flags.get(path):
            r = dict(self._s["restored"])
            r[path] = not r.get(path)
            self._set(restored=r)

    @Slot(str, result=int)
    def rowOf(self, path: str) -> int:
        for i in range(self._photos.shown):
            if self._photos.get(i).get("path") == path:
                return i
        return -1

    @Slot()
    def toApply(self) -> None:
        self._set(page="apply")

    @Slot()
    def toReview(self) -> None:
        self._set(page="rev")

    @Slot()
    def rerun(self) -> None:
        self._set(page="prep", done=False)

    @Slot(str)
    def setAct(self, key: str) -> None:
        self._set(act=key)

    @Slot(str)
    def toggleInc(self, reason: str) -> None:
        inc = dict(self._s["inc"])
        inc[reason] = not inc.get(reason)
        self._set(inc=inc)

    @Slot()
    def apply(self) -> None:
        if self._apply_job is not None:
            return
        s = self._s
        ids = self._apply_ids()
        if s["act"] == "none":
            self._set(page="rev")
            return
        if s["act"] == "bin" and self._files is not None and self._real:
            entry = self._files.trashPaths(ids, "the analysis's flagged frames")      # one step on the undo list, with its toast
            self._set(applied={"ids": ids, "prev": {}, "act": "bin", "entry": entry}, page="done")
            return
        wanted = set(ids)
        tasks = [r["path"] for r in self._photos.all_rows() if r["path"] in wanted and r["decision"] != "rej"]
        self._apply_job = {"ids": ids, "tasks": tasks, "pos": 0, "prev": {}, "act": s["act"]}
        self.applyingChanged.emit()
        # Let the busy overlay paint before any annotations are queued.
        self._apply_timer.start(40)

    applying = Property(bool, lambda self: self._apply_job is not None, notify=applyingChanged)
    applyProgress = Property(str, lambda self: (f"{self._apply_job['pos']} of {len(self._apply_job['tasks'])} photos"
                                               if self._apply_job else ""), notify=applyingChanged)

    def _apply_next(self, schedule=True) -> None:
        job = self._apply_job
        if job is None:
            return
        end = min(len(job["tasks"]), job["pos"] + 32)
        values = {path: "rej" for path in job["tasks"][job["pos"]:end]}
        job["prev"].update(self._photos.update_decision_values(values, publish=False))
        job["pos"] = end
        if end < len(job["tasks"]):
            self.applyingChanged.emit()
            if schedule:
                self._apply_timer.start(8)
            return
        self._apply_timer.stop()
        previous = dict(job["prev"])

        def undo() -> bool:
            # Do not overwrite a decision made after the apply operation.
            restore = {r["path"]: previous[r["path"]] for r in self._photos.all_rows()
                       if r["path"] in previous and r["decision"] == "rej"}
            self._photos.update_decision_values(restore)
            return True

        entry = self._photos.push_undo(f"Reject {len(previous)} photos", undo) if previous else 0
        if previous:
            self._photos.publish_decision_values()
        self._apply_job = None
        self._set(applied={"ids": job["ids"], "prev": previous, "act": job["act"], "entry": entry}, page="done")
        self.applyingChanged.emit()

    @Slot()
    def undo(self) -> None:
        if self._apply_job is not None:
            return
        a = self._s["applied"]
        if not a:
            return
        if "entry" in a:
            if a["entry"]:
                self._photos.undo_entry(a["entry"])
            self._set(applied=None, page="rev")
            return
        for i in range(self._photos.shown):
            d = self._photos.get(i)
            path = d.get("path")
            if path in a["ids"] and d.get("decision") == "rej" and a["prev"].get(path, "") != "rej":
                self._photos.setDecision(i, "rej")           # toggles it off
                if a["prev"].get(path):
                    self._photos.setDecision(i, a["prev"][path])
        self._set(applied=None, page="rev")

    # -- test hook: the mockup's scenes -------------------------------------------------------------------------------------------
    @Slot(str)
    def scene(self, name: str) -> None:
        if self._run is not None and self._run.running:
            return  # a delayed capture preset must not reset a live analysis
        if not self._memory:
            return  # the scenes are the sample page's: on a real folder they would show invented flags and write real Reject decisions
        self._timer.stop()
        self._install.stop()
        cpu = self._s["cpuDefault"]
        self._s = self._defaults(cpu)
        self._build_stacks()
        gpu = {"gpu": True, "models": {"quality": True, "appeal": True}}
        base = {"window": "cull", "page": "rev", "done": True, "stage": 4, "p": 1.0, "eyesRan": True}
        scenes = {
            "cu-prep": {"window": "cull"}, "cu-missing": {"window": "cull", "rt": "missing"}, "cu-installing": {"window": "cull", "rt": "installing", "rtp": 0.46},
            "cu-error": {"window": "cull", "rt": "error", "vcOld": True}, "cu-gpu": dict({"window": "cull", "rank": True}, **gpu), "cu-cpu": {"window": "cull", "cpuAsk": True},
            "cu-tune": {"window": "cull", "tune": True}, "cu-run": {"window": "cull", "page": "run", "running": True, "stage": 1, "p": 0.62},
            "cu-mini": {"running": True, "hidden": True, "stage": 1, "p": 0.62}, "cu-review": base, "cu-eyes": dict(base, filter="blink"),
            "cu-ranked": dict(base, ranked=True, rank=True, **gpu), "cu-restored": dict(base), "cu-apply": dict(base, page="apply"), "cu-bin": dict(base, page="apply", act="bin"),
            "cu-done": dict(base, page="done"), "cu-grid": {"done": True, "eyesRan": True}, "ac-ready": dict({"window": "center"}, **gpu),
            "ac-fresh": {"window": "center", "rt": "missing", "runs": False, "models": {"quality": False, "appeal": False}}, "ac-error": {"window": "center", "rt": "error", "vcOld": True},
        }
        self._s.update(scenes.get(name, {}))
        if self._memory:                       # the mockup's scenes start with these frames undecided
            for i in range(self._photos.shown):
                d = self._photos.get(i)
                if d.get("name") in _MOCK_FLAGS and d.get("decision"):
                    self._photos.setDecision(i, d["decision"])
        if self._s["done"]:
            self._assign_flags()
            flagged = [r for r, _x in self._active_flags()]
            pick = {"cu-eyes": "DSC_4226", "cu-ranked": "DSC_4203", "cu-restored": "DSC_4210"}.get(name)
            first = next((r for r in self._rows() if r["name"] == pick), None) if pick else (flagged[0] if flagged else None)
            if first:
                self._s["sel"] = first["path"]
            if name == "cu-restored" and first:
                self._s["restored"] = {first["path"]: True}
            if name == "cu-done":
                ids = [r["path"] for r in flagged if self._flags[r["path"]] in REJECTS]
                self._s["applied"] = {"ids": ids, "prev": {}, "act": "reject"}
                for i in range(self._photos.shown):
                    if self._photos.get(i).get("path") in ids:
                        self._photos.setDecision(i, "rej")
        self._rebuild()
