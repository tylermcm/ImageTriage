"""A clip's look as a color table (a 3D LUT), so the viewer can show it on the video as it plays (qml/VideoStage.qml draws every
frame through it on the GPU, as Photoshop's adjustment layers do on a video).

The table is made by the editor's own worker: a picture holding every color of an ``N``-step cube is developed with the look,
and what each color became is read back. That is exact for whatever changes a color the same way wherever it is in the frame
(exposure, contrast, tone, white balance, saturation, curves, color mixing and grading). What depends on the pixels around
(clarity, texture, sharpening, noise reduction, vignetting, masks) cannot be a table: the video shows those only once the clip is
saved with its edits (``qml_shell/clip_look.py`` develops every frame in full).

Layout: the table is an ``N*N`` by ``N`` picture; the color (r, g, b) is at x = b*N + r, y = g. The picture sent to the worker
holds the same slices in a square grid, each entry a ``CELL`` x ``CELL`` block read back at its center, so the little the worker
does across neighbors stays out of it.
"""
from __future__ import annotations

import os

import numpy as np
from PySide6.QtGui import QImage

N = 33
CELL = 4
GRID = 6                                               # 6 x 6 >= 33 slices: a 792 x 792 picture
# What has no place in a table: what acts on a part of the frame or on its neighbors (and what changes its size).
SPATIAL = ("masks", "retouch", "redEye", "sky", "lightDepth", "atmosphere", "bokeh", "hostCrop", "aiDenoise", "superResolution",
           "texture", "clarity", "dehaze", "glow")
SPATIAL_PREFIXES = ("vignette", "grain", "sharpen", "noise", "lensBlur")


def is_spatial(key: str) -> bool:
    return key in SPATIAL or key.startswith(SPATIAL_PREFIXES)


def table_settings(settings: dict) -> dict:
    """The look's settings that a table can hold."""
    return {key: value for key, value in (settings or {}).items() if not is_spatial(key)}


def spatial_settings(settings: dict) -> list[str]:
    """The look's settings the table leaves out (that change anything), for saying so."""
    from .clip_edits import changes

    return sorted(key for key in changes(settings) if is_spatial(key))


def _cube() -> np.ndarray:
    """The table's entries, (N, N*N, 3) uint8: row g, column b*N + r."""
    steps = np.round(np.linspace(0, 255, N)).astype(np.uint8)
    g, b, r = np.meshgrid(steps, steps, steps, indexing="ij")          # (g, b, r)
    return np.stack([r, g, b], axis=-1).reshape(N, N * N, 3)


