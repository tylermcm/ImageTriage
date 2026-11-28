"""A video clip in the library's viewer: it plays on the stage, opens paused, has a transport row above the filmstrip, steps frames,
and lets go of the file (no sound left playing) when the viewer moves to a photo or closes."""
from __future__ import annotations

import shutil
from pathlib import Path

from PySide6.QtCore import QObject, QPointF, Qt
from PySide6.QtTest import QTest

from test_qml_shell import _load_main, pump, qapp  # noqa: F401

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def rows(tmp_path):
    from PIL import Image

    clip = shutil.copy(FIXTURES / "clip_landscape.mp4", tmp_path / "C0042.MP4")
    photo = tmp_path / "DSC_0001.jpg"
    Image.new("RGB", (64, 48), "teal").save(photo)
    base = {"decision": "", "rating": 0, "ai": -1, "raw": False}
    return [dict(base, path=str(clip), name="C0042.MP4", ext="MP4", video=True), dict(base, path=str(photo), name="DSC_0001.jpg", ext="JPG", video=False)]


def find(window, name):
    stack = [window.contentItem()]
    while stack:
        item = stack.pop()
        if item.objectName() == name:
            return item
        stack.extend(item.childItems())
    return None


def wait(qapp, condition, seconds=8.0):
    import time

    end = time.monotonic() + seconds
    while time.monotonic() < end:
        pump(qapp, 0.05)
        if condition():
            return True
    return False


def test_a_clip_plays_in_the_viewer_with_its_own_transport(qapp, tmp_path):
    engine, window, warnings = _load_main(qapp, tmp_path)
    try:
        photos = engine.rootContext().contextProperty("photos")
        photos.setRows(rows(tmp_path), str(tmp_path))
        window.setWidth(1440)
        window.setHeight(900)
        window.show()
        popout = engine.rootContext().contextProperty("popout")
        popout.open(0)
        viewer = window.findChild(QObject, "viewer")
        stage = window.findChild(QObject, "videoStage")
        assert wait(qapp, lambda: stage.property("ready")), "the clip loads"
        assert wait(qapp, lambda: stage.isVisible()), "on the stage once the viewer has opened"
        assert viewer.property("isClip") and not stage.property("playing"), "it opens paused"
        transport = find(window, "viewerClipTransport")
        assert transport is not None and transport.isVisible()
        assert not find(window, "viewerZoomControls").isVisible(), "no zoom for a clip"
        assert 1900 <= stage.property("duration") <= 2100

        QTest.keyClick(window, Qt.Key_P)
        assert wait(qapp, lambda: stage.property("playing")), "P plays"
        QTest.keyClick(window, Qt.Key_P)
        assert wait(qapp, lambda: not stage.property("playing")), "and pauses"

        before = stage.property("position")
        QTest.keyClick(window, Qt.Key_Period)
        assert wait(qapp, lambda: stage.property("position") > before), ". steps a frame on"
        scrub = find(window, "viewerClipScrub")
        QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, scrub.mapToScene(QPointF(scrub.width() * 0.75, scrub.height() / 2)).toPoint())
        assert wait(qapp, lambda: abs(stage.property("position") - 0.75 * stage.property("duration")) < 120), "a click on the bar seeks"
        assert not stage.property("playing"), "a seek while paused stays paused"

        QTest.keyClick(window, Qt.Key_Right)                  # the next file, a photo: the clip is let go
        assert wait(qapp, lambda: not viewer.property("isClip"))
        assert stage.property("path") == "" and not transport.isVisible()
        assert not [w for w in warnings if "VideoStage" in w or "clipStage" in w or "ReferenceError" in w], warnings
    finally:
        window.close()
        engine.deleteLater()
        pump(qapp, 0.1)


