"""PNG scanline filters (spec section 6): defilter and refilter.

Used by E3 MISS recovery to reconstruct viewable rows from a resynced
stream tail, where the first recovered row references a lost predecessor
(a synthetic zero row is substituted; Up/Average/Paeth smear then
self-corrects downward and resets at the next filter-0/1 row).
"""
from __future__ import annotations


def defilter_rows(raw: bytes, stride: int, bpp: int,
                  prev_row: bytes | None = None) -> list[bytearray]:
    """De-filter consecutive scanlines.

    `raw` holds whole rows (filter byte + stride-1 data each). `prev_row`
    is the de-filtered predecessor of the first row (None = synthetic
    zeros — the E3 boundary condition). Returns de-filtered rows.
    """
    width = stride - 1
    prev = bytearray(width) if prev_row is None else bytearray(prev_row)
    rows: list[bytearray] = []
    nrows = len(raw) // stride
    for r in range(nrows):
        base = r * stride
        ftype = raw[base]
        cur = bytearray(raw[base + 1:base + stride])
        if ftype == 1:    # Sub
            for i in range(bpp, width):
                cur[i] = (cur[i] + cur[i - bpp]) & 0xFF
        elif ftype == 2:  # Up
            for i in range(width):
                cur[i] = (cur[i] + prev[i]) & 0xFF
        elif ftype == 3:  # Average
            for i in range(width):
                a = cur[i - bpp] if i >= bpp else 0
                cur[i] = (cur[i] + ((a + prev[i]) >> 1)) & 0xFF
        elif ftype == 4:  # Paeth
            for i in range(width):
                a = cur[i - bpp] if i >= bpp else 0
                b = prev[i]
                c = prev[i - bpp] if i >= bpp else 0
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                if pa <= pb and pa <= pc:
                    pred = a
                elif pb <= pc:
                    pred = b
                else:
                    pred = c
                cur[i] = (cur[i] + pred) & 0xFF
        elif ftype != 0:
            raise ValueError(f"invalid filter type {ftype} in row {r}")
        rows.append(cur)
        prev = cur
    return rows


def encode_rows(rows, width_bytes: int) -> bytes:
    """Re-encode de-filtered rows as a filter-0 raw stream."""
    out = bytearray()
    for row in rows:
        out.append(0)
        out += row
        if len(row) != width_bytes:
            raise ValueError("row width mismatch")
    return bytes(out)
