"""A trimmed copy of an MP4 / MOV clip without re-encoding it: the samples from In to Out copied as they are into a new file.

A lossless cut has to start on a keyframe (the frames after one only hold what changed), so the copy starts on the keyframe at or
before In. With ``exact_start`` an edit list then has the copy start playing at In itself, the frames before it only decoded: still
lossless, but a few players ignore edit lists and show those frames.

Only the video and sound tracks are kept (a camera's timecode or metadata track is left out with the references to it). Samples are
written in half-second chunks, video and sound interleaved, with the index (``moov``) first so the copy plays as soon as it is read.
"""
from __future__ import annotations

import os
import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

_CONTAINERS = {b"moov", b"trak", b"mdia", b"minf", b"stbl", b"edts"}
_DROPPED_IN_STBL = {b"stts", b"ctts", b"stss", b"stsz", b"stz2", b"stsc", b"stco", b"co64", b"sdtp", b"sgpd", b"sbgp", b"stps", b"cslg",
                    b"stsh", b"padb", b"subs", b"saiz", b"saio"}
CUT_SUFFIXES = {".mp4", ".m4v", ".mov", ".3gp"}


class CutError(OSError):
    pass


@dataclass
class _Box:
    kind: bytes
    start: int                 # the header's offset in the file
    body: int                  # the payload's offset
    end: int
    children: list["_Box"] | None = None


def _read_boxes(f, start: int, end: int) -> list[_Box]:
    boxes, at = [], start
    while at + 8 <= end:
        f.seek(at)
        size, kind = struct.unpack(">I4s", f.read(8))
        body = at + 8
        if size == 1:
            size = struct.unpack(">Q", f.read(8))[0]
            body = at + 16
        elif size == 0:
            size = end - at
        if size < body - at or at + size > end:
            raise CutError("The clip's index is damaged.")
        box = _Box(kind, at, body, at + size)
        if kind in _CONTAINERS:
            box.children = _read_boxes(f, body, at + size)
        boxes.append(box)
        at += size
    return boxes


def _find(boxes, kind):
    return next((b for b in boxes if b.kind == kind), None)


def _raw(f, box: _Box) -> bytes:
    f.seek(box.start)
    return f.read(box.end - box.start)


def _payload(f, box: _Box) -> bytes:
    f.seek(box.body)
    return f.read(box.end - box.body)


def _box(kind: bytes, payload: bytes) -> bytes:
    return struct.pack(">I4s", 8 + len(payload), kind) + payload


def _full(kind: bytes, version: int, payload: bytes, flags: int = 0) -> bytes:
    return _box(kind, struct.pack(">I", (version << 24) | flags) + payload)


@dataclass
class _Track:
    box: _Box
    handler: bytes
    timescale: int
    shift: int                                  # the edit list's media start, taken off every presentation time
    durations: list[int] = field(default_factory=list)
    offsets: list[int] = field(default_factory=list)     # composition offsets (ctts)
    sizes: list[int] = field(default_factory=list)
    positions: list[int] = field(default_factory=list)   # each sample's place in the file
    descs: list[int] = field(default_factory=list)       # each sample's description (stsd entry)
    keys: set[int] | None = None                          # None: every sample is a keyframe
    decode: list[int] = field(default_factory=list)

    def pts_ms(self, i: int) -> float:
        return (self.decode[i] + self.offsets[i] - self.shift) * 1000.0 / self.timescale

    def dts_ms(self, i: int) -> float:
        return (self.decode[i] - self.shift) * 1000.0 / self.timescale


def _table(f, box: _Box, entry: str):
    data = _payload(f, box)
    version = data[0]
    count = struct.unpack_from(">I", data, 4)[0]
    width = struct.calcsize(entry)
    return version, [struct.unpack_from(entry, data, 8 + width * i) for i in range(count)]


