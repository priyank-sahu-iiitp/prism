"""Probe: does the E2 combined-CRC screen accept frag2's true candidate?

frag2.dd layout (gen_trifrag seed 42): cut at png block 328.
True interior = image blocks 1..327 (prefix) + 336..357 (pool suffix).
Compares crc_check (ground truth oracle) against the cursor's combine
path step by step.
"""
from __future__ import annotations

import sys
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from pngcarver.crcmath import crc32_combine          # noqa: E402
from pngcarver.validate import (RepairContext, StreamValidator,  # noqa: E402
                               crc_check)
from pngcarver import jump, scan                      # noqa: E402

BS = 512
img = (HERE.parent.parent / "scenarios" / "frag2.dd").read_bytes()

w = jump.walk(img, 8)
c = w.fracture
print(f"fracture at {c}, type {w.fracture_type}, len {w.fracture_length}")

sigs = scan.scan(img)
anchor = sigs.chunk_signatures[b"IEND"][0]
ncs = anchor - 4
front = BS - (c % BS)
if front < 8:
    front += BS
back = ncs % BS
if back < 4:
    back += BS
interior = (12 + w.fracture_length) - front - back
n = interior // BS
head_end = c + front
tail_start = ncs - back
pool = list(range(head_end // BS, tail_start // BS))
print(f"front={front} back={back} n={n} pool={pool[0]}..{pool[-1]} "
      f"size={len(pool)}")

# true composition
f_true = 327  # blocks 1..327
suffix_true = pool[len(pool) - (n - f_true):]
blocks = pool[:f_true] + suffix_true
print(f"f*={f_true} rest={n - f_true} suffix={suffix_true[0]}..{suffix_true[-1]}")

ctx = RepairContext(
    data=img, blocksize=BS, chunk_offset=c,
    chunk_length=w.fracture_length, chunk_type=b"IDAT",
    front_size=front, back_size=back, next_chunk_start=ncs,
    stored_crc=int.from_bytes(img[ncs - 4:ncs], "big"),
    anchor_type=b"IEND")

print("crc_check on true candidate:", crc_check(ctx, blocks))

# now the cursor path
sv = StreamValidator(horizon=3)
file_prefix = img[0:head_end]
sv.begin_fracture(file_prefix, front_size=front, chunk_type=b"IDAT",
                  chunk_length=w.fracture_length)
print("stream enabled:", sv.enabled)
cur = sv.prefix_filter(ctx)
rej = cur.push(pool[:f_true])
print("push(head):", rej)
rej = cur.try_complete(suffix_true)
print("try_complete(suffix):", rej)
print("stats:", {k: v for k, v in sv.stats.items() if k != "latency_sample"})

# manual recompute of the combine pieces
node_crc_manual = zlib.crc32(img[c + 4:head_end])
for b in pool[:f_true]:
    node_crc_manual = zlib.crc32(img[b * BS:(b + 1) * BS], node_crc_manual)
suftail = b"".join(img[b * BS:(b + 1) * BS] for b in suffix_true) + \
    img[tail_start:ncs - 4]
manual_total = zlib.crc32(suftail, node_crc_manual)
combined = crc32_combine(node_crc_manual, zlib.crc32(suftail), len(suftail))
print(f"stored={ctx.stored_crc:#010x} manual={manual_total:#010x} "
      f"combined={combined:#010x}")
