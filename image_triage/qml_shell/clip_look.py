"""Writing a clip with its edits (``clip_edits.py``): its look on every frame and each frame edited on its own with its own edit, as a
new clip with the clip's sound; ``ClipService.saveEdited`` puts it beside the clip (Save as copy) or in its place (Save).

The frames are read in order by Qt's player, as fast as they are used (it runs at 16x and is paused while the renders are behind:
every frame arrives, none is skipped). Each is developed with the look by the editor's native worker (``raw_preview``, the program
that draws the editor's preview), on a few threads at once, and the developed frames go in order, with their own times, to
``QMediaRecorder`` through ``QVideoFrameInput`` (H.264 in an MP4). The sound is read by ``QAudioDecoder`` and goes in as it is.
With a trim, only the part kept is written.

What belongs to one frame is left out of the look: masks, retouching, red eye, the sky, Light Depth, Atmosphere, Bokeh, the crop
and the AI tools (``LEFT_OUT``); every global adjustment goes. A frame's own edit keeps its masks and retouching
(``clip_edits.frame_settings``).
"""
from __future__ import annotations

import os
import queue
import tempfile
import threading
from pathlib import Path

from PySide6.QtCore import QByteArray, QObject, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QImage, QTransform

LEFT_OUT = {
    "masks": "masks", "retouch": "retouching", "redEye": "red eye", "sky": "the sky", "lightDepth": "Light Depth",
    "atmosphere": "Atmosphere", "bokeh": "Bokeh", "hostCrop": "the crop", "aiDenoise": "AI Denoise", "superResolution": "Super Resolution",
}
WORKERS = 3
AHEAD = 24                    # frames read and not yet written: past this the player waits


def clip_settings(settings: dict) -> tuple[dict, list[str]]:
    """The settings a clip takes from a frame's edit, and what of the edit is left out (in use, so worth saying)."""
    from .raw_editor import DEFAULTS

    kept, dropped = {}, []
    for key, value in (settings or {}).items():
        if key in LEFT_OUT:
            if value and value != DEFAULTS.get(key) and not (isinstance(value, dict) and not value.get("enabled", True)):
                dropped.append(LEFT_OUT[key])
            continue
        kept[key] = value
    return kept, dropped


def edited_name(clip: str) -> Path:
    from ..video_cut import trimmed_name

    return trimmed_name(clip, suffix="_edit")


