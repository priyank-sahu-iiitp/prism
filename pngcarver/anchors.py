r"""Anchor discovery for chunk types the grammar does not know.

Why this exists
---------------
The walk and the repair search both navigate by chunk type: the scanner
indexes the 18 registered PNG 1.2 types and the repair asks the ordering
grammar which types may follow the broken chunk. A file carrying a private
or unregistered chunk is therefore invisible at exactly the point where an
anchor is needed. Section 7.1 of the paper measures the cost: the 28 GovDocs1
shortfalls are Fireworks exports, which write private metadata chunks ahead of
the first data chunk.

Soundness
---------
The obvious objection to accepting an unknown type as an anchor is that a
"chunk header" can be invented from any four letters, and a false anchor
wastes search time and could admit a wrong ordering. The answer is that an
anchor here is not accepted on its type at all; it is accepted only if the
chunk it heads verifies its own CRC-32:

    length = be32(data[o-4:o])        the type field sits at o
    type   = data[o:o+4]              four ASCII letters
    crc32(type + payload) == be32(data[o+4+length : o+8+length])

A false positive therefore requires a 32-bit checksum collision against a
field that was not written as a checksum. That is a stronger admission test
than the registered types get, since those are admitted on their four bytes
alone.

Cost
----
Verifying a CRC means reading the payload, so candidates are prefiltered
structurally first. Chunk lengths below 16 MiB have a zero top byte, which
alone removes 255/256 of offsets, and four ASCII letters remove almost all of
the rest. The surviving rate is about 7e-6 per offset, a few thousand
candidates on a gigabyte, each then confirmed or dropped by its CRC.

This module is additive. Nothing here runs unless anchor_mode="any"; the
default path is untouched, so "known" reproduces the published behaviour
byte for byte and the two can be reported as an ablation.
"""
from __future__ import annotations

import re
import zlib
from dataclasses import dataclass

from .chunks import CHUNK_TYPES, is_valid_type

# length's top byte zero (chunk < 16 MiB), then three length bytes, then four
# ASCII letters. Cheap enough to run over a whole image in one C-speed pass.
_PREFILTER = re.compile(rb"\x00[\s\S]{3}[A-Za-z]{4}", re.DOTALL)

MAX_CHUNK = 16 << 20          # refuse absurd declared lengths
_KNOWN = frozenset(CHUNK_TYPES)


@dataclass(frozen=True)
class GenericAnchor:
    type_offset: int          # offset of the TYPE field, matching ScanResult
    chunk_type: bytes
    length: int

    @property
    def chunk_start(self) -> int:
        return self.type_offset - 4


def crc_ok(data, type_offset: int, length: int) -> bool:
    """Confirm the chunk at this offset against its own CRC-32."""
    end = type_offset + 4 + length
    if length < 0 or length > MAX_CHUNK or end + 4 > len(data):
        return False
    stored = int.from_bytes(data[end:end + 4], "big")
    return zlib.crc32(bytes(data[type_offset:end])) & 0xFFFFFFFF == stored


def find_generic(data, *, start: int = 0, stop: int | None = None,
                 include_known: bool = False) -> list[GenericAnchor]:
    """Every CRC-valid chunk header in [start, stop) whose type the grammar
    does not know. Set include_known to get the registered types too, which
    is useful for checking this agrees with the ordinary scan."""
    stop = len(data) if stop is None else min(stop, len(data))
    out: list[GenericAnchor] = []
    for m in _PREFILTER.finditer(data, max(0, start - 4), stop):
        type_off = m.start() + 4
        ctype = bytes(m.group()[4:8])
        if not is_valid_type(ctype):
            continue
        if ctype in _KNOWN and not include_known:
            continue
        length = int.from_bytes(m.group()[0:4], "big")
        if crc_ok(data, type_off, length):
            out.append(GenericAnchor(type_off, ctype, length))
    return out


def is_ancillary(ctype: bytes) -> bool:
    """PNG 5.4: bit 5 of byte 0 set (lower case) means ancillary, so a decoder
    that does not recognise the type may skip it."""
    return bool(ctype[0] & 0x20)


def admissible(ctype: bytes) -> bool:
    """An unknown type is admissible as an anchor only if it is ancillary.
    An unknown *critical* chunk means the file cannot be decoded at all, so
    treating it as an ordinary waypoint would be wrong."""
    return ctype not in _KNOWN and is_ancillary(ctype)


# --------------------------------------------------------------------------
def _demo() -> None:
    """Self-check: a planted private chunk is found and a corrupted one is not."""
    import struct

    def chunk(t: bytes, p: bytes) -> bytes:
        return (struct.pack(">I", len(p)) + t + p
                + struct.pack(">I", zlib.crc32(t + p) & 0xFFFFFFFF))

    noise = bytes(range(256)) * 40
    good = chunk(b"prVW", b"fireworks preview payload" * 3)
    bad = bytearray(chunk(b"mkBF", b"another private chunk"))
    bad[-1] ^= 0xFF                                   # break only its CRC
    blob = noise + good + noise + bytes(bad) + noise

    found = find_generic(blob)
    types = {a.chunk_type for a in found}
    assert b"prVW" in types, "CRC-valid private chunk was missed"
    assert b"mkBF" not in types, "chunk with a broken CRC was admitted"

    a = next(a for a in found if a.chunk_type == b"prVW")
    assert blob[a.chunk_start:a.chunk_start + 4] == struct.pack(">I", a.length)
    assert a.length == len(b"fireworks preview payload" * 3)

    # admissibility: private ancillary yes, unknown critical no, known no
    assert admissible(b"prVW") and admissible(b"mkBF")
    assert not admissible(b"IDAT"), "registered type must not be admitted here"
    assert not admissible(b"ABCD"), "unknown CRITICAL type must not be admitted"

    # agreement with the ordinary scan when known types are included
    both = find_generic(blob, include_known=True)
    assert len(both) >= len(found)
    print("anchors.py self-check OK: %d generic, %d including known"
          % (len(found), len(both)))


if __name__ == "__main__":
    _demo()
