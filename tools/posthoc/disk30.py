r"""Disk 30 of 2_frags_1st_missing_end_2nd_missing_start_with_filler.

The disk holds the head of lance-anderson (bytes 0..14,251,008), 36,352 bytes
of filler, and the tail of szabo-viktor (14,287,360..19,210,488). The carver
wrote one output. Ask, row by row, which original each row of that output
came from, and whose header the output carries.
"""
import struct
import sys
import zlib

OUT = ("I:/synthpng-outputs-550/campaign-phase1-carved/"
       "2_frags_1st_missing_end_2nd_missing_start_with_filler__30__synthpng/"
       "0.png")
SRC = "J:/synthpng/02-datasets/Hilgert_Dataset/png-source-files/png-source-files/"
A = SRC + "lance-anderson-1235010-unsplash.png"       # head on the disk
B = SRC + "szabo-viktor-1237096-unsplash.png"         # tail on the disk

CH = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}


def chunks(path):
    b = open(path, "rb").read()
    i, out = 8, []
    while i + 8 <= len(b):
        ln = struct.unpack(">I", b[i:i + 4])[0]
        typ = b[i + 4:i + 8]
        out.append((typ.decode("latin1"), ln, b[i + 8:i + 8 + ln]))
        i += 12 + ln
        if typ == b"IEND":
            break
    return out


def ihdr(cs):
    p = [c for c in cs if c[0] == "IHDR"][0][2]
    w, h, d, col, comp, filt, il = struct.unpack(">IIBBBBB", p[:13])
    return dict(w=w, h=h, depth=d, colour=col, interlace=il,
                stride=1 + -(-w * CH[col] * d // 8))


def unfilter(raw, st, bpp):
    """Reconstruct pixel rows from filtered scanlines (PNG filters 0-4)."""
    out, prev = [], bytearray(st - 1)
    for i in range(0, len(raw) - st + 1, st):
        f = raw[i]
        cur = bytearray(raw[i + 1:i + st])
        if f == 1:
            for x in range(bpp, len(cur)):
                cur[x] = (cur[x] + cur[x - bpp]) & 255
        elif f == 2:
            for x in range(len(cur)):
                cur[x] = (cur[x] + prev[x]) & 255
        elif f == 3:
            for x in range(len(cur)):
                a = cur[x - bpp] if x >= bpp else 0
                cur[x] = (cur[x] + ((a + prev[x]) >> 1)) & 255
        elif f == 4:
            for x in range(len(cur)):
                a = cur[x - bpp] if x >= bpp else 0
                c = prev[x - bpp] if x >= bpp else 0
                b = prev[x]
                pp = a + b - c
                pa, pb, pc = abs(pp - a), abs(pp - b), abs(pp - c)
                pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                cur[x] = (cur[x] + pr) & 255
        out.append(bytes(cur))
        prev = cur
    return out


def rows(path):
    """Reconstructed pixel rows, which is what a viewer would show."""
    cs = chunks(path)
    hd = ihdr(cs)
    raw = zlib.decompressobj().decompress(
        b"".join(c[2] for c in cs if c[0] == "IDAT"))
    bpp = max(1, CH[hd["colour"]] * hd["depth"] // 8)
    return hd, unfilter(raw, hd["stride"], bpp), cs


ho, ro, cso = rows(OUT)
ha, ra, _ = rows(A)
hb, rb, _ = rows(B)

print("output   %dx%d depth=%d colour=%d stride=%d rows=%d  IDATs=%d bytes=%d"
      % (ho["w"], ho["h"], ho["depth"], ho["colour"], ho["stride"], len(ro),
         sum(1 for c in cso if c[0] == "IDAT"),
         sum(c[1] for c in cso if c[0] == "IDAT")))
print("lance-A  %dx%d depth=%d colour=%d stride=%d rows=%d"
      % (ha["w"], ha["h"], ha["depth"], ha["colour"], ha["stride"], len(ra)))
print("szabo-V  %dx%d depth=%d colour=%d stride=%d rows=%d"
      % (hb["w"], hb["h"], hb["depth"], hb["colour"], hb["stride"], len(rb)))
print("chunks in output:",
      [(c[0], c[1]) for c in cso if c[0] != "IDAT"])
print()

if ho["stride"] != ha["stride"]:
    print("output stride differs from lance-anderson -- header not A's")
if ho["stride"] != hb["stride"]:
    print("output stride differs from szabo-viktor   -- header not B's")

# row-by-row attribution, same index in each original
n = len(ro)
tag = []
for i in range(n):
    a = i < len(ra) and ro[i] == ra[i]
    b = i < len(rb) and ro[i] == rb[i]
    tag.append("A" if a and not b else "B" if b and not a
               else "both" if a and b else ".")
from collections import Counter  # noqa: E402
print("row attribution over %d output rows:" % n, Counter(tag))

# contiguous runs
runs, cur, start = [], tag[0], 0
for i in range(1, n + 1):
    if i == n or tag[i] != cur:
        runs.append((cur, start, i - 1, i - start))
        if i < n:
            cur, start = tag[i], i
print("\nruns (label, first row, last row, length):")
for r in runs:
    if r[3] >= 8 or r[0] != ".":
        print("   %-4s %7d .. %7d  (%d)" % r)
sys.stdout.flush()