def _read_track(f, trak: _Box) -> _Track | None:
    mdia = _find(trak.children, b"mdia")
    if mdia is None:
        return None
    hdlr = _find(mdia.children, b"hdlr")
    f.seek(hdlr.body + 8)
    handler = f.read(4)
    if handler not in (b"vide", b"soun"):
        return None
    mdhd = _find(mdia.children, b"mdhd")
    data = _payload(f, mdhd)
    timescale = struct.unpack_from(">I", data, 20 if data[0] == 1 else 12)[0] or 1
    shift = 0
    edts = _find(trak.children, b"edts")
    elst = _find(edts.children, b"elst") if edts is not None else None
    if elst is not None:
        data = _payload(f, elst)
        version, count = data[0], struct.unpack_from(">I", data, 4)[0]
        at = 8
        for _ in range(count):
            if version == 1:
                _dur, media = struct.unpack_from(">Qq", data, at)
                at += 20
            else:
                _dur, media = struct.unpack_from(">Ii", data, at)
                at += 12
            if media >= 0:
                shift = media
                break
    stbl = _find(_find(mdia.children, b"minf").children, b"stbl")
    tables = {b.kind: b for b in stbl.children}
    track = _Track(trak, handler, timescale, shift)
    for count, delta in _table(f, tables[b"stts"], ">II")[1]:
        track.durations.extend([delta] * count)
    n = len(track.durations)
    t = 0
    for d in track.durations:
        track.decode.append(t)
        t += d
    track.offsets = [0] * n
    if b"ctts" in tables:
        version, entries = _table(f, tables[b"ctts"], ">II")
        at = 0
        for count, offset in entries:
            if offset >= 1 << 31:
                offset -= 1 << 32
            for _ in range(count):
                if at < n:
                    track.offsets[at] = offset
                at += 1
    data = _payload(f, tables[b"stsz"])
    uniform, count = struct.unpack_from(">II", data, 4)
    track.sizes = [uniform] * count if uniform else list(struct.unpack_from(">%dI" % count, data, 12))
    chunk_box = tables.get(b"co64") or tables.get(b"stco")
    if chunk_box is None or b"stsc" not in tables:
        raise CutError("The clip's index has no chunk table.")
    _v, chunks = _table(f, chunk_box, ">Q" if chunk_box.kind == b"co64" else ">I")
    chunks = [c[0] for c in chunks]
    _v, stsc = _table(f, tables[b"stsc"], ">III")
    sample = 0
    for i, (first, per, desc) in enumerate(stsc):
        last = stsc[i + 1][0] - 1 if i + 1 < len(stsc) else len(chunks)
        for chunk in range(first, last + 1):
            at = chunks[chunk - 1]
            for _ in range(per):
                if sample >= len(track.sizes):
                    break
                track.positions.append(at)
                track.descs.append(desc)
                at += track.sizes[sample]
                sample += 1
    if not (len(track.positions) == len(track.sizes) == n):
        raise CutError("The clip's index does not add up.")
    if b"stss" in tables:
        track.keys = {s[0] - 1 for s in _table(f, tables[b"stss"], ">I")[1]}
    return track


def _rle(values: list[int]) -> list[tuple[int, int]]:
    runs: list[list[int]] = []
    for v in values:
        if runs and runs[-1][1] == v:
            runs[-1][0] += 1
        else:
            runs.append([1, v])
    return [(c, v) for c, v in runs]


def _patch_duration(raw: bytes, kind: bytes, duration: int) -> bytes:
    """``raw`` (a whole mvhd, tkhd or mdhd box) with its duration set."""
    header = 16 if struct.unpack_from(">I", raw, 0)[0] == 1 else 8
    version = raw[header]
    body = bytearray(raw)
    at = header + 4
    if kind == b"tkhd":
        at += (8 + 8 + 4 + 4) if version == 1 else (4 + 4 + 4 + 4)
    else:
        at += (8 + 8 + 4) if version == 1 else (4 + 4 + 4)
    if version == 1:
        struct.pack_into(">Q", body, at, duration)
    else:
        struct.pack_into(">I", body, at, min(duration, 0xFFFFFFFF))
    return bytes(body)


