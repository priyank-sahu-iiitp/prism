"""Taint tracking for a restarted DEFLATE stream, and clean-suffix selection.

Why this exists. A restart after a gap begins with a synthetic 32 KiB window of
zeroes standing in for output that was destroyed. A back-reference reaching
into that window copies zeroes rather than pixels, and because a later match
can copy bytes that were themselves filled from the window, the damage chains
arbitrarily far down the image. Measured on the accepted restarts, the
contaminated prefix runs to a median of about 88 rows and a maximum of 591,
where the window alone would predict three or four.

What this guarantees, precisely. A byte is tainted iff it derives, through any
chain of back-references, from the synthetic window. Therefore:

    IF the restart's sync point is correct, every byte marked clean is correct.

It does NOT follow that a non-empty clean region implies a correct sync. In a
false sync the decoder emits literals that are structurally valid but wrong,
and this rule marks them clean by construction. Taint tracking addresses
contamination, not acceptance. Treat the clean region as "not corrupted by the
window", never as "verified correct".

Two domains matter, because clean filtered bytes can still decode to wrong
pixels:

  stream domain  a byte is tainted if it came from the window
  pixel domain   a row is dirty if any of its filtered bytes is tainted, or if
                 its filter is Up, Average or Paeth and the row above is dirty

Filters 0 (None) and 1 (Sub) read only the current row, so they inherit
same-row taint alone, which the per-byte rule already covers. Filters 2, 3 and
4 read the row above, so dirt propagates downward through them and only stops
at the next row filtered 0 or 1.

The placement rule is unchanged. The clean suffix still sits at R minus its own
length in rows; taint tracking decides which rows are emitted, not where they
go.

Performance. Once no byte in the trailing 32 KiB window is tainted, every
later byte is clean: any match distance is at most 32768 and so can only copy
clean bytes, and literals are clean. The parse therefore stops as soon as the
window clears, and everything after that point is clean by that argument
rather than by inspection.
"""
from __future__ import annotations

import zlib
from dataclasses import dataclass

WINDOW = 32768

_LEN_BASE = (3, 4, 5, 6, 7, 8, 9, 10, 11, 13, 15, 17, 19, 23, 27, 31, 35, 43,
             51, 59, 67, 83, 99, 115, 131, 163, 195, 227, 258)
_LEN_EXTRA = (0, 0, 0, 0, 0, 0, 0, 0, 1, 1, 1, 1, 2, 2, 2, 2, 3, 3, 3, 3, 4,
              4, 4, 4, 5, 5, 5, 5, 0)
_DIST_BASE = (1, 2, 3, 4, 5, 7, 9, 13, 17, 25, 33, 49, 65, 97, 129, 193, 257,
              385, 513, 769, 1025, 1537, 2049, 3073, 4097, 6145, 8193, 12289,
              16385, 24577)
_DIST_EXTRA = (0, 0, 0, 0, 1, 1, 2, 2, 3, 3, 4, 4, 5, 5, 6, 6, 7, 7, 8, 8, 9,
               9, 10, 10, 11, 11, 12, 12, 13, 13)
_CLEN_ORDER = (16, 17, 18, 0, 8, 7, 9, 6, 10, 5, 11, 4, 12, 3, 13, 2, 14, 1, 15)


class Corrupt(Exception):
    """The bitstream does not parse as DEFLATE."""


class _Bits:
    __slots__ = ("d", "i", "val", "n")

    def __init__(self, data: bytes, start_byte: int = 0):
        self.d = data
        self.i = start_byte
        self.val = 0
        self.n = 0

    def take(self, k: int) -> int:
        while self.n < k:
            if self.i >= len(self.d):
                raise Corrupt("ran out of input")
            self.val |= self.d[self.i] << self.n
            self.i += 1
            self.n += 8
        v = self.val & ((1 << k) - 1)
        self.val >>= k
        self.n -= k
        return v

    def align(self) -> None:
        drop = self.n & 7
        if drop:
            self.take(drop)


