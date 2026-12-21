"""Chunk-jump validation of contiguous chunk runs.

Walks chunks from a given offset using the length field to jump and the
per-chunk CRC32 as the validation oracle (the baseline's phase 1). Stops at
IEND (complete) or at the first chunk that fails validation (fracture).

A fracture where the 8-byte chunk header itself is readable and plausible
is repairable (the carver knows the broken chunk's type and claimed length);
a fracture with an unreadable/garbage header is terminal.
"""
from __future__ import annotations

import struct
import zlib
from dataclasses import dataclass, field

from .chunks import is_valid_type

_MAX_CHUNK_LEN = 0x7FFFFFFF


@dataclass(frozen=True)
class Chunk:
    offset: int          # offset of the LENGTH field
    length: int          # declared data length
    type: bytes
    end: int             # one past the CRC field


@dataclass
class WalkResult:
    chunks: list[Chunk] = field(default_factory=list)
    complete: bool = False
    end: int | None = None              # one past IEND's CRC when complete
    fracture: int | None = None         # offset of the failing chunk
    fracture_type: bytes | None = None  # None => header unreadable, terminal
    fracture_length: int | None = None
    plte_seen: bool = False


def walk(data, offset: int, *, plte_seen: bool = False) -> WalkResult:
    """Walk chunks starting at `offset` (the LENGTH field of a chunk)."""
    n = len(data)
    r = WalkResult(plte_seen=plte_seen)
    off = offset
    while True:
        if off + 12 > n:
            r.fracture = off
            return r
        length = struct.unpack(">I", data[off:off + 4])[0]
        ctype = bytes(data[off + 4:off + 8])
        if not is_valid_type(ctype) or length > _MAX_CHUNK_LEN:
            r.fracture = off
            return r
        end = off + 12 + length
        if end > n:
            # header plausible but data/CRC run past EOF -> repairable
            r.fracture = off
            r.fracture_type = ctype
            r.fracture_length = length
            return r
        crc_stored = struct.unpack(">I", data[end - 4:end])[0]
        crc_calc = zlib.crc32(data[off + 4:end - 4])
        if crc_stored != crc_calc:
            r.fracture = off
            r.fracture_type = ctype
            r.fracture_length = length
            return r
        r.chunks.append(Chunk(off, length, ctype, end))
        if ctype == b"PLTE":
            r.plte_seen = True
        if ctype == b"IEND":
            r.complete = True
            r.end = end
            return r
        off = end