class ClipLookJob(QObject):
    progress = Signal(float)
    finished = Signal(str)                     # the new clip
    failed = Signal(str)
    _rendered = Signal(int, object, str)       # sequence number, the developed frame, an error

    def __init__(self, clip: str, settings: dict, start_ms: float, end_ms: float, has_audio: bool, frames: int,
                 worker: str, target: str, parent: QObject | None = None, frame_edits: dict[int, dict] | None = None) -> None:
        """``settings``: the look, on every frame; ``frame_edits``: a frame's own settings (by its time in ms), on that frame instead."""
        super().__init__(parent)
        self.clip, self.settings, self.target = clip, settings, target
        self.frame_edits = dict(frame_edits or {})
        self.start_us, self.end_us = int(max(0.0, start_ms) * 1000), int(end_ms * 1000) if end_ms > 0 else 0
        self.has_audio, self.frames, self.worker = has_audio, max(1, frames), worker
        self._work: queue.Queue = queue.Queue()
        self._threads: list[threading.Thread] = []
        self._stop = threading.Event()
        self._temp = os.path.realpath(tempfile.mkdtemp(prefix="clip-look-"))     # the real path: the worker is another program (clip_edits.edits_root)
        self._next = 0                          # the next frame's sequence number
        self._done: dict[int, tuple] = {}       # developed, waiting for their turn
        self._sent = 0
        self._times: dict[int, tuple[int, int]] = {}
        self._read_all = False
        self._audio_done = not has_audio
        self._sound: list = []
        self._over = False
        self._last = -1                         # the newest frame taken (its start, in µs) and its length
        self._step = 1
        self._gap_at = -1                       # the frame a skip was last noticed at (a real gap in the clip is let be after one look)
        self._rewinds = 0
        self._seeking = False
        self._stale = 0
        self._rendered.connect(self._developed)

    # -- start and stop ---------------------------------------------------------------------------------------------------------------
    def start(self) -> None:
        from PySide6.QtMultimedia import (QAudioBufferInput, QAudioDecoder, QMediaCaptureSession, QMediaFormat, QMediaPlayer,
                                          QMediaRecorder, QVideoFrameInput, QVideoSink)

        self.player, self.sink = QMediaPlayer(self), QVideoSink(self)
        self.player.setVideoSink(self.sink)
        self.session, self.recorder = QMediaCaptureSession(self), QMediaRecorder(self)
        self.video_in = QVideoFrameInput(self)
        self.session.setVideoFrameInput(self.video_in)
        if self.has_audio:
            self.audio_in = QAudioBufferInput(self)
            self.session.setAudioBufferInput(self.audio_in)
            self.audio_in.readyToSendAudioBuffer.connect(self._pump)
            self.decoder = QAudioDecoder(self)
            self.decoder.setSource(QUrl.fromLocalFile(self.clip))
            self.decoder.bufferReady.connect(self._sound_in)
            self.decoder.finished.connect(self._sound_over)
            self.decoder.error.connect(lambda *_: self._sound_over())       # unreadable sound: the picture is still written
        self.session.setRecorder(self.recorder)
        fmt = QMediaFormat(QMediaFormat.FileFormat.MPEG4)
        # H.264 where the system has an encoder for it (Windows' own, a Mac's); else what Qt's FFmpeg can always write
        encoders = fmt.supportedVideoCodecs(QMediaFormat.ConversionMode.Encode)
        codec = next((c for c in (QMediaFormat.VideoCodec.H264, QMediaFormat.VideoCodec.H265, QMediaFormat.VideoCodec.MPEG4) if c in encoders),
                     QMediaFormat.VideoCodec.H264)
        fmt.setVideoCodec(codec)
        if self.has_audio:
            fmt.setAudioCodec(QMediaFormat.AudioCodec.AAC)
        self.recorder.setMediaFormat(fmt)
        self.recorder.setQuality(QMediaRecorder.Quality.VeryHighQuality)
        self.recorder.setOutputLocation(QUrl.fromLocalFile(self.target))
        self.recorder.errorOccurred.connect(lambda _error, text: self._fail(text or "The new clip could not be written."))
        self.recorder.recorderStateChanged.connect(self._recorder_state)
        self.video_in.readyToSendVideoFrame.connect(self._pump)
        self.sink.videoFrameChanged.connect(self._frame_in)
        self.player.mediaStatusChanged.connect(self._status)
        self.player.errorOccurred.connect(lambda *_: self._fail(self.player.errorString() or "The clip could not be read."))
        for number in range(WORKERS):
            thread = threading.Thread(target=self._develop, args=(number,), daemon=True, name=f"clip-look-{number}")
            thread.start()
            self._threads.append(thread)
        self.player.setSource(QUrl.fromLocalFile(self.clip))

    def cancel(self) -> None:
        self._end()
        self._remove_output()

    def _end(self) -> None:
        if self._over:
            return
        self._over = True
        self._stop.set()
        for _ in self._threads:
            self._work.put(None)
        try:
            self.player.stop()
            self.player.setSource(QUrl())              # lets go of the clip (Save puts the edited one in its place right after)
            if self.has_audio:
                self.decoder.stop()
                self.decoder.setSource(QUrl())
        except (AttributeError, RuntimeError):
            pass
        try:
            from PySide6.QtMultimedia import QMediaRecorder

            if self.recorder.recorderState() != QMediaRecorder.RecorderState.StoppedState:
                self.recorder.stop()
        except (AttributeError, RuntimeError):
            pass
        QTimer.singleShot(3000, self._clear_temp)      # once the threads have let go of their frame files

    def _clear_temp(self) -> None:
        import shutil

        shutil.rmtree(self._temp, ignore_errors=True)

    def _fail(self, why: str) -> None:
        if self._over:
            return
        self._end()
        self._remove_output()
        self.failed.emit(why)

    def _remove_output(self) -> None:
        for path in (self.target, self.target + ".part"):
            try:
                os.remove(path)
            except OSError:
                pass

    # -- reading the frames ----------------------------------------------------------------------------------------------------------
    def _status(self, status) -> None:
        from PySide6.QtMultimedia import QMediaPlayer

        if self._over:
            return
        if status == QMediaPlayer.MediaStatus.LoadedMedia and not getattr(self, "_began", False):
            self._began = True
            if self.start_us:
                self.player.setPosition(self.start_us // 1000)
            self.player.setPlaybackRate(16)
            self.recorder.record()
            self.player.play()
            if self.has_audio:
                self.decoder.start()
        elif status == QMediaPlayer.MediaStatus.EndOfMedia:
            self._read_all = True
            self._pump()
        elif status == QMediaPlayer.MediaStatus.InvalidMedia:
            self._fail(self.player.errorString() or "The clip could not be read.")

    def _frame_in(self, frame) -> None:
        if self._over or self._read_all or not frame.isValid():
            return
        start = frame.startTime()
        if start + max(1, frame.endTime() - start) <= self.start_us:
            return                                     # still before In (the seek lands on the frame that holds it)
        if start <= self._last:
            self._seeking = False                      # read again after going back for a skipped frame: the seek has landed
            return
        if self._seeking:
            self._stale += 1                           # frames already on their way before the seek
            if self._stale < 300:
                return
            self._seeking = False
        step = max(1, frame.endTime() - start)
        if self._last >= 0 and start - self._last > 1.6 * self._step and self._gap_at != start and self._rewinds < 500:
            # A busy computer makes the player skip a frame now and then to keep its pace: go back for it, more slowly from now on
            self._gap_at = start
            self._rewinds += 1
            self.player.setPlaybackRate(max(1.0, self.player.playbackRate() / 2))
            self._seeking, self._stale = True, 0
            self.player.setPosition(int(self._last // 1000) + 1)       # lands on the last frame taken; the one after it comes next
            return
        self._last, self._step = start, step
        if self.end_us and start >= self.end_us:
            self._read_all = True                      # Out: the rest is not wanted
            self.player.pause()
            self._pump()
            return
        image = frame.toImage()
        if image.isNull():
            return
        rotation = getattr(frame, "rotation", None)
        turn = int(getattr(rotation() if callable(rotation) else rotation, "value", 0) or 0) if rotation is not None else 0
        if turn:
            image = image.transformed(QTransform().rotate(turn), Qt.TransformationMode.SmoothTransformation)
        number = self._next
        self._next += 1
        begin = max(0, start - self.start_us)
        self._times[number] = (begin, begin + max(1, frame.endTime() - start))
        # a frame edited on its own: the edit whose time falls in this frame
        own = next((s for ms, s in self.frame_edits.items() if start <= ms * 1000 < start + step), None)
        self._work.put((number, image.convertToFormat(QImage.Format.Format_RGB888), own if own is not None else self.settings))
        if self._next - self._sent > AHEAD:
            self.player.pause()                        # the renders are behind: the player waits (it skips nothing when it goes on)

    # -- developing them -------------------------------------------------------------------------------------------------------------
    def _develop(self, number: int) -> None:
        from .raw_preview import Connection

        connection = None
        frame_file = os.path.join(self._temp, f"frame-{number}.tif")
        try:
            while not self._stop.is_set():
                item = self._work.get()
                if item is None:
                    return
                sequence, image, settings = item
                recipe = {"version": 1, "cameraRaw": settings}
                if not settings:
                    self._rendered.emit(sequence, image, "")     # no look and no edit of its own: the frame as it is
                    continue
                try:
                    if connection is None:
                        connection = Connection(self.worker)
                    if not image.save(frame_file, "TIFF"):
                        raise RuntimeError("A frame could not be handed to the editor.")
                    request = {"revision": sequence, "quality": "settled", "backend": os.environ.get("IMAGE_TRIAGE_RAW_PREVIEW_BACKEND", "cpu")}
                    connection.call({**request, "op": "open", "path": frame_file, "edge": max(image.width(), image.height()),
                                     "recipe": {"version": 1, "cameraRaw": {}}})
                    _header, developed = connection.call({**request, "op": "render", "recipe": recipe})
                    if developed.isNull():
                        raise RuntimeError("The editor gave back no picture.")
                    if developed.size() != image.size():
                        developed = developed.scaled(image.size(), Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
                    self._rendered.emit(sequence, developed, "")
                except Exception as error:
                    self._rendered.emit(sequence, None, str(error) or "A frame could not be developed.")
                    return
        finally:
            if connection is not None:
                connection.close()

    def _developed(self, sequence: int, image, error: str) -> None:
        if self._over:
            return
        if error:
            self._fail(f"Frame {sequence} could not be developed: {error}")
            return
        self._done[sequence] = image
        self._pump()

    # -- writing them ----------------------------------------------------------------------------------------------------------------
    def _pump(self) -> None:
        from PySide6.QtMultimedia import QMediaPlayer, QVideoFrame

        if self._over:
            return
        while self._sent in self._done:
            frame = QVideoFrame(self._done[self._sent].convertToFormat(QImage.Format.Format_RGBA8888))
            begin, end = self._times[self._sent]
            frame.setStartTime(begin)
            frame.setEndTime(end)
            if not self.video_in.sendVideoFrame(frame):
                break                                   # the encoder is full: readyToSendVideoFrame calls again
            del self._done[self._sent], self._times[self._sent]
            self._sent += 1
            self.progress.emit(min(1.0, self._sent / self.frames))
        if self.has_audio:
            while self._sound and self.audio_in.sendAudioBuffer(self._sound[0]):
                self._sound.pop(0)
        if (not self._read_all and self._next - self._sent <= AHEAD // 2
                and self.player.playbackState() != QMediaPlayer.PlaybackState.PlayingState):
            self.player.play()
        if self._read_all and self._sent == self._next and self._audio_done and not self._sound:
            self.recorder.stop()

    def _sound_in(self) -> None:
        from PySide6.QtMultimedia import QAudioBuffer

        buffer = self.decoder.read()
        if not buffer.isValid():
            return
        fmt = buffer.format()
        start, frames = buffer.startTime(), buffer.frameCount()
        rate = fmt.sampleRate() or 1
        end = start + frames * 1_000_000 // rate
        lo = max(self.start_us, start)
        hi = min(self.end_us, end) if self.end_us else end
        if hi <= lo:
            return                                      # outside the part kept
        first = (lo - start) * rate // 1_000_000
        last = min(frames, (hi - start) * rate // 1_000_000)
        size = fmt.bytesPerFrame()
        data = bytes(buffer.constData())[first * size:last * size]
        if data:
            self._sound.append(QAudioBuffer(QByteArray(data), fmt, lo - self.start_us))
            self._pump()

    def _sound_over(self) -> None:
        self._audio_done = True
        self._pump()

    def _recorder_state(self, state) -> None:
        from PySide6.QtMultimedia import QMediaRecorder

        if state != QMediaRecorder.RecorderState.StoppedState or self._over:
            return
        self._end()
        if self._sent and os.path.isfile(self.target):
            self.finished.emit(self.target)
        else:
            self.failed.emit("The new clip could not be written.")