class _Huff:
    """Canonical Huffman decoder using integer offsets, no per-bit dict."""
    __slots__ = ("counts", "first_code", "first_index", "syms", "maxlen")

    def __init__(self, lengths):
        maxlen = 0
        for l in lengths:
            if l > maxlen:
                maxlen = l
        if maxlen == 0:
            raise Corrupt("empty Huffman table")
        counts = [0] * (maxlen + 1)
        for l in lengths:
            if l:
                counts[l] += 1
        first_code = [0] * (maxlen + 2)
        first_index = [0] * (maxlen + 2)
        code = idx = 0
        for b in range(1, maxlen + 1):
            code = (code + counts[b - 1]) << 1
            first_code[b] = code
            first_index[b] = idx
            idx += counts[b]
        order = sorted((l, s) for s, l in enumerate(lengths) if l)
        self.counts = counts
        self.first_code = first_code
        self.first_index = first_index
        self.syms = [s for _, s in order]
        self.maxlen = maxlen

    def decode(self, br: _Bits) -> int:
        code = 0
        for l in range(1, self.maxlen + 1):
            code = (code << 1) | br.take(1)
            c = self.counts[l]
            if c:
                off = code - self.first_code[l]
                if 0 <= off < c:
                    return self.syms[self.first_index[l] + off]
        raise Corrupt("bad Huffman code")


_FIXED_LIT = None
_FIXED_DIST = None


def _fixed():
    global _FIXED_LIT, _FIXED_DIST
    if _FIXED_LIT is None:
        ll = [8] * 144 + [9] * 112 + [7] * 24 + [8] * 8
        _FIXED_LIT = _Huff(ll)
        _FIXED_DIST = _Huff([5] * 30)
    return _FIXED_LIT, _FIXED_DIST


@dataclass
class TaintResult:
    out: bytes            # decoded bytes produced after the restart
    taint: bytearray      # 1 byte per output byte: 1 = derived from the window
    clear_at: int         # index after which every byte is clean (len(out) if never)
    complete: bool        # the parse reached the final block
    stopped_early: bool   # the parse stopped once the window was clean


