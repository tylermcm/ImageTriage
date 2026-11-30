"""A video clip in the library's viewer: it plays on the stage, opens paused, has a transport row above the filmstrip, steps frames,
and lets go of the file (no sound left playing) when the viewer moves to a photo or closes."""
from __future__ import annotations

import shutil
from pathlib import Path

from PySide6.QtCore import Q_ARG, QMetaObject, QObject, QPointF, Qt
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

        # Frames mode is the clip: Right and Left step a frame, not to the next file
        row = popout.property("row")
        before = viewer.property("frameNo")
        QTest.keyClick(window, Qt.Key_Right)
        assert wait(qapp, lambda: viewer.property("frameNo") == before + 1), "Right: the next frame"
        QTest.keyClick(window, Qt.Key_Left)
        assert wait(qapp, lambda: viewer.property("frameNo") == before), "Left: the frame before"
        assert popout.property("row") == row and viewer.property("framing"), "still on the clip, still in Frames mode"

        # Save frame: a photo beside the clip, right after it in the grid
        stage.seek(1001 + 2)
        assert wait(qapp, lambda: viewer.property("frameNo") == 24)
        assert find(window, "viewerFilesButton").isVisible(), "the transport row's button is Files in Frames mode"
        assert strip.property("trackX") < 30, "no Files gutter: the strip has the whole width"
        save = find(window, "viewerClipPanelSaveFrame")
        scroll = find(window, "viewerClipPanelScroll")                   # the Clip panel scrolls: the button to the top of it
        scroll.setProperty("contentY", max(0, min(scroll.property("contentHeight") - scroll.height(), save.y() - 20)))
        pump(qapp, 0.1)
        QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, save.mapToScene(QPointF(save.width() / 2, save.height() / 2)).toPoint())
        saved = tmp_path / "C0042_frame0024.jpg"
        assert wait(qapp, lambda: photos.rowCount() == 3, 15), "the frame joins the grid"
        assert saved.is_file() and photos.get(1)["path"] == str(saved)
        from PIL import Image
        assert Image.open(saved).size == (160, 90), "full size"

        # Save options › Save as copy: lossless, beside the clip, and into the grid after it
        clips.trimExported.connect(photos.add_beside)
        scroll.setProperty("contentY", 0)
        pump(qapp, 0.1)
        assert find(window, "viewerCut_fast").isVisible() and find(window, "viewerCut_exact").isVisible()
        exact = find(window, "viewerCut_exact")
        QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, exact.mapToScene(QPointF(exact.width() / 2, 12)).toPoint())
        assert clips.property("cutMode") == "exact"
        click(window, find(window, "viewerSaveOptions"))
        assert wait(qapp, lambda: find(window, "viewerSaveAsCopy") is not None and find(window, "viewerSaveAsCopy").isVisible(), 3), "the menu opens"
        assert find(window, "viewerSaveInPlace").isEnabled(), "Save: the clip is trimmed"
        click(window, find(window, "viewerSaveAsCopy"))
        assert wait(qapp, lambda: photos.rowCount() == 4, 15), "the trimmed copy joins the grid"
        assert (tmp_path / "C0042_trim.MP4").is_file() and photos.get(2)["path"] == str(tmp_path / "C0042_trim.MP4"), "after the clip and its saved frame"

        pump(qapp, 0.3)
        focus = window.activeFocusItem()
        QTest.keyClick(window, Qt.Key_Escape)
        assert wait(qapp, lambda: not strip.isVisible()), ("Esc: back to the files", focus and focus.objectName(), focus and focus.metaObject().className())
        assert viewer.property("shown") and not viewer.property("framing")
        assert not [w for w in warnings if "ClipStrip" in w or "clipStrip" in w or "clipPanel" in w or "ReferenceError" in w or "TypeError" in w], warnings
    finally:
        engine.rootContext().contextProperty("clips").flush()
        window.close()
        engine.deleteLater()
        pump(qapp, 0.1)


def click(window, item):
    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, item.mapToScene(QPointF(item.width() / 2, item.height() / 2)).toPoint())


