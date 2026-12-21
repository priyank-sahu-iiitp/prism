"""E3: MISS recovery via DEFLATE stream resynchronization.

When a gap (overwritten/absent data) falls inside the IDAT stream, the
baseline carves the validated head and discards everything after the gap
(its stated open problem). E3 recovers post-gap scanlines:

  strategy 1 — stored-block resync: DEFLATE stored blocks carry a 5-byte
      header with 16-bit redundancy (LEN == ~NLEN) and are byte-aligned;
      scanning for them yields exact, self-verifying re-entry points.
  strategy 2 — bit-offset brute resync: attempt a raw-inflate restart at
      every (byte, bit) offset in the post-gap window, decoding into a
      synthetic 32 KB zero history. A candidate survives only if it parses
      cleanly through to the stream's final block, ends exactly at the
      stream end (4 Adler bytes left over), stays within the IHDR-derived
      output size, and every end-anchored scanline filter byte is valid.
  strategy 3 — filter-chain repair (pngfilter.py): the first recovered row
      references a lost predecessor; a synthetic zero row substitutes, the
      smear self-corrects downward and resets at the next filter-0/1 row.

The end-anchored alignment is the load-bearing trick: the resynced tail
runs to the known stream end, so its decoded length positions every
recovered row exactly within the image, even though an unknown number of
rows was lost in the gap.

Recovery is *partial and quantified*: the caller reports rows recovered /
total rows (scanline recovery rate), never "the file".
"""
from __future__ import annotations

import sys
import time
import zlib
from dataclasses import dataclass

_ZERO_WINDOW = b"\x00" * 32768
# Per-worker memory cap for the campaign. Time alone does not bound the
# restart path: the replay short-circuit can miss and fall back to a sweep,
# and one development case reached 2.5 GB. The cap is checked on the same
# counter the time budget already uses, so it costs one comparison per 1024
# search steps and needs no watchdog thread.
#
# 0 disables it. memory_cap_exceeded() reports the peak so a caller can record
# why an image was abandoned rather than guessing.
MEMORY_CAP_BYTES = 0
_peak_at_abort = 0


def set_memory_cap(mb: int) -> None:
    """Set the per-process cap in megabytes; 0 disables it.

    Refuses a non-zero cap this platform cannot enforce. The campaign's
    configuration is pre-registered, so a cap that silently does nothing
    would mean the run did not do what the deposit says it did.
    """
    global MEMORY_CAP_BYTES
    if mb and not _peak_rss():
        raise MemoryCapUnavailable(
            "a %d MB cap was requested but peak RSS cannot be read on this "
            "platform, so the cap could not be enforced" % mb)
    # MB here means MiB, 1024 * 1024. Every figure the campaign records or
    # reports is in those units: peak_rss_kb / 1024 in each per-image record,
    # the 3,773 MB measurement the cap was chosen from, and the driver's
    # admission gate, which divides Win32_OperatingSystem.FreePhysicalMemory
    # (KiB) by 1024. Enforcing 10^6 bytes instead made the real ceiling
    # 2,861 MiB, so an image peaking between 2,861 and 3,000 MiB was stopped
    # by a cap the records and the pre-registration both describe as 3,000 MB.
    MEMORY_CAP_BYTES = int(mb) * 1024 * 1024 if mb else 0


