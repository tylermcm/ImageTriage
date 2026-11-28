"""Where a clip's keyframes are, read from its MP4 / MOV index (no decoder, no ffmpeg).

A camera clip is mostly frames that only hold what changed since the one before; every so often comes a keyframe, a whole picture.
A lossless cut has to start on one, so the frame strip marks them and the trimmed copy's fast cut says which one it starts on.

The index is the sample tables of the clip's video track: ``stts`` (how long each frame lasts), ``ctts`` (how far each is shown after it
is decoded, for clips with B-frames), ``stss`` (which are keyframes: every frame is one when there is none) and the edit list's start
(``elst``), which the player takes off every time. Times are presentation times in milliseconds, as the player and the strip count them.
Other containers (MTS, MKV, AVI) have no such table: ``read_index`` answers None for them and the strip shows no keyframe marks.
"""
from __future__ import annotations

import bisect
import os
import struct
from dataclasses import dataclass, field

_CONTAINERS = {b"moov", b"trak", b"mdia", b"minf", b"stbl", b"edts"}
_MP4_SUFFIXES = {".mp4", ".m4v", ".mov", ".3gp"}


@dataclass(frozen=True)
class ClipIndex:
    frame_times_ms: tuple[float, ...] = ()       # each frame's presentation time, in order
    keyframes_ms: tuple[float, ...] = ()         # the keyframes' presentation times, in order
    all_key: bool = False                        # every frame is a keyframe (an intra-frame codec: ProRes, DNxHR, MJPEG)
    _keys: tuple[int, ...] = field(default=(), repr=False)

    @property
    def frame_count(self) -> int:
        return len(self.frame_times_ms)

    def frame_at(self, ms: float) -> int:
        """The frame on show at ``ms``: the last one that starts at or before it."""
        if not self.frame_times_ms:
            return 0
        return max(0, bisect.bisect_right(self.frame_times_ms, ms + 0.5) - 1)

    def keyframe_before(self, ms: float) -> float:
        """The keyframe a lossless cut starting at ``ms`` has to start on: the last one at or before it."""
        if self.all_key or not self.keyframes_ms:
            return self.frame_times_ms[self.frame_at(ms)] if self.frame_times_ms else ms
        at = bisect.bisect_right(self.keyframes_ms, ms + 0.5) - 1
        return self.keyframes_ms[max(0, at)]

    def is_key(self, frame: int) -> bool:
        if self.all_key:
            return True
        at = bisect.bisect_left(self._keys, frame)
        return at < len(self._keys) and self._keys[at] == frame


def _boxes(f, start: int, end: int):
    """(type, payload start, payload end) of each box between ``start`` and ``end``."""
    at = start
    while at + 8 <= end:
        f.seek(at)
        head = f.read(8)
        if len(head) < 8:
            return
        size, kind = struct.unpack(">I4s", head)
        body = at + 8
        if size == 1:
            size = struct.unpack(">Q", f.read(8))[0]
            body = at + 16
        elif size == 0:
            size = end - at
        if size < body - at:
            return
        yield kind, body, min(at + size, end)
        at += size


def _find(f, start, end, kind):
    return next(((b, e) for k, b, e in _boxes(f, start, end) if k == kind), None)


def _full(f, start):
    f.seek(start)
    version_flags = struct.unpack(">I", f.read(4))[0]
    return version_flags >> 24


def _track(f, start, end):
    """The sample tables of one track, or None when it is not video."""
    mdia = _find(f, start, end, b"mdia")
    if mdia is None:
        return None
    hdlr = _find(f, *mdia, b"hdlr")
    if hdlr is None:
        return None
    f.seek(hdlr[0] + 8)
    if f.read(4) != b"vide":
        return None
    mdhd = _find(f, *mdia, b"mdhd")
    version = _full(f, mdhd[0])
    f.seek(mdhd[0] + (20 if version == 1 else 12))
    timescale = struct.unpack(">I", f.read(4))[0] or 1
    shift = 0
    edts = _find(f, start, end, b"edts")
    if edts is not None:
        elst = _find(f, *edts, b"elst")
        if elst is not None:
            version = _full(f, elst[0])
            count = struct.unpack(">I", f.read(4))[0]
            for _ in range(count):
                if version == 1:
                    duration, media_time = struct.unpack(">Qq", f.read(16))
                else:
                    duration, media_time = struct.unpack(">Ii", f.read(8))
                f.read(4)
                if media_time >= 0:                 # an empty edit (-1) delays the track; the first real one says where it starts
                    shift = media_time
                    break
    minf = _find(f, *mdia, b"minf")
    stbl = _find(f, *minf, b"stbl") if minf else None
    if stbl is None:
        return None
    tables = {k: (b, e) for k, b, e in _boxes(f, *stbl)}
    return timescale, shift, tables


def _read_stts(f, box):
    _full(f, box[0])
    count = struct.unpack(">I", f.read(4))[0]
    data = f.read(8 * count)
    return [struct.unpack_from(">II", data, 8 * i) for i in range(count)]


def read_index(path: str) -> ClipIndex | None:
    """The clip's frame and keyframe times, or None when its container has no index we read or it cannot be read."""
    if os.path.splitext(path)[1].lower() not in _MP4_SUFFIXES:
        return None
    try:
        with open(path, "rb") as f:
            size = os.fstat(f.fileno()).st_size
            moov = _find(f, 0, size, b"moov")
            if moov is None:
                return None
            for kind, start, end in _boxes(f, *moov):
                if kind != b"trak":
                    continue
                track = _track(f, start, end)
                if track is not None:
                    return _index(f, *track)
    except (OSError, struct.error, TypeError, ValueError):
        return None
    return None


def _index(f, timescale: int, shift: int, tables: dict) -> ClipIndex | None:
    if b"stts" not in tables:
        return None
    decode = []
    t = 0
    for count, delta in _read_stts(f, tables[b"stts"]):
        for _ in range(count):
            decode.append(t)
            t += delta
    offsets = [0] * len(decode)
    if b"ctts" in tables:
        version = _full(f, tables[b"ctts"][0])
        count = struct.unpack(">I", f.read(4))[0]
        data = f.read(8 * count)
        at = 0
        for i in range(count):
            n, offset = struct.unpack_from(">Ii" if version == 1 else ">II", data, 8 * i)
            if version == 0 and offset >= 1 << 31:     # some writers put signed offsets in a version 0 table
                offset -= 1 << 32
            for _ in range(n):
                if at < len(offsets):
                    offsets[at] = offset
                at += 1
    shown = [(d + o - shift) * 1000.0 / timescale for d, o in zip(decode, offsets)]
    order = sorted(range(len(shown)), key=shown.__getitem__)
    rank = {sample: i for i, sample in enumerate(order)}
    times = tuple(max(0.0, shown[i]) for i in order)
    if b"stss" not in tables:
        return ClipIndex(times, times, all_key=True)
    _full(f, tables[b"stss"][0])
    count = struct.unpack(">I", f.read(4))[0]
    data = f.read(4 * count)
    samples = [struct.unpack_from(">I", data, 4 * i)[0] - 1 for i in range(count)]
    keys = tuple(sorted(rank[s] for s in samples if 0 <= s < len(shown)))
    return ClipIndex(times, tuple(times[k] for k in keys), all_key=False, _keys=keys)