def test_save_trims_the_clip_itself_and_its_original_goes_to_the_recycle_bin(qapp, tmp_path, monkeypatch):
    from image_triage import video
    from image_triage.qml_shell import clips as clips_module

    monkeypatch.setattr(video, "_CACHE", video.ClipInfoCache(tmp_path / "info.json"))
    binned = tmp_path / "bin"
    binned.mkdir()
    monkeypatch.setattr(clips_module, "_recycle", lambda path: bool(shutil.move(path, binned / Path(path).name)))
    engine, window, warnings = _load_main(qapp, tmp_path)
    try:
        photos = engine.rootContext().contextProperty("photos")
        clips = engine.rootContext().contextProperty("clips")
        data = rows(tmp_path)
        clip = data[0]["path"]
        original = Path(clip).stat().st_size
        video.info_cache().put(clip, video.probe(clip))
        photos.setRows(data, str(tmp_path))
        window.setWidth(1440)
        window.setHeight(900)
        window.show()
        engine.rootContext().contextProperty("popout").open(0)
        viewer = window.findChild(QObject, "viewer")
        stage = window.findChild(QObject, "videoStage")
        assert wait(qapp, lambda: stage.property("ready") and stage.property("hasFrame")), "the clip shows a picture without a click"
        assert not stage.property("playing") and not stage.property("priming"), "and is paused on it"

        # the sound's slider: a click a quarter of the way along is a quarter loud; at its start, muted
        track = find(window, "viewerClipVolume")
        QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, track.mapToScene(QPointF(track.width() / 4, track.height() / 2)).toPoint())
        assert abs(stage.property("volume") - 0.25) < 0.05 and not stage.property("muted"), stage.property("volume")
        QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, track.mapToScene(QPointF(-4, track.height() / 2)).toPoint())
        assert stage.property("muted")

        QTest.keyClick(window, Qt.Key_T)
        assert wait(qapp, lambda: viewer.property("framing"))
        assert wait(qapp, lambda: find(window, "viewerSaveOptions").isVisible())
        click(window, find(window, "viewerSaveOptions"))
        assert wait(qapp, lambda: find(window, "viewerSaveInPlace") is not None, 3)
        assert not find(window, "viewerSaveInPlace").isEnabled(), "nothing trimmed: nothing to save"
        QTest.keyClick(window, Qt.Key_Escape)
        pump(qapp, 0.2)

        QMetaObject.invokeMethod(viewer, "setTrim", Q_ARG("QVariant", 1001), Q_ARG("QVariant", 100000))     # In at the keyframe at 1.001 s, Out at the end
        click(window, find(window, "viewerSaveOptions"))
        assert wait(qapp, lambda: find(window, "viewerSaveInPlace") is not None and find(window, "viewerSaveInPlace").isEnabled(), 3)
        click(window, find(window, "viewerSaveInPlace"))
        card = window.findChild(QObject, "saveTrimCard")
        assert wait(qapp, lambda: card.property("opened"), 3), "Save asks first"
        failed = []
        clips.trimFailed.connect(failed.append)
        QTest.keyClick(window, Qt.Key_Return)
        assert wait(qapp, lambda: failed or (binned / Path(clip).name).is_file(), 15), "Return saves"
        assert wait(qapp, lambda: not clips.property("cutting"), 15)
        assert not failed, failed
        assert (binned / Path(clip).name).is_file(), "the original is in the bin"
        assert Path(clip).is_file() and Path(clip).stat().st_size < original, "the clip is its trimmed part, under its own name"
        assert 900 <= video.probe(clip).duration_ms <= 1100
        assert photos.rowCount() == 2 and not list(tmp_path.glob("*.saving-*")), "no copy beside it, nothing left over"
        assert viewer.property("trimIn") == 0 and viewer.property("trimOut") == 0
        assert wait(qapp, lambda: stage.property("path") == clip and stage.property("ready")), "the viewer plays the saved clip"
        assert not [w for w in warnings if "ReferenceError" in w or "TypeError" in w], warnings
    finally:
        engine.rootContext().contextProperty("clips").flush()
        window.close()
        engine.deleteLater()
        pump(qapp, 0.1)


