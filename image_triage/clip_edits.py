"""A video clip's edits, kept with the clip until they are saved into it (Save options in the viewer's Frames mode).

Two kinds, both made in the ordinary editor:

- the clip's **look**: global adjustments for every frame. It is edited on whichever frame is on show (``look-<ms>.tif``) and kept in
  ``look.json``, so it can be edited again on any other frame and is the same everywhere.
- **frame edits**: one frame edited on its own (``frame-<ms>.tif``, keyed by its time in ms), masks and retouching included. A frame
  edit starts from the look and replaces it on that frame.

The frames are full-size TIFFs in a folder of the clip's own in the app's data (``workspace``), with their recipes beside them where
the editor keeps every photo's (``photocraft_bridge.recipe_path``), so nothing of this shows in the clip's folder or in the grid.
Saving the clip (``qml_shell/clip_look.py``) writes the look on every frame and each frame edit on its frame.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
from pathlib import Path

LOOK_FILE = "look.json"
META_FILE = "clip.json"
# What a frame edit cannot take into a clip: what needs files of its own (Light Depth's depth map, AI Denoise's companion) or changes
# the frame's size (crop, Super Resolution); the frames of a video keep one size.
FRAME_LEFT_OUT = ("lightDepth", "atmosphere", "bokeh", "hostCrop", "aiDenoise", "superResolution")
_FRAME_NAME = re.compile(r"^(look|frame)-(\d+)\.tif$", re.IGNORECASE)


def edits_root() -> Path:
    """Where the clips' working frames are, by its real path: Python from the Microsoft Store writes what goes to AppData into a
    folder of its own, which the editor's worker (another program, given these paths) does not see under the AppData name."""
    from .scan_cache import app_data_root

    root = app_data_root() / "clip_edits"
    root.mkdir(parents=True, exist_ok=True)
    return Path(os.path.realpath(root))


def workspace(clip: str) -> Path:
    key = hashlib.sha1(os.path.normcase(os.path.abspath(clip)).encode("utf-8", "surrogatepass")).hexdigest()[:20]
    return edits_root() / key


def _ensure(clip: str) -> Path:
    folder = workspace(clip)
    folder.mkdir(parents=True, exist_ok=True)
    meta = folder / META_FILE
    if not meta.is_file():
        meta.write_text(json.dumps({"clip": os.path.abspath(clip)}), encoding="utf-8")
    return folder


def clip_of(path: str) -> str:
    """The clip a working frame belongs to, or "" for any other file."""
    if not path:
        return ""
    folder = Path(path).parent
    try:
        if os.path.normcase(str(folder.parent)) != os.path.normcase(str(edits_root())) or not _FRAME_NAME.match(Path(path).name):
            return ""
        return str(json.loads((folder / META_FILE).read_text(encoding="utf-8")).get("clip") or "")
    except (OSError, ValueError):
        return ""


def scope_of(path: str) -> str:
    """"clip" for the look's working frame, "frame" for a frame edited on its own, "" for anything else."""
    found = _FRAME_NAME.match(Path(path).name) if clip_of(path) else None
    return ("clip" if found.group(1).lower() == "look" else "frame") if found else ""


def ms_of(path: str) -> int:
    found = _FRAME_NAME.match(Path(path).name)
    return int(found.group(2)) if found else -1


def changes(settings: dict | None) -> dict:
    """The settings that change anything (the editor's defaults left out)."""
    from .qml_shell.raw_editor import DEFAULTS

    return {key: value for key, value in (settings or {}).items() if key in DEFAULTS and value != DEFAULTS[key]}


def look(clip: str) -> dict:
    try:
        data = json.loads((workspace(clip) / LOOK_FILE).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def set_look(clip: str, settings: dict) -> None:
    folder = _ensure(clip)
    part = folder / (LOOK_FILE + ".part")
    part.write_text(json.dumps(changes(settings)), encoding="utf-8")
    os.replace(part, folder / LOOK_FILE)


def _recipe_of(image: Path) -> dict:
    from . import light_depth, photocraft_bridge as bridge

    recipe = bridge.load_recipe(str(image))
    return light_depth.strip_legacy(dict(recipe["cameraRaw"])) if recipe and isinstance(recipe.get("cameraRaw"), dict) else {}


def _write_recipe(image: Path, settings: dict) -> None:
    from . import photocraft_bridge as bridge

    target = bridge.recipe_path(str(image))
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps({"version": bridge.RECIPE_VERSION, "cameraRaw": settings}), encoding="utf-8")


