#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""Row-exact re-grade of the block-count family (chunkcount-control).

The disks of this family hold a RE-ENCODED variant of each source, carrying a
set number of IDAT chunks.  Those variant files were not kept, so the boundary
row cannot be read off a stored reference as it is for every other corpus.
It is instead computed from the disk itself: the fragments that survive before
the overwrite are a byte-exact prefix of the variant, so inflating that
prefix's IDAT payload gives exactly the rows the head can carry.

Pixel rows are compared against the ORIGINAL source, which is sound because
re-chunking and re-filtering do not change decoded scanlines.

    py -I regrade_chunkcount.py <out.json>

Nothing is re-carved.  J: is read only.
"""
import csv, hashlib, json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
_s = open(os.path.join(HERE, "regrade.py"), encoding="utf-8").read()
R = {}
exec(compile(_s.replace("\nmain()\n", "\n"), "regrade.py", "exec"), R)

DS = r"J:/synthpng/02-datasets/chunkcount-control"
GT = DS + "/ground-truth/ground-truth"
IMG = DS + "/scenarios/scenarios"
SRC = r"J:/synthpng/02-datasets/Hilgert_Dataset/png-source-files/png-source-files"
CARV = r"J:/synthpng/07-campaign/phase1/chunkcount/evidence/carved"


def variant_sizes():
    out = {}
    for row in csv.DictReader(open(os.path.join(DS, "manifest.csv"), encoding="utf-8")):
        out[(row["scenario"], row["instance"])] = int(row["variant_bytes"])
    return out


def head_prefix(entry, imgpath):
    """(prefix bytes, file offset where the gap starts) or (None, reason)."""
    frags = sorted(entry["fragments"], key=lambda f: int(f["position"]))
    pos = [int(f["position"]) for f in frags]
    absent = [p for p in range(max(pos) + 1) if p not in pos]
    if len(absent) > 1:
        return None, "boundary-undetermined"
    cut = absent[0] if absent else None          # None: nothing missing in the middle
    blob = bytearray()
    with open(imgpath, "rb") as fh:
        for f in frags:
            if cut is not None and int(f["position"]) >= cut:
                continue
            fh.seek(f["start_byte"])
            blob += fh.read(f["end_byte"] - f["start_byte"])
    return bytes(blob), len(blob)


def main():
    outjson = sys.argv[1]
    vsz = variant_sizes()
    recs = []
    for d in sorted(os.listdir(CARV)):
        scen, inst, tool = d.split("__")[0], d.split("__")[-2], d.split("__")[-1]
        scen = d[:d.rindex("__" + inst + "__" + tool)]
        meta = json.load(open(os.path.join(GT, scen, inst + ".img.json"), encoding="utf-8"))
        entry = meta["files"][0]
        prof = R["source_profile"](os.path.join(SRC, os.path.basename(entry["name"])))
        if prof is None:
            recs.append(dict(scenario=scen, instance=inst, note="source-not-profiled",
                             source=os.path.basename(entry["name"])))
            continue
        pre, cutoff = head_prefix(entry, os.path.join(IMG, scen, inst + ".img"))
        if pre is None:
            recs.append(dict(scenario=scen, instance=inst, note=cutoff))
            continue
        produced = len(R["inflate_tolerant"](R["idat"](pre)))
        bound = produced // prof["stride"]
        surv = sum(f["end_byte"] - f["start_byte"] for f in entry["fragments"])
        lost = vsz.get((scen, inst), 0) - surv

        best = None
        for rt, _x, ff in os.walk(os.path.join(CARV, d)):
            for fn in sorted(ff):
                if not fn.lower().endswith(".png"):
                    continue
                blob = open(os.path.join(rt, fn), "rb").read()
                hdr, rows, fill, ok = R["decode_rows"](blob)
                if ok != "ok" or not rows:
                    continue
                if (hdr["w"], hdr["h"]) != (prof["hdr"]["w"], prof["hdr"]["h"]):
                    continue
                nd = min(len(rows), len(prof["digs"]))
                corr, wrong = [], []
                for i in range(nd):
                    if fill[i]:
                        continue
                    (corr if hashlib.sha1(rows[i]).digest() == prof["digs"][i]
                     else wrong).append(i)
                if best is None or len(corr) > len(best[1]):
                    best = (fn, corr, wrong, len(rows))
        if best is None:
            recs.append(dict(scenario=scen, instance=inst, note="no-decodable-output",
                             source=os.path.basename(entry["name"]), bound=bound))
            continue
        fn, corr, wrong, nrows = best
        recs.append(dict(
            scenario=scen, instance=inst, source=os.path.basename(entry["name"]),
            output=fn, bound=bound, height=prof["hdr"]["h"], rows_decoded=nrows,
            variant_bytes=vsz.get((scen, inst)), survived_bytes=surv, lost_bytes=lost,
            n_correct=len(corr), n_wrong=len(wrong),
            before=sum(1 for i in corr if i < bound),
            after=sum(1 for i in corr if i >= bound),
            wrong_before=sum(1 for i in wrong if i < bound),
            wrong_after=sum(1 for i in wrong if i >= bound),
            after_rows=[i for i in corr if i >= bound][:40]))

    res = dict(rule="GRADING-RULE-2026-12-15 + AMENDMENT-1, boundary from the surviving head",
               outputs_root=CARV, disks=len(recs), detail=recs)
    with open(outjson, "w", encoding="utf-8", newline="\n") as f:
        json.dump(res, f, indent=1)
    import collections
    agg = collections.defaultdict(collections.Counter)
    for r in recs:
        a = agg[r["scenario"]]
        a["disks"] += 1
        if "note" in r:
            a[r["note"]] += 1
            continue
        a["correct_rows"] += r["n_correct"]; a["wrong_rows"] += r["n_wrong"]
        a["rows_after"] += r["after"]; a["rows_before"] += r["before"]
        if r["after"]:
            a["files_after"] += 1
        if r["n_correct"]:
            a["files_with_a_correct_row"] += 1
    for s in sorted(agg):
        print(s, dict(agg[s]))


main()