def test_edit_opens_the_editor_on_the_clip_for_the_whole_clip_or_this_frame(qapp, tmp_path, monkeypatch):
    from image_triage import clip_edits, video

    monkeypatch.setattr(video, "_CACHE", video.ClipInfoCache(tmp_path / "info.json"))
    monkeypatch.setattr(clip_edits, "edits_root", lambda: tmp_path / "edits")
    engine, window, warnings = _load_main(qapp, tmp_path)
    try:
        photos = engine.rootContext().contextProperty("photos")
        data = rows(tmp_path)
        clip = data[0]["path"]
        video.info_cache().put(clip, video.probe(clip))
        photos.setRows(data, str(tmp_path))
        window.setWidth(1440)
        window.setHeight(900)
        window.show()
        popout = engine.rootContext().contextProperty("popout")
        popout.open(0)
        viewer = window.findChild(QObject, "viewer")
        stage = window.findChild(QObject, "videoStage")
        clips = engine.rootContext().contextProperty("clips")
        assert wait(qapp, lambda: stage.property("ready") and stage.property("hasFrame"))
        stage.seek(500)
        assert wait(qapp, lambda: viewer.property("frameNo") == 11)
        button = find(window, "viewerEditRawButton")
        assert button.isVisible() and button.property("text") == "Edit"
        click(window, button)
        assert wait(qapp, lambda: viewer.property("clipEditing"), 10), "the editor opens on the clip"
        editing = viewer.property("rawEditor").property("photoPath")
        assert Path(editing).parent.parent == tmp_path / "edits" and Path(editing).name.startswith("look-"), "on its frame, out of the grid"
        assert viewer.property("clipEditScope") == "clip" and popout.property("row") == 0 and photos.rowCount() == 2
        assert stage.isVisible() and viewer.property("clipLive"), "the whole clip is edited on its video, which plays on"
        assert viewer.property("framing") and find(window, "clipStrip").isVisible(), "Edit opens the clip's filmstrip too"
        assert wait(qapp, lambda: find(window, "viewerClipScope").isVisible()), "Whole clip | This frame is on the action bar"
        assert not find(window, "viewerClipEditBar").isVisible()
        assert find(window, "viewerTool_compare") is None and find(window, "viewerTool_focus") is None and find(window, "viewerTool_export") is None, \
            "a clip's bar leaves out what is for photos"
        editor = viewer.property("rawEditor")
        assert wait(qapp, lambda: editor.property("loaded"), 10)
        editor.adjust("exposure", 1.5)
        pump(qapp, 0.1)
        assert clips.lookTable(clip) == "" or clips.lookTable(clip).endswith(".png"), "the look as a color table (with a worker)"

        pump(qapp, 0.3)                                                    # the bar has settled where it shows
        click(window, find(window, "viewerClipEditScope_frame"))
        assert wait(qapp, lambda: viewer.property("clipEditScope") == "frame", 10), "This frame: the same frame, on its own"
        assert Path(viewer.property("rawEditor").property("photoPath")).name == "frame-%d.tif" % round(11 * 1001 / 24 + 1)
        assert clip_edits.look(clip) == {"exposure": 1.5}, "moving to This frame kept the look being edited"
        assert not stage.isVisible(), "a frame on its own: the editor's picture of it in the video's place"
        assert wait(qapp, lambda: editor.property("loaded"), 10)
        editor.adjust("contrast", 40)

        click(window, find(window, "viewerEditRawButton"))                # Done
        assert wait(qapp, lambda: not viewer.property("rawEditing"), 5)
        assert stage.isVisible() and sorted(p.name for p in tmp_path.iterdir() if p.is_file()) == ["C0042.MP4", "DSC_0001.jpg"], \
            "back to the video; nothing written beside the clip"
        ms = round(11 * 1001 / 24 + 1)
        # (the test's editor keeps nothing on disk, so it starts the frame from nothing, where the real one starts from the look)
        assert list(clip_edits.frame_edits(clip)) == [ms] and clip_edits.frame_edits(clip)[ms]["contrast"] == 40, \
            "Done kept the frame's edit with the clip"
        assert viewer.property("clipEdits")["frames"] == [ms]
        assert not [w for w in warnings if "ReferenceError" in w or "TypeError" in w], warnings
    finally:
        engine.rootContext().contextProperty("clips").flush()
        window.close()
        engine.deleteLater()
        pump(qapp, 0.1)

def test_show_toolbar_sits_above_a_clips_transport(qapp, tmp_path):
    engine, window, warnings = _load_main(qapp, tmp_path)
    try:
        photos = engine.rootContext().contextProperty("photos")
        photos.setRows(rows(tmp_path), str(tmp_path))
        window.setWidth(1440)
        window.setHeight(900)
        window.show()
        popout = engine.rootContext().contextProperty("popout")
        popout.open(0)
        assert wait(qapp, lambda: find(window, "viewerClipTransport").isVisible())
        popout.setBarHidden(True)
        tab = find(window, "barTab")
        assert wait(qapp, lambda: tab.opacity() > 0.99)
        transport = find(window, "viewerClipTransport")
        tab_bottom = tab.mapToScene(QPointF(0, tab.height())).y()
        assert tab_bottom <= transport.mapToScene(QPointF(0, 0)).y(), "the tab clears the play button and the scrub bar"
        assert find(window, "viewerClipScrub").isVisible()
    finally:
        popout.setBarHidden(False)
        window.close()
        engine.deleteLater()
        pump(qapp, 0.1)


def _all(window):
    stack = [window.contentItem()]
    while stack:
        item = stack.pop()
        yield item
        stack.extend(item.childItems())