def _remove_frame(image: Path) -> None:
    from . import photocraft_bridge as bridge

    for path in (image, bridge.recipe_path(str(image))):
        try:
            path.unlink()
        except OSError:
            pass


def frame_edits(clip: str) -> dict[int, dict]:
    """Each frame edited on its own, by its time in ms: its settings (those that change anything), when it changes anything."""
    folder = workspace(clip)
    found: dict[int, dict] = {}
    if not folder.is_dir():
        return found
    for image in folder.glob("frame-*.tif"):
        settings = changes(_recipe_of(image))
        if settings and settings != look(clip):
            found[ms_of(str(image))] = settings
    return found


def settings_at(clip: str, ms: float, frame_ms: float) -> dict:
    """The edit on the frame on show at ``ms``: that frame's own when it has one, else the clip's look."""
    for at, settings in frame_edits(clip).items():
        if at - 1 <= ms < at - 1 + max(1.0, frame_ms):
            return settings
    return look(clip)


def give_edit(photo: str, settings: dict) -> None:
    """A frame saved as a photo takes its edit with it, as that photo's own (still editable) edit."""
    if changes(settings):
        _write_recipe(Path(photo), changes(settings))


def summary(clip: str) -> dict:
    """For the Clip panel: whether the clip has a look, which frames are edited on their own."""
    frames = sorted(frame_edits(clip))
    return {"look": bool(look(clip)), "frames": frames, "any": bool(look(clip)) or bool(frames)}


def prepare(clip: str, ms: int, scope: str, image=None) -> str:
    """The working frame to open in the editor: the frame at ``ms`` (``image``, or read from the clip), as a full-size TIFF, with the
    look (scope "clip") or that frame's edit (scope "frame": its own when it has one, else the look to start from) as its recipe."""
    from .video import grab_frame

    folder = _ensure(clip)
    name = f"{'look' if scope == 'clip' else 'frame'}-{int(ms)}.tif"
    target = folder / name
    if scope == "clip":
        for old in folder.glob("look-*.tif"):            # one working frame for the look: where it was edited last does not matter
            if old.name != name:
                _remove_frame(old)
    if not target.is_file():
        if image is None:
            grabbed = grab_frame(clip, int(ms), longest=0)
            if grabbed.image.isNull():
                raise OSError(grabbed.info.error or "The frame could not be read from the clip.")
            image = grabbed.image
        part = target.with_name(target.stem + ".part.tif")
        if not image.save(str(part), "TIFF"):
            raise OSError("The frame could not be written for the editor.")
        os.replace(part, target)
        _write_recipe(target, dict(look(clip)))
    elif scope == "clip":
        _write_recipe(target, dict(look(clip)))          # the look as it is now (it may have been changed on another frame)
    return str(target)


def edited(path: str, settings: dict | None = None) -> bool:
    """A working frame's edit was saved: for the look's frame, it becomes the clip's look. True when ``path`` is a clip's frame."""
    clip = clip_of(path)
    if not clip:
        return False
    if scope_of(path) == "clip":
        set_look(clip, settings if settings is not None else _recipe_of(Path(path)))
    return True


def keep(path: str, settings: dict) -> bool:
    """Done in the editor on a working frame: its settings are kept here (the look's frame: as the clip's look; a frame: as that
    frame's edit), not saved as a picture, which a clip has no use for. True when ``path`` is a clip's frame."""
    clip = clip_of(path)
    if not clip:
        return False
    _write_recipe(Path(path), changes(settings))
    if scope_of(path) == "clip":
        set_look(clip, settings)
    return True


def clear(clip: str) -> None:
    shutil.rmtree(workspace(clip), ignore_errors=True)


def clear_frame(clip: str, ms: int) -> None:
    _remove_frame(workspace(clip) / f"frame-{int(ms)}.tif")


def frame_settings(settings: dict) -> dict:
    """What a frame edit takes into the clip (``FRAME_LEFT_OUT`` left out)."""
    return {key: value for key, value in settings.items() if key not in FRAME_LEFT_OUT}
