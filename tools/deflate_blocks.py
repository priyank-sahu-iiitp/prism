"""Block-level DEFLATE walker (RFC 1951) for accurate stored-block counting.

zlib does not expose block boundaries, and the byte-aligned heuristic in
corpus.py undercounts (it only fires when the previous block ended on a byte
boundary). This walks the real block structure: BFINAL/BTYPE per block, stored
blocks skipped by their LEN, Huffman blocks decoded to the end-of-block symbol.

`inflate_blocks` returns (output, blocks) where blocks is a list of
(btype, out_len). The caller validates output == zlib.decompress(...) and only
trusts the block tally when it matches — self-checking against a wrong walk.
"""
from __future__ import annotations

# RFC 1951 §3.2.5 length/distance base + extra-bit tables
_LEN_BASE = [3, 4, 5, 6, 7, 8, 9, 10, 11, 13, 15, 17, 19, 23, 27, 31, 35, 43,
             51, 59, 67, 83, 99, 115, 131, 163, 195, 227, 258]
_LEN_EXTRA = [0, 0, 0, 0, 0, 0, 0, 0, 1, 1, 1, 1, 2, 2, 2, 2, 3, 3, 3, 3,
              4, 4, 4, 4, 5, 5, 5, 5, 0]
_DIST_BASE = [1, 2, 3, 4, 5, 7, 9, 13, 17, 25, 33, 49, 65, 97, 129, 193, 257,
              385, 513, 769, 1025, 1537, 2049, 3073, 4097, 6145, 8193, 12289,
              16385, 24577]
_DIST_EXTRA = [0, 0, 0, 0, 1, 1, 2, 2, 3, 3, 4, 4, 5, 5, 6, 6, 7, 7, 8, 8,
               9, 9, 10, 10, 11, 11, 12, 12, 13, 13]
_CLEN_ORDER = [16, 17, 18, 0, 8, 7, 9, 6, 10, 5, 11, 4, 12, 3, 13, 2, 14, 1, 15]


class _Bits:
    def __init__(self, data: bytes) -> None:
        self.data = data
        self.pos = 0  # bit position

    def bit(self) -> int:
        b = (self.data[self.pos >> 3] >> (self.pos & 7)) & 1
        self.pos += 1
        return b

    def bits(self, n: int) -> int:
        v = 0
        for i in range(n):
            v |= self.bit() << i
        return v

    def align(self) -> None:
        self.pos = (self.pos + 7) & ~7


class _Huff:
    """Canonical Huffman decoder built from code lengths (RFC 1951 §3.2.2)."""

    def __init__(self, lengths: list[int]) -> None:
        maxlen = max(lengths) if lengths else 0
        bl_count = [0] * (maxlen + 1)
        for L in lengths:
            if L:
                bl_count[L] += 1
        code = 0
        next_code = [0] * (maxlen + 1)
        for bits in range(1, maxlen + 1):
            code = (code + bl_count[bits - 1]) << 1
            next_code[bits] = code
        # symbol lookup keyed by (length, code)
        self.table: dict[tuple[int, int], int] = {}
        for sym, L in enumerate(lengths):
            if L:
                self.table[(L, next_code[L])] = sym
                next_code[L] += 1

    def decode(self, br: _Bits) -> int:
        code = 0
        length = 0
        while True:
            code = (code << 1) | br.bit()
            length += 1
            sym = self.table.get((length, code))
            if sym is not None:
                return sym
            if length > 15:
                raise ValueError("bad Huffman code")


def _fixed_tables() -> tuple[_Huff, _Huff]:
    lit = [8] * 144 + [9] * 112 + [7] * 24 + [8] * 8
    dist = [5] * 30
    return _Huff(lit), _Huff(dist)


_FIXED_LIT, _FIXED_DIST = _fixed_tables()


def _read_dynamic(br: _Bits) -> tuple[_Huff, _Huff]:
    hlit = br.bits(5) + 257
    hdist = br.bits(5) + 1
    hclen = br.bits(4) + 4
    cl_lengths = [0] * 19
    for i in range(hclen):
        cl_lengths[_CLEN_ORDER[i]] = br.bits(3)
    cl_huff = _Huff(cl_lengths)
    lengths: list[int] = []
    while len(lengths) < hlit + hdist:
        sym = cl_huff.decode(br)
        if sym < 16:
            lengths.append(sym)
        elif sym == 16:
            lengths += [lengths[-1]] * (br.bits(2) + 3)
        elif sym == 17:
            lengths += [0] * (br.bits(3) + 3)
        else:  # 18
            lengths += [0] * (br.bits(7) + 11)
    return _Huff(lengths[:hlit]), _Huff(lengths[hlit:hlit + hdist])


def inflate_blocks(data: bytes) -> tuple[bytes, list[tuple[int, int]]]:
    """Inflate a raw DEFLATE stream, returning (output, [(btype, out_len)...])."""
    br = _Bits(data)
    out = bytearray()
    blocks: list[tuple[int, int]] = []
    while True:
        bfinal = br.bit()
        btype = br.bits(2)
        start = len(out)
        if btype == 0:
            br.align()
            ln = br.bits(16)
            br.bits(16)  # NLEN
            for _ in range(ln):
                out.append(br.bits(8))
        elif btype in (1, 2):
            lit, dist = (_FIXED_LIT, _FIXED_DIST) if btype == 1 else _read_dynamic(br)
            while True:
                sym = lit.decode(br)
                if sym == 256:
                    break
                if sym < 256:
                    out.append(sym)
                else:
                    si = sym - 257
                    length = _LEN_BASE[si] + br.bits(_LEN_EXTRA[si])
                    ds = dist.decode(br)
                    distance = _DIST_BASE[ds] + br.bits(_DIST_EXTRA[ds])
                    src = len(out) - distance
                    for k in range(length):
                        out.append(out[src + k])
        else:
            raise ValueError("reserved BTYPE 3")
        blocks.append((btype, len(out) - start))
        if bfinal:
            break
    return bytes(out), blocks
