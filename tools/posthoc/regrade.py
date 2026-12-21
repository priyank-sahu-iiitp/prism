#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""Post-hoc re-grade of saved carver outputs.

Implements GRADING-RULE-2026-12-15.md as amended by AMENDMENT-1 (commit
531df7d), fixed before any result was computed. Grading only: nothing is
re-carved. Reads J: read-only; writes nothing outside the output path given.

    py -I regrade.py <outputs_root> <gt_root> <src_dir> <out.json> [--limit N]

<outputs_root> holds directories named <scenario>__<instance>__<tool>.
"""
import json, math, os, re, sys, zlib, hashlib, collections

CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
SIG = b"\x89PNG\r\n\x1a\n"


# ----------------------------------------------------------------- decoding
def chunks(blob):
    """Yield (type, payload). Tolerates a bad CRC and a truncated last chunk."""
    i = 8
    n = len(blob)
    while i + 8 <= n:
        ln = int.from_bytes(blob[i:i + 4], "big")
        ctype = blob[i + 4:i + 8]
        start = i + 8
        if ln > n - start:                      # truncated: take what is there
            yield ctype, blob[start:n]
            return
        yield ctype, blob[start:start + ln]
        i = start + ln + 4                      # CRC skipped, never checked


def header(blob):
    for t, p in chunks(blob):
        if t == b"IHDR":
            if len(p) < 13:
                return None
            w, h = int.from_bytes(p[0:4], "big"), int.from_bytes(p[4:8], "big")
            return dict(w=w, h=h, depth=p[8], colour=p[9], interlace=p[12])
        if t == b"IDAT":
            return None
    return None


def idat(blob):
    out = bytearray()
    for t, p in chunks(blob):
        if t == b"IDAT":
            out += p
        elif t == b"IEND":
            break
    return bytes(out)


def inflate_tolerant(data):
    d = zlib.decompressobj()
    try:
        return d.decompress(data)
    except zlib.error:
        pass
    # feed byte-block-wise and keep whatever came out before the failure
    d = zlib.decompressobj()
    out = bytearray()
    step = 1 << 16
    for i in range(0, len(data), step):
        try:
            out += d.decompress(data[i:i + step])
        except zlib.error:
            break
    return bytes(out)


def unfilter(raw, stride, bpp, nrows):
    """Return a list of unfiltered scanlines (bytes), plus a fill-suspect mask."""
    rows, fill = [], []
    prev = bytearray(stride - 1)
    for r in range(nrows):
        seg = raw[r * stride:(r + 1) * stride]
        ft = seg[0]
        line = bytearray(seg[1:])
        fill.append(not any(seg))               # filter byte included
        if ft == 1:
            for i in range(bpp, len(line)):
                line[i] = (line[i] + line[i - bpp]) & 0xFF
        elif ft == 2:
            for i in range(len(line)):
                line[i] = (line[i] + prev[i]) & 0xFF
        elif ft == 3:
            for i in range(len(line)):
                a = line[i - bpp] if i >= bpp else 0
                line[i] = (line[i] + ((a + prev[i]) >> 1)) & 0xFF
        elif ft == 4:
            for i in range(len(line)):
                a = line[i - bpp] if i >= bpp else 0
                c = prev[i - bpp] if i >= bpp else 0
                b = prev[i]
                pa, pb, pc = abs(b - c), abs(a - c), abs(a + b - 2 * c)
                pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                line[i] = (line[i] + pr) & 0xFF
        elif ft != 0:
            return rows, fill                   # illegal filter: stop here
        rows.append(bytes(line))
        prev = line
    return rows, fill


def decode_rows(blob):
    """(hdr, rows, fill, ok). rows are unfiltered scanlines actually decoded."""
    if not blob.startswith(SIG):
        return None, [], [], "no-signature"
    hdr = header(blob)
    if hdr is None or hdr["w"] == 0 or hdr["colour"] not in CHANNELS:
        return None, [], [], "no-ihdr"
    if hdr["interlace"]:
        return hdr, [], [], "interlaced"
    ch = CHANNELS[hdr["colour"]]
    stride = 1 + (hdr["w"] * ch * hdr["depth"] + 7) // 8
    bpp = max(1, (ch * hdr["depth"]) // 8)
    raw = inflate_tolerant(idat(blob))
    nrows = len(raw) // stride                  # trailing partial row is not a row
    rows, fill = unfilter(raw, stride, bpp, nrows)
    return hdr, rows, fill, "ok"


# -------------------------------------------------------------- the boundary
def lost_file_range(gt_entry, src_size):
    """(start, length) of the lost file bytes, or (None, reason)."""
    frags = sorted(gt_entry["fragments"], key=lambda f: int(f["position"]))
    pos = [int(f["position"]) for f in frags]
    surv = sum(f["end_byte"] - f["start_byte"] for f in frags)
    lost = src_size - surv
    if lost <= 0:
        return None, "nothing-lost"
    allpos = range(max(pos) + 1 if pos else 0)
    absent = [p for p in allpos if p not in pos]
    if len(absent) == 0:                        # lost tail past the last piece
        return surv, lost
    if len(absent) > 1:
        return None, "boundary-undetermined"
    before = sum(f["end_byte"] - f["start_byte"]
                 for f in frags if int(f["position"]) < absent[0])
    return before, lost


def row_of_file_offset(src_blob, file_off, stride):
    """First row index whose data needs IDAT payload at or after file_off."""
    # walk chunks of the ORIGINAL, mapping file offset -> IDAT payload offset
    i, n, pay = 8, len(src_blob), 0
    target = None
    while i + 8 <= n:
        ln = int.from_bytes(src_blob[i:i + 4], "big")
        ctype = src_blob[i + 4:i + 8]
        start = i + 8
        if ctype == b"IDAT":
            if start <= file_off < start + ln:
                target = pay + (file_off - start)
                break
            if file_off < start:
                target = pay
                break
            pay += ln
        i = start + ln + 4
    if target is None:
        return None                             # damage outside the IDAT payload
    # how many uncompressed bytes come out of the first `target` compressed bytes
    d = zlib.decompressobj()
    produced = 0
    try:
        produced = len(d.decompress(idat(src_blob)[:target]))
    except zlib.error:
        return None
    return produced // stride


# ------------------------------------------------------------------ grading
def source_profile(path, cache={}):
    if path in cache:
        return cache[path]
    blob = open(path, "rb").read()
    hdr, rows, _f, ok = decode_rows(blob)
    prof = None
    if ok == "ok" and hdr:
        ch = CHANNELS[hdr["colour"]]
        stride = 1 + (hdr["w"] * ch * hdr["depth"] + 7) // 8
        prof = dict(blob=blob, hdr=hdr, stride=stride,
                    digs=[hashlib.sha1(r).digest() for r in rows],
                    size=len(blob), name=os.path.basename(path))
    cache[path] = prof
    return prof


def main():
    outroot, gtroot, srcdir, outjson = sys.argv[1:5]
    limit = None
    if "--limit" in sys.argv:
        limit = int(sys.argv[sys.argv.index("--limit") + 1])

    dirs = sorted(d for d in os.listdir(outroot)
                  if os.path.isdir(os.path.join(outroot, d)))
    per_tool = collections.defaultdict(lambda: collections.defaultdict(int))
    shares = collections.defaultdict(lambda: collections.defaultdict(list))
    detail = []
    done = 0

    for d in dirs:
        m = re.match(r"^(.*)__(\d+)__([a-z0-9]+)$", d)
        if not m:
            continue
        scen, inst, tool = m.group(1), m.group(2), m.group(3)
        gt = os.path.join(gtroot, scen, inst + ".img.json")
        if not os.path.exists(gt):
            per_tool[tool]["no-ground-truth"] += 1
            continue
        meta = json.load(open(gt, encoding="utf-8"))
        truths = []
        for e in meta.get("files", []):
            sp = os.path.join(srcdir, os.path.basename(e["name"]))
            if not os.path.exists(sp):
                continue
            prof = source_profile(sp)
            if prof is None:
                continue
            st, ln = lost_file_range(e, prof["size"])
            if st is None:
                bnd, why = None, ln
            else:
                bnd = row_of_file_offset(prof["blob"], st, prof["stride"])
                why = "ok" if bnd is not None else "damage-outside-idat"
            truths.append(dict(prof=prof, bound=bnd, why=why,
                               best=None, entry=e))
        if not truths:
            per_tool[tool]["no-truth-source"] += 1
            continue

        seen = set()
        for root, _dd, ff in os.walk(os.path.join(outroot, d)):
            for fn in ff:
                if not fn.lower().endswith(".png"):
                    continue
                blob = open(os.path.join(root, fn), "rb").read()
                h = hashlib.sha256(blob).hexdigest()
                dup = h in seen
                seen.add(h)
                hdr, rows, fill, ok = decode_rows(blob)
                if ok == "interlaced":
                    per_tool[tool]["interlaced-excluded"] += 1
                    continue
                if ok != "ok" or not rows:
                    per_tool[tool]["undecodable"] += 1
                    continue
                for t in truths:
                    p = t["prof"]
                    if (hdr["w"], hdr["h"]) != (p["hdr"]["w"], p["hdr"]["h"]):
                        continue
                    nd = min(len(rows), len(p["digs"]))
                    corr = [i for i in range(nd)
                            if not fill[i]
                            and hashlib.sha1(rows[i]).digest() == p["digs"][i]]
                    wrong = sum(1 for i in range(nd)
                                if not fill[i]
                                and hashlib.sha1(rows[i]).digest() != p["digs"][i])
                    corr_fill = [i for i in range(nd)
                                 if hashlib.sha1(rows[i]).digest() == p["digs"][i]]
                    if not corr and not corr_fill:
                        continue
                    rec = dict(n_correct=len(corr), n_correct_with_fill=len(corr_fill),
                               n_wrong=wrong, bound=t["bound"], why=t["why"],
                               dup=dup,
                               before=sum(1 for i in corr if t["bound"] is not None and i < t["bound"]),
                               after=sum(1 for i in corr if t["bound"] is not None and i >= t["bound"]),
                               height=p["hdr"]["h"])
                    if t["best"] is None or rec["n_correct"] > t["best"]["n_correct"]:
                        t["best"] = rec

        for t in truths:                         # counts are per ground-truth file
            a = per_tool[tool]
            a["truths"] += 1
            b = t["best"]
            if b is None:
                a["no-correct-row"] += 1
                continue
            if b["n_correct"]:
                a["files-with-a-correct-row"] += 1
            elif b["n_correct_with_fill"]:
                a["only-fill-suspect-rows"] += 1
            if t["why"] != "ok":
                a["boundary-" + t["why"]] += 1
            else:
                if b["after"]:
                    a["files-correct-after-damage"] += 1
                if b["before"] and not b["after"]:
                    a["files-correct-only-before"] += 1
                if b["height"]:
                    shares[tool]["before"].append(b["before"] / b["height"])
                    shares[tool]["after"].append(b["after"] / b["height"])
            a["wrong-rows"] += b["n_wrong"]
            a["correct-rows"] += b["n_correct"]
            detail.append(dict(scenario=scen, instance=inst, tool=tool,
                               source=t["prof"]["name"], **{k: v for k, v in b.items()
                                                            if k != "dup"}))
        done += 1
        if limit and done >= limit:
            break

    res = dict(rule="GRADING-RULE-2026-12-15 + AMENDMENT-1 (531df7d)",
               outputs_root=outroot, disks_graded=done,
               per_tool={k: dict(v) for k, v in per_tool.items()},
               mean_share={k: {s: (round(sum(v) / len(v), 4) if v else None)
                               for s, v in d2.items()}
                           for k, d2 in shares.items()},
               detail=detail)
    with open(outjson, "w", encoding="utf-8", newline="\n") as f:
        json.dump(res, f, indent=1)
    print(json.dumps({k: v for k, v in res.items() if k != "detail"}, indent=1))


main()