def test_frames_mode_trims_with_handles_holds_for_single_frames_and_saves_a_frame(qapp, tmp_path, monkeypatch):
    from image_triage import video
    monkeypatch.setattr(video, "_CACHE", video.ClipInfoCache(tmp_path / "info.json"))
    engine, window, warnings = _load_main(qapp, tmp_path)
    try:
        photos = engine.rootContext().contextProperty("photos")
        clips = engine.rootContext().contextProperty("clips")
        clips.frameSaved.connect(photos.add_beside)
        data = rows(tmp_path)
        video.info_cache().put(data[0]["path"], video.probe(data[0]["path"]))
        photos.setRows(data, str(tmp_path))
        window.setWidth(1440)
        window.setHeight(900)
        window.show()
        popout = engine.rootContext().contextProperty("popout")
        popout.open(0)
        viewer = window.findChild(QObject, "viewer")
        stage = window.findChild(QObject, "videoStage")
        assert wait(qapp, lambda: stage.property("ready") and stage.isVisible())

        QTest.keyClick(window, Qt.Key_T)
        strip = window.findChild(QObject, "clipStrip")
        assert wait(qapp, lambda: strip.isVisible()), "T: the filmstrip becomes the whole clip"
        assert find(window, "viewerClipPanel").isVisible() and not find(window, "viewerActionBar").isEnabled()
        assert len([m for m in _all(window) if m.objectName() == "clipKeyframeMark"]) == 2, "the keyframes at 0 s and 1.001 s"
        duration = stage.property("duration")
        frame_ms = 1001 / 24

        # drag In to the middle: whole frames, and the stage shows the frame under the handle
        handle_in = find(window, "clipHandleIn")
        start = handle_in.mapToScene(QPointF(handle_in.width() / 2, handle_in.height() / 2)).toPoint()
        overview = find(window, "clipStripOverview")
        middle = overview.mapToScene(QPointF(overview.width() / 2, overview.height() / 2)).toPoint()
        QTest.mousePress(window, Qt.LeftButton, Qt.NoModifier, start)
        for step in range(1, 9):
            QTest.mouseMove(window, start + (middle - start) * step / 8)
            pump(qapp, 0.02)
        QTest.mouseRelease(window, Qt.LeftButton, Qt.NoModifier, middle)
        trim_in = viewer.property("trimIn")
        assert abs(trim_in - duration / 2) < 2 * frame_ms and abs(trim_in / frame_ms - round(trim_in / frame_ms)) < 0.01, trim_in
        assert wait(qapp, lambda: abs(stage.property("position") - trim_in) < frame_ms), "the stage is on the In frame"
        assert clips.trim(data[0]["path"])["in"] == round(trim_in)

        # hold Out still: single frames; a drag moves it a frame per tile; letting go zooms back out
        handle_out = find(window, "clipHandleOut")
        at = handle_out.mapToScene(QPointF(handle_out.width() / 2, handle_out.height() / 2)).toPoint()
        out_before = strip.property("outFrame")
        QTest.mousePress(window, Qt.LeftButton, Qt.NoModifier, at)
        assert wait(qapp, lambda: strip.property("holding") == "out", 2), "held still, the strip zooms to single frames"
        assert find(window, "clipStripFrames").isVisible()
        tile = strip.property("zoomTileShown")
        for step in range(1, 5):
            QTest.mouseMove(window, at - QPointF(tile * 2 * step / 4, 0).toPoint())
            pump(qapp, 0.03)
        QTest.mouseRelease(window, Qt.LeftButton, Qt.NoModifier, at - QPointF(tile * 2, 0).toPoint())
        assert strip.property("outFrame") == out_before - 2, "two tiles left: two frames earlier"
        assert strip.property("holding") == "" and find(window, "clipStripOverview").isVisible()

        # I and O at the playhead
        stage.seek(500)
        assert wait(qapp, lambda: abs(stage.property("position") - 500) < 50)
        QTest.keyClick(window, Qt.Key_I)
        assert abs(viewer.property("trimIn") - 11 * frame_ms) < 1, viewer.property("trimIn")

        # Save frame: a photo beside the clip, right after it in the grid
        stage.seek(1001 + 2)
        assert wait(qapp, lambda: viewer.property("frameNo") == 24)
        save = find(window, "viewerSaveFrame")
        QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, save.mapToScene(QPointF(save.width() / 2, save.height() / 2)).toPoint())
        saved = tmp_path / "C0042_frame0024.jpg"
        assert wait(qapp, lambda: photos.rowCount() == 3, 15), "the frame joins the grid"
        assert saved.is_file() and photos.get(1)["path"] == str(saved)
        from PIL import Image
        assert Image.open(saved).size == (160, 90), "full size"

        # Export trimmed copy: lossless, beside the clip, and into the grid after it
        clips.trimExported.connect(photos.add_beside)
        assert find(window, "viewerCut_fast").isVisible() and find(window, "viewerCut_exact").isVisible()
        exact = find(window, "viewerCut_exact")
        QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, exact.mapToScene(QPointF(exact.width() / 2, 12)).toPoint())
        assert clips.property("cutMode") == "exact"
        button = find(window, "viewerExportTrim")
        QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, button.mapToScene(QPointF(button.width() / 2, button.height() / 2)).toPoint())
        assert wait(qapp, lambda: photos.rowCount() == 4, 15), "the trimmed copy joins the grid"
        assert (tmp_path / "C0042_trim.MP4").is_file() and photos.get(2)["path"] == str(tmp_path / "C0042_trim.MP4"), "after the clip and its saved frame"

        QTest.keyClick(window, Qt.Key_Escape)
        assert wait(qapp, lambda: not strip.isVisible()), "Esc: back to the files"
        assert viewer.property("shown") and not viewer.property("framing")
        assert not [w for w in warnings if "ClipStrip" in w or "clipStrip" in w or "clipPanel" in w or "ReferenceError" in w or "TypeError" in w], warnings
    finally:
        engine.rootContext().contextProperty("clips").flush()
        window.close()
        engine.deleteLater()
        pump(qapp, 0.1)


def _all(window):
    stack = [window.contentItem()]
    while stack:
        item = stack.pop()
        yield item
        stack.extend(item.childItems())