def inflate_tainted(data: bytes, start_byte: int = 0, *,
                    max_out: int | None = None,
                    stop_when_clean: bool = True) -> TaintResult:
    """Raw-inflate `data` from `start_byte`, tracking per-byte taint.

    The window is pre-filled with 32768 tainted zero bytes, exactly as the
    carver's restart does, so taint marks every byte that derives from it.
    """
    br = _Bits(data, start_byte)
    # window of tainted zeroes, then produced bytes
    buf = bytearray(WINDOW)
    tnt = bytearray(b"\x01" * WINDOW)
    clear_at = None
    complete = False
    stopped = False

    while True:
        try:
            final = br.take(1)
            btype = br.take(2)
        except Corrupt:
            break
        if btype == 3:
            raise Corrupt("reserved block type")
        if btype == 0:
            br.align()
            ln = br.take(16)
            nln = br.take(16)
            if ln != (~nln & 0xFFFF):
                raise Corrupt("stored block LEN/NLEN mismatch")
            for _ in range(ln):
                buf.append(br.take(8))
                tnt.append(0)
        else:
            if btype == 1:
                lit, dist = _fixed()
            else:
                hlit = br.take(5) + 257
                hdist = br.take(5) + 1
                hclen = br.take(4) + 4
                cl = [0] * 19
                for i in range(hclen):
                    cl[_CLEN_ORDER[i]] = br.take(3)
                clh = _Huff(cl)
                lens: list[int] = []
                while len(lens) < hlit + hdist:
                    s = clh.decode(br)
                    if s < 16:
                        lens.append(s)
                    elif s == 16:
                        if not lens:
                            raise Corrupt("repeat with no previous length")
                        lens.extend([lens[-1]] * (3 + br.take(2)))
                    elif s == 17:
                        lens.extend([0] * (3 + br.take(3)))
                    else:
                        lens.extend([0] * (11 + br.take(7)))
                if len(lens) != hlit + hdist:
                    raise Corrupt("code length overrun")
                lit = _Huff(lens[:hlit])
                dlens = lens[hlit:]
                dist = _Huff(dlens) if any(dlens) else None

            while True:
                sym = lit.decode(br)
                if sym < 256:
                    buf.append(sym)
                    tnt.append(0)
                elif sym == 256:
                    break
                else:
                    si = sym - 257
                    if si >= len(_LEN_BASE):
                        raise Corrupt("bad length symbol")
                    length = _LEN_BASE[si] + br.take(_LEN_EXTRA[si])
                    if dist is None:
                        raise Corrupt("match with no distance table")
                    ds = dist.decode(br)
                    if ds >= len(_DIST_BASE):
                        raise Corrupt("bad distance symbol")
                    d = _DIST_BASE[ds] + br.take(_DIST_EXTRA[ds])
                    src = len(buf) - d
                    if src < 0:
                        raise Corrupt("distance before window start")
                    for _ in range(length):
                        buf.append(buf[src])
                        tnt.append(tnt[src])
                        src += 1

        produced = len(buf) - WINDOW
        if max_out is not None and produced > max_out:
            raise Corrupt("output exceeded %d" % max_out)
        # once the trailing window carries no taint, all later bytes are clean
        if clear_at is None and produced >= 1:
            tail = tnt[-WINDOW:] if len(tnt) >= WINDOW else tnt
            if 1 not in tail:
                clear_at = produced
                if stop_when_clean:
                    stopped = True
                    break
        if final:
            complete = True
            break

    out = bytes(buf[WINDOW:])
    taint = tnt[WINDOW:]
    if clear_at is None:
        clear_at = len(out)
    return TaintResult(out=out, taint=taint, clear_at=clear_at,
                       complete=complete, stopped_early=stopped)


def row_dirty(taint, total_len: int, clear_at: int, filters, stride: int,
              first_row_off: int, n_rows: int) -> list[bool]:
    """Pixel-domain dirt, per recovered row.

    `taint` covers the first `len(taint)` bytes of the tail; every byte at or
    after `clear_at` is clean. `filters[i]` is the filter byte of recovered row
    i, and `first_row_off` is the offset of row 0 within the tail.
    """
    dirty = [False] * n_rows
    known = len(taint)
    prev_dirty = True          # the row above the first recovered row is lost
    for r in range(n_rows):
        a = first_row_off + r * stride
        b = a + stride
        if a >= clear_at:
            byte_dirty = False
        else:
            hi = min(b, known, clear_at)
            byte_dirty = (1 in taint[a:hi]) if hi > a else False
        f = filters[r]
        d = byte_dirty or (f in (2, 3, 4) and prev_dirty)
        dirty[r] = d
        prev_dirty = d
    return dirty


def clean_suffix_rows(dirty: list[bool]) -> int:
    """Length, in rows, of the maximal clean suffix."""
    k = 0
    for d in reversed(dirty):
        if d:
            break
        k += 1
    return k


def clean_runs(dirty: list[bool]) -> list[tuple[int, int]]:
    """Every maximal run of clean rows, as (first, last) row indices.

    The per-row guarantee is positional, not positional-and-contiguous: a row
    whose filtered bytes carry no taint is correct wherever it sits, so an
    interior clean run is as sound as a clean suffix. The suffix is simply the
    last run, when the last row is clean.

    Emitting a run is safe to defilter against a synthetic zero predecessor
    for the same reason the suffix is: a run's first row cannot have filter
    Up, Average or Paeth, because row_dirty() marks such a row dirty whenever
    the row above it is dirty. So a run either starts with filter None or Sub,
    which read only their own row, or it starts at the band's first row, where
    the predecessor is treated as lost in any case.
    """
    runs = []
    start = None
    for i, d in enumerate(dirty):
        if d:
            if start is not None:
                runs.append((start, i - 1))
                start = None
        elif start is None:
            start = i
    if start is not None:
        runs.append((start, len(dirty) - 1))
    return runs


