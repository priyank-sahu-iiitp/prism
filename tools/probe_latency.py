"""Empirical rejection-latency probe (roadmap 0.2: 'measure the rejection
latency empirically').

Builds the zlib stream state at frag3's fracture, then feeds every
available block as a hypothetical continuation and measures how many
blocks/bytes of inflation each survives before zlib error / size bound /
filter-byte check fires. Distinguishes random-filler blocks from
misaligned true-content blocks.
"""
from __future__ import annotations

import sys
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from pngcarver.chunks import parse_ihdr  # noqa: E402

BS = 512
img = (HERE.parent.parent / "scenarios" / "frag3.dd").read_bytes()

# frag3 layout (gen_trifrag seed 42): png blocks 0..350, cuts at 58, 328,
# 8 filler blocks after each fragment
# frag0: img blocks 0..57 (=png 0..57), filler 58..65,
# frag1: img blocks 66..335 (=png 58..327), filler 336..343,
# frag2: img blocks 344..366 (=png 328..350), filler 367..374
ihdr = parse_ihdr(img[16:29])
stride = ihdr.stride
expected = ihdr.expected_raw_size
print(f"IHDR {ihdr.width}x{ihdr.height} ct={ihdr.color_type} "
      f"stride={stride} expected_raw={expected}")

# IDAT starts: find first IDAT chunk
import struct
off = 8
idat_data_start = None
while off < len(img):
    ln = struct.unpack(">I", img[off:off+4])[0]
    ct = img[off+4:off+8]
    if ct == b"IDAT":
        idat_data_start = off + 8
        idat_len = ln
        break
    off += 12 + ln

print(f"IDAT data at {idat_data_start}, len {idat_len}")

# build state: payload through end of frag0 (img bytes idat_data_start..58*512)
head_payload = img[idat_data_start:58 * BS]
base = zlib.decompressobj()
out0 = base.decompress(head_payload)
print(f"fed {len(head_payload)} head payload bytes -> {len(out0)} out")


def probe(first_block: int, follow: str) -> tuple[int, int, str]:
    """Feed blocks starting at first_block (continuing per `follow`:
    'seq' = sequential image blocks). Return (blocks_fed, approx_bytes,
    reason)."""
    d = base.copy()
    pos = len(out0)
    b = first_block
    fed = 0
    while fed < 64:
        raw = img[b * BS:(b + 1) * BS]
        try:
            out = d.decompress(raw)
        except zlib.error:
            return fed + 1, fed * BS, "zlib-error"
        pos += len(out)
        if pos > expected:
            return fed + 1, fed * BS, "size-exceeded"
        first = -(pos - len(out)) % stride
        if first < len(out) and out and max(out[first::stride]) > 4:
            return fed + 1, fed * BS, "bad-filter"
        if d.unused_data:
            return fed + 1, fed * BS, "trailing"
        fed += 1
        b += 1
    return fed, fed * BS, "survived-64"


import collections
groups = {
    "filler(random)": list(range(58, 66)) + list(range(336, 344)),
    "true-misaligned": list(range(67, 200, 7)),  # frag1 blocks, wrong position
    "true-correct": [66],                        # the actual continuation
}
for name, blocks in groups.items():
    res = [probe(b, "seq") for b in blocks]
    depths = [r[0] for r in res]
    reasons = collections.Counter(r[2] for r in res)
    print(f"{name:18s} n={len(res):3d} death-depth blocks: "
          f"min={min(depths)} mean={sum(depths)/len(depths):.1f} "
          f"max={max(depths)}  reasons={dict(reasons)}")