def _peak_rss() -> int:
    """Peak resident set of this process, from the OS, in bytes.

    Returns 0 when no source is available. A 0 disables the cap, so
    set_memory_cap() refuses to accept a cap it could not enforce rather than
    letting the configuration silently differ from the pre-registered one.

    Windows and Linux are both supported on purpose: the campaign harness
    runs the carver as a Windows process and the baselines through WSL, and
    an earlier version of this function existed only for Windows, so running
    the carver under Linux would have turned the cap off without saying so.
    """
    if sys.platform == "win32":
        try:
            import ctypes
            import ctypes.wintypes as w

            class _PMC(ctypes.Structure):
                _fields_ = [("cb", w.DWORD), ("PageFaultCount", w.DWORD),
                            ("PeakWorkingSetSize", ctypes.c_size_t),
                            ("WorkingSetSize", ctypes.c_size_t),
                            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                            ("QuotaPagedPoolUsage", ctypes.c_size_t),
                            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                            ("PagefileUsage", ctypes.c_size_t),
                            ("PeakPagefileUsage", ctypes.c_size_t)]

            m = _PMC()
            m.cb = ctypes.sizeof(_PMC)
            # (HANDLE)-1 is the current process; GetCurrentProcess() through
            # ctypes defaults to c_int and truncates the handle on 64-bit
            if not ctypes.windll.psapi.GetProcessMemoryInfo(
                    ctypes.c_void_p(-1), ctypes.byref(m), m.cb):
                return 0
            return int(m.PeakWorkingSetSize)
        except Exception:                                    # noqa: BLE001
            return 0

    # Linux: VmHWM is the high-water mark, which is what a cap needs; the
    # current VmRSS would let a spike pass unnoticed between two checks.
    try:
        with open("/proc/self/status", "r") as f:
            for line in f:
                if line.startswith("VmHWM:"):
                    return int(line.split()[1]) * 1024
    except Exception:                                        # noqa: BLE001
        pass
    try:
        import resource
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        # ru_maxrss is kilobytes on Linux, bytes on macOS
        return int(peak) * (1 if sys.platform == "darwin" else 1024)
    except Exception:                                        # noqa: BLE001
        return 0


class MemoryCapUnavailable(RuntimeError):
    """A cap was requested but this platform cannot report peak RSS."""


def memory_cap_exceeded() -> int:
    """Peak bytes recorded the last time the cap tripped, else 0."""
    return _peak_at_abort


class MemoryCapExceeded(Exception):
    """Raised when a search exceeds the per-worker memory cap. Handled where
    BudgetExceeded is, so an image is abandoned and recorded, not retried."""


_FEED_FIRST = 4096          # most wrong entry points die within bytes
_FEED_STEP = 1 << 16        # subsequent feeding step (size-bound checked)


@dataclass(frozen=True)
class Resync:
    payload_offset: int      # byte offset into the post-gap payload
    bit_offset: int          # 0..7, LSB-first (DEFLATE bit order)
    strategy: str            # "stored-block" | "bit-brute"
    tail_out: bytes          # decoded raw scanline bytes
    start_pos: int           # absolute output offset of tail_out[0]


def _check_memory_cap() -> None:
    """Raise if this worker has exceeded the cap. Called on the same counter
    the time deadline uses, so it costs one query per 256 byte offsets."""
    if not MEMORY_CAP_BYTES:
        return
    global _peak_at_abort
    p = _peak_rss()
    if p > MEMORY_CAP_BYTES:
        _peak_at_abort = p
        raise MemoryCapExceeded


def shift_bits(data: bytes, k: int) -> bytes:
    """Drop the first k bits (DEFLATE LSB-first order).

    DEFLATE reads bits least-significant-first, so the whole buffer viewed as
    a little-endian integer shifts right by k. Doing it that way is one C-level
    big-integer operation instead of a Python loop over every byte, which
    matters because the sweep shifts the entire payload eight times before it
    starts.
    """
    if k == 0:
        return data
    n = len(data)
    if n == 0:
        return data
    return (int.from_bytes(data, "little") >> k).to_bytes(n, "little")


def bit_slice(data: bytes, bitpos: int, nbytes: int) -> bytes:
    """`nbytes` bytes of `data` starting at bit `bitpos`, DEFLATE bit order.

    Equivalent to shift_bits(data, bitpos % 8)[bitpos // 8:][:nbytes] but it
    copies only the bytes asked for. The sweep used to materialise eight whole
    shifted payloads and then re-slice the tail of one of them on every
    attempt, which on a multi-megabyte payload is where the gigabytes went.
    """
    k = bitpos & 7
    i = bitpos >> 3
    if k == 0:
        return data[i:i + nbytes]
    chunk = data[i:i + nbytes + 1]
    n = len(chunk)
    if n == 0:
        return b""
    # same little-endian big-integer shift as shift_bits, on a small window:
    # C speed, and it never materialises a shifted copy of the whole payload
    return (int.from_bytes(chunk, "little") >> k).to_bytes(n, "little")[:nbytes]