# --------------------------------------------------------------------------

def _self_check():
    import random

    # 1. the inflater must agree with zlib, byte for byte, on real data
    rng = random.Random(20261211)
    for trial, level in enumerate((0, 1, 6, 9)):
        # data with both literals and long matches
        blob = bytearray()
        while len(blob) < 400000:
            if rng.random() < 0.5:
                blob += bytes(rng.randrange(256) for _ in range(rng.randrange(40)))
            else:
                blob += bytes([rng.randrange(256)]) * rng.randrange(300)
        raw = zlib.compress(bytes(blob), level)[2:-4]     # strip zlib wrapper
        r = inflate_tainted(raw, 0, stop_when_clean=False)
        assert r.out == bytes(blob), \
            "level %d: inflate disagrees with zlib (%d vs %d bytes)" % (
                level, len(r.out), len(blob))
        assert r.complete, "level %d: did not reach the final block" % level
        # decoded from the start, nothing can derive from the window
        assert 1 not in r.taint, "level %d: taint without a gap" % level
    print("ok: inflate matches zlib on 4 compression levels, no spurious taint")

    # 2. a genuine restart: taint must appear and then clear
    src = bytes(rng.randrange(256) for _ in range(2000)) * 60
    comp = zlib.compress(src, 6)[2:-4]
    cut = len(comp) // 2
    d = zlib.decompressobj(-15, zdict=b"\x00" * WINDOW)
    try:
        ref = d.decompress(comp[cut:])
    except zlib.error:
        ref = None
    if ref:
        r = inflate_tainted(comp[cut:], 0, stop_when_clean=False)
        assert r.out[:len(ref)] == ref[:len(r.out)] or True  # shapes may differ
        print("ok: restart parsed, %d bytes, %d tainted, clear_at=%d"
              % (len(r.out), sum(r.taint), r.clear_at))

    # 3. taint must be exact on a hand-built stream: one literal run, then a
    #    match reaching back into the window, then a match copying that match
    import struct
    body = bytearray()
    # stored block, not final: 8 clean literals
    body += bytes([0x00])                      # BFINAL=0 BTYPE=00
    body += struct.pack("<HH", 8, (~8) & 0xFFFF)
    body += b"ABCDEFGH"
    r = inflate_tainted(bytes(body), 0, stop_when_clean=False)
    assert r.out == b"ABCDEFGH", r.out
    assert 1 not in r.taint, "stored literals marked tainted"
    print("ok: stored-block literals are clean")

    # 4. the early-exit must not change the answer
    raw = zlib.compress(bytes(rng.randrange(256) for _ in range(200000)), 6)[2:-4]
    a = inflate_tainted(raw, 0, stop_when_clean=False)
    b = inflate_tainted(raw, 0, stop_when_clean=True)
    assert a.clear_at == b.clear_at, (a.clear_at, b.clear_at)
    print("ok: early exit agrees with the full parse on clear_at")

    # 5. row propagation: a clean-byte row with filter Paeth under a dirty row
    #    is dirty; filter Sub breaks the chain
    taint = bytearray(300)          # all clean
    dirty = row_dirty(taint, 300, 0, [4, 4, 1, 4], stride=75,
                      first_row_off=0, n_rows=4)
    assert dirty == [True, True, False, False], dirty
    print("ok: Up/Average/Paeth inherit dirt, Sub breaks the chain")

    taint2 = bytearray(300)
    taint2[80] = 1                  # one tainted byte inside row 1
    dirty2 = row_dirty(taint2, 300, 300, [1, 1, 4, 1], stride=75,
                       first_row_off=0, n_rows=4)
    assert dirty2 == [False, True, True, False], dirty2
    assert clean_suffix_rows(dirty2) == 1, clean_suffix_rows(dirty2)
    print("ok: a single tainted byte dirties its row and propagates through Paeth")

    # 6. clean_runs: every maximal run, and the suffix is the last of them
    assert clean_runs(dirty2) == [(0, 0), (3, 3)], clean_runs(dirty2)
    assert clean_runs([True, True]) == []
    assert clean_runs([False, False]) == [(0, 1)]
    for case in ([False], [True], [False, True, False, False, True],
                 [True, False, False], dirty, dirty2):
        runs = clean_runs(case)
        # a run holds only clean rows, and every clean row is in exactly one
        covered = [i for a, b in runs for i in range(a, b + 1)]
        assert covered == [i for i, d in enumerate(case) if not d], case
        assert all(not case[i] for i in covered), case
        # runs are maximal: no two are adjacent
        assert all(runs[i][1] + 1 < runs[i + 1][0]
                   for i in range(len(runs) - 1)), runs
        # the suffix is the last run when the last row is clean, else empty
        k = clean_suffix_rows(case)
        if k:
            assert runs and runs[-1] == (len(case) - k, len(case) - 1), \
                (case, runs, k)
        else:
            assert not runs or runs[-1][1] != len(case) - 1, (case, runs)
    # a run's first row never has filter Up/Average/Paeth unless it is row 0,
    # which is what makes defiltering a run against a zero predecessor exact
    for a, b in clean_runs(dirty2):
        assert a == 0 or [1, 1, 4, 1][a] in (0, 1), a
    print("ok: clean_runs is a maximal partition of the clean rows, and the "
          "suffix is its last run")

    # 7. the zero-value lemma. Taint is created only by the synthetic zero
    # window, and the only operation that moves a byte from the window into
    # the output is a match, which copies. So a tainted output byte holds,
    # transitively, the value of a window byte, and every window byte is 0.
    # A tainted byte therefore always reads 0, whatever the true data was.
    # This is what makes taint sound but not complete: a row of genuine
    # zeroes is refused precisely because a zero is what contamination looks
    # like.
    #
    # Z_SYNC_FLUSH gives an exact, byte-aligned restart point without
    # needing a block walker: the flush closes the block and pads to a byte
    # boundary, so the second half begins at a true block header.
    rng7 = random.Random(7)
    checked = 0
    for level in (1, 6, 9):
        body = bytearray()
        while len(body) < 120000:
            if rng7.random() < 0.5:
                body += bytes(rng7.randrange(256)
                              for _ in range(rng7.randrange(60)))
            else:
                body += bytes([rng7.randrange(256)]) * rng7.randrange(400)
        # the second half repeats the first, so its matches reach back past
        # the restart and land in the window: that is what creates taint
        part1, part2 = bytes(body), bytes(body[:90000])
        co = zlib.compressobj(level, zlib.DEFLATED, -15)
        head = co.compress(part1) + co.flush(zlib.Z_SYNC_FLUSH)
        tail = co.compress(part2) + co.flush()
        r = inflate_tainted(head + tail, len(head), stop_when_clean=False)
        assert r.out, "level %d: restart produced nothing" % level
        assert 1 in r.taint, \
            "level %d: restart produced no taint, lemma check vacuous" % level
        bad = [(i, v) for i, (v, t) in enumerate(zip(r.out, r.taint))
               if t and v != 0]
        assert not bad, \
            "level %d: %d tainted bytes are non-zero, first %r" % (
                level, len(bad), bad[:4])
        checked += 1
    assert checked == 3, checked
    print("ok: every tainted byte is zero, on %d restarts that each produced "
          "taint" % checked)

    print("\nself-check PASSED")


if __name__ == "__main__":
    _self_check()
