"""A clip's edits (clip_edits.py) and saving them into it (clip_look.py): its look on every frame, a frame's own edit on that frame,
written with the clip's sound beside it (Save as copy) or as the clip itself (Save)."""
from __future__ import annotations

import os
import shutil
import time
from pathlib import Path

import pytest

from test_qml_shell import pump, qapp  # noqa: F401

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def test_what_belongs_to_one_frame_is_left_out_of_a_clips_look():
    from image_triage.qml_shell.clip_look import clip_settings

    kept, dropped = clip_settings({
        "exposure": 0.5, "contrast": 12, "masks": [{"kind": "brush"}], "retouch": [], "hostCrop": {"x": 0.1, "y": 0, "w": 0.8, "h": 1, "angle": 0},
        "aiDenoise": {"enabled": False, "amount": 50.0}, "pointCurve": [[0, 0], [255, 255]],
    })
    assert kept == {"exposure": 0.5, "contrast": 12, "pointCurve": [[0, 0], [255, 255]]}
    assert dropped == ["masks", "the crop"], "only what is in use is named (empty retouching and AI Denoise off are not)"


def test_a_clips_edits_live_out_of_its_folder_and_a_frame_starts_from_the_look(qapp, tmp_path, monkeypatch):
    from image_triage import clip_edits, photocraft_bridge as bridge

    monkeypatch.setattr(clip_edits, "edits_root", lambda: tmp_path / "edits")
    clip = str(shutil.copy(FIXTURES / "clip_landscape.mp4", tmp_path / "C0042.MP4"))
    look_frame = clip_edits.prepare(clip, 500, "clip")
    assert Path(look_frame).parent.parent == tmp_path / "edits" and sorted(os.listdir(tmp_path)) == ["C0042.MP4", "edits"], "nothing beside the clip"
    assert clip_edits.clip_of(look_frame) == os.path.abspath(clip) and clip_edits.scope_of(look_frame) == "clip"
    assert clip_edits.summary(clip) == {"look": False, "frames": [], "any": False}

    # the editor saves the look frame's edit (as it does any photo's): it is the clip's look
    recipe = bridge.recipe_path(look_frame)
    recipe.write_text('{"version": %d, "cameraRaw": {"exposure": 0.6, "masks": []}}' % bridge.RECIPE_VERSION, encoding="utf-8")
    assert clip_edits.edited(look_frame)
    assert clip_edits.look(clip) == {"exposure": 0.6} and clip_edits.summary(clip)["look"]

    # a frame on its own starts from the look; until it changes something more it is no edit of its own
    frame = clip_edits.prepare(clip, 1043, "frame")
    assert clip_edits.scope_of(frame) == "frame" and clip_edits.ms_of(frame) == 1043
    assert bridge.load_recipe(frame)["cameraRaw"] == {"exposure": 0.6}
    assert clip_edits.frame_edits(clip) == {}
    bridge.recipe_path(frame).write_text('{"version": %d, "cameraRaw": {"exposure": 0.6, "contrast": 30}}' % bridge.RECIPE_VERSION, encoding="utf-8")
    assert clip_edits.frame_edits(clip) == {1043: {"exposure": 0.6, "contrast": 30}}
    assert clip_edits.summary(clip) == {"look": True, "frames": [1043], "any": True}

    # the look edited again on another frame: one working frame for it, with the look as it is now
    again = clip_edits.prepare(clip, 1500, "clip")
    assert not Path(look_frame).exists() and bridge.load_recipe(again)["cameraRaw"] == {"exposure": 0.6}
    clip_edits.clear(clip)
    assert clip_edits.summary(clip)["any"] is False and not clip_edits.workspace(clip).exists()