@dataclass
class CutPlan:
    start_ms: float            # where the copy starts in the clip (the keyframe at or before In)
    in_ms: float
    out_ms: float
    video: range
    sound: list[tuple[_Track, range]]


def plan_cut(path: str, in_ms: float, out_ms: float) -> CutPlan:
    with open(path, "rb") as f:
        return _plan(f, _tracks(f), in_ms, out_ms)


def _tracks(f):
    size = os.fstat(f.fileno()).st_size
    top = _read_boxes(f, 0, size)
    moov = _find(top, b"moov")
    if moov is None:
        raise CutError("The clip has no index.")
    if _find(moov.children, b"mvex") is not None:
        raise CutError("A fragmented clip cannot be cut without re-encoding.")
    tracks = [t for t in (_read_track(f, b) for b in moov.children if b.kind == b"trak") if t is not None]
    if not any(t.handler == b"vide" for t in tracks):
        raise CutError("The clip has no video track.")
    return top, moov, tracks


def _plan(f, parsed, in_ms: float, out_ms: float) -> CutPlan:
    _top, _moov, tracks = parsed
    video = next(t for t in tracks if t.handler == b"vide")
    n = len(video.sizes)
    keys = sorted(video.keys) if video.keys is not None else list(range(n))
    first = 0
    for k in keys:
        if video.pts_ms(k) <= in_ms + 0.5:
            first = k
        else:
            break
    last = max((i for i in range(first, n) if video.pts_ms(i) < out_ms - 0.5), default=first)
    span = range(first, last + 1)
    start = min(video.pts_ms(i) for i in span)
    end = max(video.pts_ms(i) + video.durations[i] * 1000.0 / video.timescale for i in span)
    end = min(end, out_ms)
    if end - max(in_ms, start) < 1:
        raise CutError("Out has to come after In.")
    sound = []
    for t in tracks:
        if t.handler != b"soun" or not t.sizes:
            continue
        picked = [i for i in range(len(t.sizes)) if t.dts_ms(i) + t.durations[i] * 1000.0 / t.timescale > start and t.dts_ms(i) < end]
        if picked:
            sound.append((t, range(picked[0], picked[-1] + 1)))
    return CutPlan(start, in_ms, end, span, sound)


def cut(path: str, target: str, in_ms: float, out_ms: float, exact_start: bool = False,
        progress: Callable[[float], None] | None = None) -> CutPlan:
    """Write the part of ``path`` from In to Out to ``target`` (written beside it as a .part and moved into place when complete)."""
    if Path(path).suffix.lower() not in CUT_SUFFIXES:
        raise CutError("Only MP4 and MOV clips can be cut without re-encoding.")
    with open(path, "rb") as f:
        parsed = _tracks(f)
        top, moov, tracks = parsed
        plan = _plan(f, parsed, in_ms, out_ms)
        video = next(t for t in tracks if t.handler == b"vide")
        picks: list[tuple[_Track, range]] = [(video, plan.video), *plan.sound]
        mvhd = _find(moov.children, b"mvhd")
        mvhd_raw = _raw(f, mvhd)
        mdata = _payload(f, mvhd)
        movie_scale = struct.unpack_from(">I", mdata, 20 if mdata[0] == 1 else 12)[0] or 1000

        # chunks: half a second of each track, in time order across the tracks
        chunks: list[tuple[float, int, list[int]]] = []          # (time, track number, sample indexes)
        for number, (track, span) in enumerate(picks):
            current: list[int] = []
            began = None
            for i in span:
                t = track.dts_ms(i)
                if began is None:
                    began = t
                if t - began >= 500 and current:
                    chunks.append((began, number, current))
                    current, began = [], t
                current.append(i)
            if current:
                chunks.append((began, number, current))
        chunks.sort(key=lambda c: (c[0], c[1]))

        def build_moov(offsets: dict[int, list[int]]) -> bytes:
            parts = []
            longest = 0
            built_tracks = []
            for number, (track, span) in enumerate(picks):
                trak, track_ms = _build_trak(f, track, span, plan, number, chunks, offsets.get(number, []), movie_scale, exact_start)
                built_tracks.append(trak)
                longest = max(longest, track_ms)
            for child in moov.children:
                if child.kind == b"mvhd":
                    parts.append(_patch_duration(mvhd_raw, b"mvhd", round(longest * movie_scale / 1000)))
                elif child.kind == b"trak":
                    continue
                elif child.kind in (b"mvex", b"iods"):
                    continue
                else:
                    parts.append(_raw(f, child))
            return _box(b"moov", b"".join(parts[:1] + built_tracks + parts[1:]))

        ftyp = _find(top, b"ftyp")
        head = _raw(f, ftyp) if ftyp is not None else b""
        draft = build_moov({n: [0] * sum(1 for c in chunks if c[1] == n) for n in range(len(picks))})
        data_start = len(head) + len(draft) + 16
        offsets: dict[int, list[int]] = {}
        at = data_start
        for _time, number, samples in chunks:
            track = picks[number][0]
            offsets.setdefault(number, []).append(at)
            at += sum(track.sizes[i] for i in samples)
        new_moov = build_moov(offsets)
        assert len(new_moov) == len(draft)
        total = at - data_start
        part = Path(str(target) + ".part")
        done = 0
        try:
            with open(part, "wb") as out:
                out.write(head)
                out.write(new_moov)
                out.write(struct.pack(">I4sQ", 1, b"mdat", 16 + total))
                for _time, number, samples in chunks:
                    track = picks[number][0]
                    for i in samples:
                        f.seek(track.positions[i])
                        block = f.read(track.sizes[i])
                        if len(block) != track.sizes[i]:
                            raise CutError("The clip ends before its index says.")
                        out.write(block)
                        done += len(block)
                    if progress is not None and total:
                        progress(done / total)
            os.replace(part, target)
        except BaseException:
            try:
                part.unlink()
            except OSError:
                pass
            raise
    return plan