def _try_entry_at_bit(payload: bytes, bitpos: int, *, expected_total: int,
                      stride: int, min_rows: int) -> tuple[bytes, int] | None:
    """Attempt a raw-inflate restart at an absolute bit position.

    The acceptance test is shared with _try_entry, so this accepts exactly the
    entry points the old buffering accepted; only the copying differs.
    """
    d = zlib.decompressobj(-15, zdict=_ZERO_WINDOW)
    avail = len(payload) - (bitpos >> 3)
    if avail <= 0:
        return None
    try:
        out = d.decompress(bit_slice(payload, bitpos, _FEED_FIRST))
        pos = _FEED_FIRST
        while not d.eof and pos < avail:
            out += d.decompress(bit_slice(payload, bitpos + pos * 8, _FEED_STEP))
            pos += _FEED_STEP
            if len(out) > expected_total:
                return None
    except zlib.error:
        return None
    return _validate_entry(d, out, expected_total=expected_total,
                           stride=stride, min_rows=min_rows)


def _try_entry(shifted_payload: bytes, offset: int, *, expected_total: int,
               stride: int, min_rows: int) -> tuple[bytes, int] | None:
    """Attempt a raw-inflate restart at `offset` into a shifted payload
    view. Returns (tail_out, start_pos) when the entry validates.

    This is the sweep's hot path. It must not copy the payload tail: the
    previous version began with `view = shifted_payload[offset:]`, which on a
    multi-megabyte payload copied megabytes for every one of millions of
    attempts. Slicing only the bytes actually fed keeps the copy at a few
    kilobytes and stays at C speed.
    """
    d = zlib.decompressobj(-15, zdict=_ZERO_WINDOW)
    avail = len(shifted_payload) - offset
    if avail <= 0:
        return None
    try:
        out = d.decompress(shifted_payload[offset:offset + _FEED_FIRST])
        pos = _FEED_FIRST
        # feed the rest in bounded steps so over-producing garbage entries
        # die on the size bound instead of inflating the whole tail
        while not d.eof and pos < avail:
            a = offset + pos
            out += d.decompress(shifted_payload[a:a + _FEED_STEP])
            pos += _FEED_STEP
            if len(out) > expected_total:
                return None
    except zlib.error:
        return None
    return _validate_entry(d, out, expected_total=expected_total,
                           stride=stride, min_rows=min_rows)


def _validate_entry(d, out: bytes, *, expected_total: int, stride: int,
                    min_rows: int) -> tuple[bytes, int] | None:
    """The acceptance test, unchanged, factored out so both entry paths share
    exactly one copy of it."""
    if not d.eof:
        return None  # never reached a final block: not the real stream end
    # the zlib wrapper's Adler-32 must be exactly what is left over
    # (bit-shifted views smear the very last byte, so allow 4 or 5)
    leftover = len(d.unused_data)
    if not 4 <= leftover <= 5:
        return None
    if not out:
        return None
    total = len(out)
    if total > expected_total:
        return None
    start_pos = expected_total - total  # end-anchored alignment
    first = -start_pos % stride
    if first < len(out):
        if max(out[first::stride]) > 4:
            return None
        n_rows = (total - first) // stride
    else:
        n_rows = 0
    if n_rows < min_rows:
        return None
    return out, start_pos


