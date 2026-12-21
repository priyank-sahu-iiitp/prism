#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""Where are the wrong rows?

Re-walks only the disks whose 2a grading recorded at least one wrong row, and
splits every wrong row of the best-matching output into four zones:

    top          rows before the last row of the surviving head
    last_top     the last row of the surviving head (bound - 1)
    gap          rows whose bytes were overwritten
    after_gap    rows whose bytes survive after the overwrite

Grading rule unchanged: a row is correct iff its reconstructed scanline is
byte-identical to the same row index of the original.  Nothing is re-carved.

    py -I zones.py <regrade-2a.json> <out.json>
"""
import hashlib, json, os, sys


def runs(idxs):
    out = []
    for i in sorted(idxs):
        if out and i == out[-1][1] + 1:
            out[-1][1] = i
        else:
            out.append([i, i])
    return [tuple(r) for r in out]

HERE = os.path.dirname(os.path.abspath(__file__))
_src = open(os.path.join(HERE, "regrade.py"), encoding="utf-8").read()
R = {}
exec(compile(_src.replace("\nmain()\n", "\n"), "regrade.py", "exec"), R)

GT = r"J:/synthpng/05-real-destructive/ground-truth/ground-truth"
SRC = r"J:/synthpng/05-real-destructive/png-source-files/png-source-files"


def gap_rows(entry, prof):
    """(bound, gap_end, why).  bound = first lost row, gap_end = first row after."""
    st, ln = R["lost_file_range"](entry, prof["size"])
    if st is None:
        return None, None, ln
    b = R["row_of_file_offset"](prof["blob"], st, prof["stride"])
    if b is None:
        return None, None, "damage-outside-idat"
    g = R["row_of_file_offset"](prof["blob"], st + ln, prof["stride"])
    if g is None:
        g = prof["hdr"]["h"]                 # overwrite runs past the IDAT payload
    return b, g, "ok"


def main():
    injson, outjson = sys.argv[1:3]
    g2a = json.load(open(injson, encoding="utf-8"))
    root = g2a["outputs_root"]
    want = {}
    for d in g2a["detail"]:
        if d["n_wrong"] > 0:
            want.setdefault((d["scenario"], d["instance"]), []).append(d)

    recs = []
    for (scen, inst), dets in sorted(want.items()):
        gtp = os.path.join(GT, scen, inst + ".img.json")
        meta = json.load(open(gtp, encoding="utf-8"))
        by_name = {os.path.basename(e["name"]): e for e in meta.get("files", [])}
        dd = os.path.join(root, "%s__%s__%s" % (scen, inst, dets[0]["tool"]))
        outs = []
        for rt, _x, ff in os.walk(dd):
            for fn in sorted(ff):
                if fn.lower().endswith(".png"):
                    outs.append(os.path.join(rt, fn))

        for det in dets:
            prof = R["source_profile"](os.path.join(SRC, det["source"]))
            entry = by_name[det["source"]]
            bound, gend, why = gap_rows(entry, prof)
            best = None
            for op in outs:
                blob = open(op, "rb").read()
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
                    if hashlib.sha1(rows[i]).digest() == prof["digs"][i]:
                        corr.append(i)
                    else:
                        wrong.append(i)
                if not corr:
                    continue
                if best is None or len(corr) > len(best[1]):
                    best = (op, corr, wrong, len(rows))
            if best is None:
                recs.append(dict(scenario=scen, instance=inst, source=det["source"],
                                 note="no matching output on re-walk"))
                continue
            op, corr, wrong, nrows = best
            z = dict(top=[], last_top=[], gap=[], after_gap=[], unplaced=[])
            for i in wrong:
                if bound is None:
                    z["unplaced"].append(i)
                elif i < bound - 1:
                    z["top"].append(i)
                elif i == bound - 1:
                    z["last_top"].append(i)
                elif i < gend:
                    z["gap"].append(i)
                else:
                    z["after_gap"].append(i)
            recs.append(dict(
                scenario=scen, instance=inst, source=det["source"],
                output=os.path.relpath(op, root).replace("\\", "/"),
                bound=bound, gap_end=gend, why=why, height=prof["hdr"]["h"],
                rows_decoded=nrows, n_correct=len(corr), n_wrong=len(wrong),
                n_wrong_expected=det["n_wrong"],
                zones={k: len(v) for k, v in z.items()},
                after_gap_rows=z["after_gap"],
                zone_runs={k: runs(v) for k, v in z.items()},
                last_top_row=(bound - 1) if bound else None))

    tot = dict(top=0, last_top=0, gap=0, after_gap=0, unplaced=0)
    for r in recs:
        for k in tot:
            tot[k] += r.get("zones", {}).get(k, 0)
    res = dict(source_grading=injson, outputs_root=root,
               files=len(recs), totals=tot,
               wrong_rows=sum(r.get("n_wrong", 0) for r in recs),
               wrong_rows_in_2a=sum(r.get("n_wrong_expected", 0) for r in recs),
               detail=recs)
    with open(outjson, "w", encoding="utf-8", newline="\n") as f:
        json.dump(res, f, indent=1)
    print(json.dumps({k: v for k, v in res.items() if k != "detail"}, indent=1))


main()