def _build_trak(f, track: _Track, span: range, plan: CutPlan, number: int, chunks, offsets: list[int], movie_scale: int,
                exact_start: bool) -> tuple[bytes, float]:
    samples = list(span)
    durations = [track.durations[i] for i in samples]
    comp = [track.offsets[i] for i in samples]
    media_duration = sum(durations)
    if track.handler == b"vide":
        first_shown = min(d + c for d, c in zip(_running(durations), comp))
        media_time = first_shown
        if exact_start and plan.in_ms > plan.start_ms:
            media_time += round((plan.in_ms - plan.start_ms) * track.timescale / 1000)
        shown_ms = plan.out_ms - (plan.in_ms if exact_start else plan.start_ms)
        edits = [(round(shown_ms * movie_scale / 1000), media_time)]
    else:
        begin_ms = track.dts_ms(samples[0])
        start_ms = plan.in_ms if exact_start else plan.start_ms
        shown_ms = plan.out_ms - start_ms
        if begin_ms <= start_ms:
            edits = [(round(shown_ms * movie_scale / 1000), round((start_ms - begin_ms) * track.timescale / 1000))]
        else:
            gap = round((begin_ms - start_ms) * movie_scale / 1000)
            edits = [(gap, -1), (round(shown_ms * movie_scale / 1000) - gap, 0)]
    mine = [c for c in chunks if c[1] == number]
    # the sample tables
    index = {s: k for k, s in enumerate(samples)}
    tables = [_full(b"stts", 0, struct.pack(">I", len(r := _rle(durations))) + b"".join(struct.pack(">II", c, v) for c, v in r))]
    if any(comp):
        negative = any(c < 0 for c in comp)
        r = _rle(comp)
        tables.append(_full(b"ctts", 1 if negative else 0, struct.pack(">I", len(r)) + b"".join(
            struct.pack(">Ii" if negative else ">II", c, v) for c, v in r)))
    if track.keys is not None:
        keys = [index[s] + 1 for s in samples if s in track.keys]
        tables.append(_full(b"stss", 0, struct.pack(">I", len(keys)) + b"".join(struct.pack(">I", k) for k in keys)))
    sizes = [track.sizes[i] for i in samples]
    tables.append(_full(b"stsz", 0, struct.pack(">II", 0, len(sizes)) + struct.pack(">%dI" % len(sizes), *sizes)))
    stsc = []
    for k, (_t, _n, chunk_samples) in enumerate(mine):
        entry = (len(chunk_samples), track.descs[chunk_samples[0]])
        if not stsc or (stsc[-1][1], stsc[-1][2]) != entry:
            stsc.append((k + 1, *entry))
    tables.append(_full(b"stsc", 0, struct.pack(">I", len(stsc)) + b"".join(struct.pack(">III", *e) for e in stsc)))
    tables.append(_full(b"co64", 0, struct.pack(">I", len(offsets)) + b"".join(struct.pack(">Q", o) for o in offsets)))

    def rebuild(box: _Box) -> bytes:
        if box.kind == b"stbl":
            kept = [_raw(f, c) for c in box.children if c.kind not in _DROPPED_IN_STBL]
            return _box(b"stbl", kept[0] + b"".join(tables) + b"".join(kept[1:]))   # stsd first, then the tables
        if box.kind == b"edts":
            return _box(b"edts", _full(b"elst", 1, struct.pack(">I", len(edits)) + b"".join(
                struct.pack(">QqI", d, m, 1 << 16) for d, m in edits)))
        if box.kind == b"tkhd":
            return _patch_duration(_raw(f, box), b"tkhd", sum(d for d, _m in edits))
        if box.kind == b"mdhd":
            return _patch_duration(_raw(f, box), b"mdhd", media_duration)
        if box.kind == b"tref":
            return b""                                   # it names tracks that are not in the copy (a timecode track)
        if box.children is not None:
            return _box(box.kind, b"".join(rebuild(c) for c in box.children))
        return _raw(f, box)

    trak = rebuild(track.box)
    if _find(track.box.children, b"edts") is None:            # no edit list in the clip: give the copy one
        tkhd_end = trak.index(b"tkhd") - 4
        size = struct.unpack_from(">I", trak, tkhd_end)[0]
        edts = _box(b"edts", _full(b"elst", 1, struct.pack(">I", len(edits)) + b"".join(struct.pack(">QqI", d, m, 1 << 16) for d, m in edits)))
        at = tkhd_end + size
        trak = trak[:at] + edts + trak[at:]
        trak = struct.pack(">I", len(trak)) + trak[4:]
    return trak, sum(d for d, _m in edits) * 1000.0 / movie_scale