def find_stored_resync(payload: bytes, search_from: int, *,
                       expected_total: int, stride: int,
                       min_rows: int = 1,
                       deadline: float | None = None) -> Resync | None:
    """Strategy 1: scan for stored-block headers (LEN == ~NLEN)."""
    n = len(payload)
    shifted = {0: payload}
    i = max(search_from, 1)
    while i + 4 <= n:
        if deadline is not None and i % 4096 == 0 \
                and time.perf_counter() > deadline:
            return None
        ln = payload[i] | (payload[i + 1] << 8)
        nln = payload[i + 2] | (payload[i + 3] << 8)
        if ln ^ nln == 0xFFFF and ln:
            hdr = payload[i - 1]
            for k in range(0, 6):
                if (hdr >> k) >> 3:
                    continue       # padding bits above header not zero
                if (hdr >> (k + 1)) & 3:
                    continue       # BTYPE must be 00
                if k not in shifted:
                    shifted[k] = shift_bits(payload, k)
                hit = _try_entry(shifted[k], i - 1,
                                 expected_total=expected_total,
                                 stride=stride, min_rows=min_rows)
                if hit is not None:
                    return Resync(i - 1, k, "stored-block", hit[0], hit[1])
        i += 1
    return None


def bit_brute_resync(payload: bytes, search_from: int, *,
                     expected_total: int, stride: int,
                     min_rows: int = 1, window: int = 1 << 20,
                     deadline: float | None = None,
                     lean: bool = True) -> Resync | None:
    """Strategy 2: raw-inflate restart at every (byte, bit) offset within
    `window` bytes of the search start (resync points cluster just after
    the gap; the cap bounds worst-case sweep cost on large images).

    Visit order is offset-major, bit-minor in both modes, and the two entry
    helpers were verified to agree attempt-for-attempt, so the accepted entry
    does not depend on `lean`.

    lean=True shifts only the window each attempt feeds, with the same
    big-integer shift, so peak memory is independent of payload size. The
    earlier Python byte-loop version of that slice was the performance
    regression; with the big-integer slice it costs ~1.5x the time of the
    eight-buffer mode and removes the 8x-payload peak that was the binding
    constraint on large images. lean=False keeps the eight pre-shifted views
    for the ablation and for cross-checking the accepted entry.
    """
    end = min(len(payload) - 4, search_from + window)
    if lean:
        nbits = len(payload) * 8
        for off in range(search_from, end):
            if off % 256 == 0:
                if deadline is not None \
                        and time.perf_counter() > deadline:
                    return None
                _check_memory_cap()
            base = off * 8
            for k in range(8):
                if base + k >= nbits:
                    break
                hit = _try_entry_at_bit(payload, base + k,
                                        expected_total=expected_total,
                                        stride=stride, min_rows=min_rows)
                if hit is not None:
                    return Resync(off, k, "bit-brute", hit[0], hit[1])
        return None
    shifted = [shift_bits(payload, k) for k in range(8)]
    for off in range(search_from, end):
        if off % 256 == 0:
            if deadline is not None and time.perf_counter() > deadline:
                return None
            _check_memory_cap()
        for k in range(8):
            hit = _try_entry(shifted[k], off, expected_total=expected_total,
                             stride=stride, min_rows=min_rows)
            if hit is not None:
                return Resync(off, k, "bit-brute", hit[0], hit[1])
    return None


def head_extent(payloads, *, expected_total: int,
                stride: int) -> tuple[bytes, int]:
    """Decode the pre-gap stream until the first violation (zlib error,
    size bound, invalid filter byte). Returns (head_out trimmed to whole
    valid rows, input bytes consumed)."""
    d = zlib.decompressobj()
    out = bytearray()
    consumed = 0
    bad = False
    for p in payloads:
        p = bytes(p)
        step = 4096
        for i in range(0, len(p), step):
            piece = p[i:i + step]
            try:
                got = d.decompress(piece)
            except zlib.error:
                bad = True
                break
            prev_len = len(out)
            out += got
            consumed += len(piece)
            if len(out) > expected_total:
                bad = True
                break
            first = -prev_len % stride
            if prev_len + first < len(out) and got and \
                    max(out[prev_len + first::stride]) > 4:
                bad = True
                break
        if bad:
            break
    rows_ok = 0
    limit = min(len(out), expected_total)
    while (rows_ok + 1) * stride <= limit:
        if out[rows_ok * stride] > 4:
            break
        rows_ok += 1
    return bytes(out[:rows_ok * stride]), consumed
