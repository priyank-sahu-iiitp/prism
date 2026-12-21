"""Single-pass signature scan over a (memory-mapped) disk image.

Indexes every PNG file signature and every chunk-type signature occurrence
in one C-speed regex pass. Offsets recorded for chunk types point at the
TYPE field (so the enclosing chunk would start at offset - 4).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .chunks import CHUNK_TYPES, PNG_SIGNATURE

_PATTERN = re.compile(
    b"|".join(re.escape(t) for t in (PNG_SIGNATURE, *CHUNK_TYPES))
)


@dataclass
class ScanResult:
    png_signatures: list[int] = field(default_factory=list)
    chunk_signatures: dict[bytes, list[int]] = field(default_factory=dict)

    @property
    def counts(self) -> dict[str, int]:
        out = {"PNG signature": len(self.png_signatures)}
        for t, offs in sorted(self.chunk_signatures.items()):
            out[t.decode("ascii")] = len(offs)
        return out


def scan(data) -> ScanResult:
    """Scan a bytes-like object (bytes, mmap) for all signatures."""
    result = ScanResult()
    sigs = result.chunk_signatures
    for m in _PATTERN.finditer(data):
        token = m.group()
        if token == PNG_SIGNATURE:
            result.png_signatures.append(m.start())
        else:
            sigs.setdefault(token, []).append(m.start())
    return result