def _running(durations: list[int]) -> list[int]:
    out, t = [], 0
    for d in durations:
        out.append(t)
        t += d
    return out


def trimmed_name(clip: str, folder: str | None = None, suffix: str = "_trim") -> Path:
    """Where a trimmed copy of ``clip`` goes: ``folder`` (beside the clip when None), named after it ("C0042_trim.MP4"), with
    "-2", "-3" … when that name is taken."""
    source = Path(clip)
    where = Path(folder) if folder else source.parent
    target = where / f"{source.stem}{suffix}{source.suffix}"
    n = 2
    while target.exists():
        target = where / f"{source.stem}{suffix}-{n}{source.suffix}"
        n += 1
    return target


def copy_clip(clip: str, folder: str, trim: tuple[float, float] | None, exact_start: bool,
              progress: Callable[[float], None] | None = None) -> str:
    """A copy of ``clip`` in ``folder``: trimmed (losslessly) when ``trim`` is (In, Out) in ms, else the file as it is. Answers its path."""
    import shutil

    Path(folder).mkdir(parents=True, exist_ok=True)
    if trim is not None:
        target = trimmed_name(clip, folder)
        cut(clip, str(target), trim[0], trim[1], exact_start=exact_start, progress=progress)
        return str(target)
    target = trimmed_name(clip, folder, suffix="")
    if target.exists() or target == Path(clip):
        target = trimmed_name(clip, folder, suffix="_copy")
    part = Path(str(target) + ".part")
    shutil.copyfile(clip, part)
    shutil.copystat(clip, part)
    os.replace(part, target)
    return str(target)