def test_done_keeps_a_clips_edit_with_it_without_saving_a_picture(qapp, tmp_path, monkeypatch):
    from image_triage import clip_edits, photocraft_bridge as bridge

    monkeypatch.setattr(clip_edits, "edits_root", lambda: tmp_path / "edits")
    clip = str(shutil.copy(FIXTURES / "clip_landscape.mp4", tmp_path / "C0042.MP4"))
    look_frame = clip_edits.prepare(clip, 500, "clip")
    assert clip_edits.keep(look_frame, {"exposure": 1.2, "contrast": 0})
    assert clip_edits.look(clip) == {"exposure": 1.2} and bridge.load_recipe(look_frame)["cameraRaw"] == {"exposure": 1.2}
    frame = clip_edits.prepare(clip, 1043, "frame")
    assert clip_edits.keep(frame, {"exposure": 1.2, "saturation": -40})
    assert clip_edits.frame_edits(clip) == {1043: {"exposure": 1.2, "saturation": -40}} and clip_edits.look(clip) == {"exposure": 1.2}
    assert not clip_edits.keep(str(tmp_path / "C0042.MP4"), {"exposure": 1}), "any other file is the editor's own to save"
    assert not list(tmp_path.glob("*.jpg")) and not (tmp_path / ".image_triage_edits").exists(), "no picture made of it"


def test_a_frame_saved_as_a_photo_takes_its_edit_with_it(qapp, tmp_path, monkeypatch):
    from image_triage import clip_edits, photocraft_bridge as bridge

    monkeypatch.setattr(clip_edits, "edits_root", lambda: tmp_path / "edits")
    clip = str(shutil.copy(FIXTURES / "clip_landscape.mp4", tmp_path / "C0042.MP4"))
    clip_edits.set_look(clip, {"exposure": 0.8})
    frame = clip_edits.prepare(clip, 501, "frame")
    clip_edits.keep(frame, {"exposure": -2})
    assert clip_edits.settings_at(clip, 501, 41.7) == {"exposure": -2} and clip_edits.settings_at(clip, 530, 41.7) == {"exposure": -2}
    assert clip_edits.settings_at(clip, 1500, 41.7) == {"exposure": 0.8}, "anywhere else: the look"
    photo = tmp_path / "C0042_frame0036.jpg"
    photo.write_bytes(b"")
    clip_edits.give_edit(str(photo), clip_edits.settings_at(clip, 1500, 41.7))
    assert bridge.load_recipe(str(photo))["cameraRaw"] == {"exposure": 0.8}, "the photo's own edit, to change later"


def test_a_looks_color_table_reads_back_what_it_was_given():
    from PySide6.QtGui import QImage

    from image_triage import clip_lut

    picture = clip_lut.identity_picture()
    assert picture.width() == picture.height() <= 4096, "square, as the worker develops at most 4096 pixels across"
    table = clip_lut.table_from(picture)
    assert table == clip_lut.identity_table()
    frame = QImage(str(FIXTURES / "landscape.jpg")) if (FIXTURES / "landscape.jpg").exists() else picture
    frame = frame.scaled(120, 80).convertToFormat(QImage.Format.Format_RGB888)
    assert abs(clip_lut._array(clip_lut.apply(table, frame)).astype(int) - clip_lut._array(frame).astype(int)).max() <= 1, \
        "the identity table leaves a frame as it is"
    assert clip_lut.table_settings({"exposure": 1, "clarity": 30, "masks": [1], "sharpenAmount": 40, "hslSat": [1]}) == \
        {"exposure": 1, "hslSat": [1]}, "what acts on neighbors or on a part of the frame is no table's"


@pytest.mark.skipif(not os.environ.get("IMAGE_TRIAGE_RAW_PREVIEW_EXE") and not Path(
    r"K:\Builds\ImageTriage\release-3.1.2\raw-preview\image-triage-raw-preview.exe").is_file(),
    reason="needs the editor's native worker (image-triage-raw-preview)")