def _tiles(cube: np.ndarray) -> np.ndarray:
    """The table's N slices (one per blue step, each N x N) laid out in a square grid of GRID x GRID: the worker shrinks a long
    strip (it develops at most 4096 pixels across)."""
    out = np.zeros((GRID * N, GRID * N, 3), dtype=np.uint8)
    for b in range(N):
        y, x = (b // GRID) * N, (b % GRID) * N
        out[y : y + N, x : x + N] = cube[:, b * N : (b + 1) * N]
    return out


def _untile(tiles: np.ndarray) -> np.ndarray:
    cube = np.zeros((N, N * N, 3), dtype=np.uint8)
    for b in range(N):
        y, x = (b // GRID) * N, (b % GRID) * N
        cube[:, b * N : (b + 1) * N] = tiles[y : y + N, x : x + N]
    return cube


def identity_picture() -> QImage:
    """The picture handed to the worker: every entry of the table as a CELL x CELL block."""
    big = np.ascontiguousarray(np.repeat(np.repeat(_tiles(_cube()), CELL, axis=0), CELL, axis=1))
    height, width = big.shape[:2]
    return QImage(big.data, width, height, width * 3, QImage.Format.Format_RGB888).copy()


def identity_table() -> QImage:
    cube = np.ascontiguousarray(_cube())
    return QImage(cube.data, N * N, N, N * N * 3, QImage.Format.Format_RGB888).copy()


def _array(image: QImage) -> np.ndarray:
    image = image.convertToFormat(QImage.Format.Format_RGB888)
    width, height, stride = image.width(), image.height(), image.bytesPerLine()
    data = np.frombuffer(image.constBits(), dtype=np.uint8, count=stride * height).reshape(height, stride)
    return data[:, : width * 3].reshape(height, width, 3).copy()      # the image's memory goes with it


def table_from(developed: QImage) -> QImage:
    """The table read back from the developed picture (each block's center)."""
    if developed.width() != GRID * N * CELL or developed.height() != GRID * N * CELL:
        raise ValueError("The editor gave back a picture of another size.")
    centers = np.ascontiguousarray(_untile(_array(developed)[CELL // 2 :: CELL, CELL // 2 :: CELL]))
    return QImage(centers.data, N * N, N, N * N * 3, QImage.Format.Format_RGB888).copy()


def apply(table: QImage, image: QImage) -> QImage:
    """``image`` through ``table`` (trilinear), as the viewer's shader does: for checking a table against the worker's render."""
    lut = _array(table).astype(np.float32).reshape(N, N, N, 3)         # (g, b, r, rgb)
    rgb = _array(image).astype(np.float32) * ((N - 1) / 255.0)
    i0 = np.clip(np.floor(rgb), 0, N - 2).astype(np.int64)
    f = rgb - i0
    out = np.zeros_like(rgb)
    for dr in (0, 1):
        wr = f[..., 0] if dr else 1 - f[..., 0]
        for dg in (0, 1):
            wg = f[..., 1] if dg else 1 - f[..., 1]
            for db in (0, 1):
                wb = f[..., 2] if db else 1 - f[..., 2]
                out += (wr * wg * wb)[..., None] * lut[i0[..., 1] + dg, i0[..., 2] + db, i0[..., 0] + dr]
    out = np.ascontiguousarray(np.clip(np.round(out), 0, 255).astype(np.uint8))
    height, width = out.shape[:2]
    return QImage(out.data, width, height, width * 3, QImage.Format.Format_RGB888).copy()


def develop_still(connection, frame: str, settings: dict, revision: int = 0) -> QImage:
    """A clip's frame (its working TIFF) developed in full with ``settings``: a frame edited on its own, shown when paused on it."""
    request = {"revision": revision, "quality": "settled", "backend": os.environ.get("IMAGE_TRIAGE_RAW_PREVIEW_BACKEND", "cpu")}
    size = QImage(frame).size()
    connection.call({**request, "op": "open", "path": frame, "edge": max(size.width(), size.height(), 1),
                     "recipe": {"version": 1, "cameraRaw": {}}})
    _header, developed = connection.call({**request, "op": "render", "recipe": {"version": 1, "cameraRaw": settings}})
    if developed.isNull():
        raise RuntimeError("The editor gave back no picture.")
    return developed


class Maker:
    """Tables and stills made one at a time on a thread of their own, with one worker kept open (a table takes about 50 ms).
    ``done(key, error)`` is called on that thread when ``key``'s file is written (or could not be)."""

    def __init__(self, worker: str, folder: str, done) -> None:
        import threading
        from collections import OrderedDict

        self._worker, self._folder, self._done = worker, folder, done
        self._jobs: OrderedDict = OrderedDict()
        self._lock = threading.Condition()
        self._thread = None
        self._closing = False

    def want(self, key: str, target: str, kind: str, settings: dict, frame: str = "") -> None:
        import threading

        with self._lock:
            if key in self._jobs:
                return
            if kind == "table":                       # only the latest look matters (a slider being dragged)
                for old in [k for k, job in self._jobs.items() if job[1] == "table"]:
                    del self._jobs[old]
            self._jobs[key] = (target, kind, settings, frame)
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, daemon=True, name="clip-tables")
                self._thread.start()
            self._lock.notify()

    def _run(self) -> None:
        from .qml_shell.raw_preview import Connection

        connection = None
        try:
            while True:
                with self._lock:
                    self._lock.wait_for(lambda: self._closing or self._jobs)
                    if self._closing:
                        return
                    key, (target, kind, settings, frame) = next(iter(self._jobs.items()))
                error = ""
                try:
                    if connection is None:
                        connection = Connection(self._worker)
                    image = (develop_table(connection, settings, self._folder) if kind == "table"
                             else develop_still(connection, frame, settings))
                    part = target + ".part.png"
                    if not image.save(part, "PNG"):
                        raise OSError("The picture could not be written.")
                    os.replace(part, target)
                except Exception as exc:                # a worker that failed is started again for the next one
                    error = str(exc) or "The edit could not be shown on the video."
                    if connection is not None:
                        connection.close()
                        connection = None
                with self._lock:
                    self._jobs.pop(key, None)
                self._done(key, error)
        finally:
            if connection is not None:
                connection.close()

    def close(self) -> None:
        with self._lock:
            self._closing = True
            self._jobs.clear()
            self._lock.notify()


def develop_table(connection, settings: dict, folder: str, revision: int = 0) -> QImage:
    """The table for ``settings`` (only what a table holds), developed on ``connection`` (a ``raw_preview.Connection``)."""
    kept = table_settings(settings)
    if not kept:
        return identity_table()
    source = os.path.join(folder, "lut-source.tif")
    if not os.path.isfile(source) and not identity_picture().save(source, "TIFF"):
        raise OSError("The color table could not be written for the editor.")
    picture = identity_picture()
    request = {"revision": revision, "quality": "settled", "backend": os.environ.get("IMAGE_TRIAGE_RAW_PREVIEW_BACKEND", "cpu")}
    connection.call({**request, "op": "open", "path": source, "edge": max(picture.width(), picture.height()),
                     "recipe": {"version": 1, "cameraRaw": {}}})
    _header, developed = connection.call({**request, "op": "render", "recipe": {"version": 1, "cameraRaw": kept}})
    if developed.isNull():
        raise RuntimeError("The editor gave back no picture.")
    return table_from(developed)
