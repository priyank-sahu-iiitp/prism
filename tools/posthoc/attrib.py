r"""Attribute each row of a carved output to one of the disk's ground-truth
sources, by reconstructed pixel row at the same index.

usage: attrib.py <output.png> <gt.json> <src_dir> [--quiet]
"""
import json
import os
import struct
import sys
import zlib
from collections import Counter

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
    w, h, d, col, _comp, _filt, il = struct.unpack(">IIBBBBB", p[:13])
    return dict(w=w, h=h, depth=d, colour=col, interlace=il,
                stride=1 + -(-w * CH[col] * d // 8))


def unfilter(raw, st, bpp):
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
    cs = chunks(path)
    hd = ihdr(cs)
    raw = zlib.decompressobj().decompress(
        b"".join(c[2] for c in cs if c[0] == "IDAT"))
    bpp = max(1, CH[hd["colour"]] * hd["depth"] // 8)
    return hd, unfilter(raw, hd["stride"], bpp), cs


def attribute(out_png, gt_json, src_dir):
    gt = json.load(open(gt_json, encoding="utf-8"))
    names = [os.path.basename(f["name"]) for f in gt["files"]]
    ho, ro, cso = rows(out_png)
    srcs = {}
    for n in names:
        p = os.path.join(src_dir, n)
        if not os.path.exists(p):
            continue
        try:
            h, r, _ = rows(p)
        except Exception as e:                                  # noqa: BLE001
            srcs[n] = ("ERR", str(e)[:40])
            continue
        if h["interlace"]:
            srcs[n] = ("INTERLACED", h)
            continue
        srcs[n] = (h, r)
    tags = []
    for i in range(len(ro)):
        hits = [n for n, v in srcs.items()
                if isinstance(v[0], dict) and v[0]["stride"] == ho["stride"]
                and i < len(v[1]) and ro[i] == v[1][i]]
        tags.append(hits)
    cnt = Counter(tuple(t) for t in tags)
    return ho, cso, names, srcs, tags, cnt


if __name__ == "__main__":
    o, g, s = sys.argv[1], sys.argv[2], sys.argv[3]
    ho, cso, names, srcs, tags, cnt = attribute(o, g, s)
    print("output %dx%d stride=%d rows=%d  non-IDAT chunks=%s  IDATs=%d"
          % (ho["w"], ho["h"], ho["stride"], len(tags),
             [c[0] for c in cso if c[0] != "IDAT"],
             sum(1 for c in cso if c[0] == "IDAT")))
    print("ground truth lists:", names)
    for n, v in srcs.items():
        if isinstance(v[0], dict):
            print("   %-46s %dx%d stride=%d%s"
                  % (n[:46], v[0]["w"], v[0]["h"], v[0]["stride"],
                     "  <-- same geometry" if v[0]["stride"] == ho["stride"]
                     else ""))
        else:
            print("   %-46s %s" % (n[:46], v[0]))
    for k, v in cnt.most_common():
        print("   rows matching %-44s %d" % (str(list(k))[:44], v))
    runs, cur, st = [], tuple(tags[0]), 0
    for i in range(1, len(tags) + 1):
        if i == len(tags) or tuple(tags[i]) != cur:
            if cur:
                print("   run %-40s rows %d..%d (%d)"
                      % (str(list(cur))[:40], st, i - 1, i - st))
            if i < len(tags):
                cur, st = tuple(tags[i]), i