def test_a_looks_color_table_matches_the_editor_on_a_frame(qapp, tmp_path):
    from PySide6.QtGui import QColor, QImage

    from image_triage import clip_lut
    from image_triage.qml_shell.raw_preview import Connection

    connection = Connection(_worker())
    try:
        frame = QImage(160, 90, QImage.Format.Format_RGB888)
        for y in range(90):
            for x in range(160):
                frame.setPixelColor(x, y, QColor.fromRgb(x * 255 // 159, y * 255 // 89, (x + y) % 256))
        frame.save(str(tmp_path / "frame.tif"), "TIFF")
        settings = {"exposure": 1.0, "contrast": 30, "temperature": 20}
        table = clip_lut.develop_table(connection, settings, str(tmp_path))
        connection.call({"revision": 1, "quality": "settled", "op": "open", "path": str(tmp_path / "frame.tif"), "edge": 160,
                         "recipe": {"version": 1, "cameraRaw": {}}})
        want = connection.call({"revision": 1, "quality": "settled", "op": "render", "recipe": {"version": 1, "cameraRaw": settings}})[1]
        error = abs(clip_lut._array(clip_lut.apply(table, frame)).astype(int) - clip_lut._array(want).astype(int))
        assert error.mean() < 1.5, error.mean()
    finally:
        connection.close()


def _worker():
    for candidate in (os.environ.get("IMAGE_TRIAGE_RAW_PREVIEW_EXE", ""),
                      r"K:\Builds\ImageTriage\release-3.1.2\raw-preview\image-triage-raw-preview.exe"):
        if candidate and Path(candidate).is_file():
            return candidate
    return ""


def _mean(image_path) -> float:
    from PIL import Image, ImageStat

    return ImageStat.Stat(Image.open(image_path).convert("L")).mean[0]


@pytest.mark.skipif(not _worker(), reason="needs the editor's native worker (image-triage-raw-preview)")
def test_saving_writes_the_look_on_every_frame_and_a_frames_own_edit_on_it(qapp, tmp_path, monkeypatch):
    from image_triage import clip_edits, video
    from image_triage.qml_shell import clips as clips_module
    from image_triage.qml_shell.clips import ClipService
    from image_triage.video_index import read_index

    monkeypatch.setenv("IMAGE_TRIAGE_RAW_PREVIEW_EXE", _worker())
    monkeypatch.setattr(clip_edits, "edits_root", lambda: tmp_path / "edits")
    monkeypatch.setattr(video, "_CACHE", video.ClipInfoCache(tmp_path / "info.json"))
    binned = tmp_path / "bin"
    binned.mkdir()
    def recycle(path):                                               # as QFile.moveToTrash: False when the file is held open
        try:
            return bool(shutil.move(path, binned / Path(path).name))
        except OSError:
            return False

    monkeypatch.setattr(clips_module, "_recycle", recycle)
    clip = str(shutil.copy(FIXTURES / "clip_landscape.mp4", tmp_path / "C0042.MP4"))
    video.info_cache().put(clip, video.probe(clip))
    service = ClipService()
    clip_edits.set_look(clip, {"exposure": 0.8})
    frame = clip_edits.prepare(clip, 501, "frame")                   # frame 12 (41.7 ms a frame): very dark, on its own
    from image_triage import photocraft_bridge as bridge
    bridge.recipe_path(frame).write_text('{"version": %d, "cameraRaw": {"exposure": -3}}' % bridge.RECIPE_VERSION, encoding="utf-8")
    assert service.edits(clip)["frames"] == [501]

    made, saved, failed = [], [], []
    service.lookMade.connect(lambda _clip, path, note: made.append(path))
    service.editSaved.connect(lambda _clip, path, note: saved.append(path))
    service.lookFailed.connect(failed.append)

    def wait(done, seconds=60):
        end = time.monotonic() + seconds
        while not done() and not failed and time.monotonic() < end:
            pump(qapp, 0.05)
        assert not failed, failed

    service.saveEdited(clip, 0, 0, False)                            # Save as copy
    wait(lambda: made)
    copy = made[0]
    assert Path(copy) == tmp_path / "C0042_edit.MP4" and read_index(copy).frame_count == read_index(clip).frame_count
    original = tmp_path / "f_orig.png"
    video.grab_frame(clip, 1500).image.save(str(original))
    for ms, name in ((1500, "look"), (501, "own")):
        video.grab_frame(copy, ms).image.save(str(tmp_path / f"{name}.png"))
    assert _mean(tmp_path / "look.png") > _mean(original) + 5, "the look brightens every frame"
    video.grab_frame(clip, 501).image.save(str(tmp_path / "orig12.png"))
    assert _mean(tmp_path / "own.png") < _mean(tmp_path / "orig12.png") - 5, "frame 12 has its own (dark) edit instead"
    assert service.edits(clip)["any"], "a copy leaves the edits with the clip"

    service.saveEdited(clip, 0, 0, True)                             # Save: into the clip itself
    wait(lambda: saved)
    assert saved[0] == clip and (binned / "C0042.MP4").is_file()
    assert read_index(clip).frame_count == 47 and not list(tmp_path.glob("*.saving-*"))
    assert service.edits(clip)["any"] is False, "the edits are in the clip now"
    assert service.property("replacing") == "" and not service.property("looking")
