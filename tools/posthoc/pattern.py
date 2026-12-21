#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""Do the wrong rows form one run that starts right after the last correct row?

Reads a zones json, re-decodes each output, and reports for every file:
  n_runs          how many contiguous runs the wrong rows form
  starts_after    True when the first wrong row is (last correct row + 1)
  blank_rows      wrong rows that are blank after reconstruction (should be 0)

    py -I pattern.py <zones.json> <src_dir> <out.json>
"""
import hashlib, json, os, sys, collections

HERE = os.path.dirname(os.path.abspath(__file__))
_s = open(os.path.join(HERE, "regrade.py"), encoding="utf-8").read()
R = {}
exec(compile(_s.replace("\nmain()\n", "\n"), "regrade.py", "exec"), R)


def runs(idxs):
    out = []
    for i in sorted(idxs):
        if out and i == out[-1][1] + 1:
            out[-1][1] = i
        else:
            out.append([i, i])
    return [tuple(r) for r in out]


def main():
    zjson, srcdir, outjson = sys.argv[1:4]
    Z = json.load(open(zjson, encoding="utf-8"))
    root = Z["outputs_root"]
    recs, tally = [], collections.Counter()
    for z in Z["detail"]:
        if "output" not in z:
            continue
        prof = R["source_profile"](os.path.join(srcdir, z["source"]))
        blob = open(os.path.join(root, z["output"]), "rb").read()
        hdr, rows, fill, ok = R["decode_rows"](blob)
        if ok != "ok":
            tally["undecodable-on-recheck"] += 1
            continue
        nd = min(len(rows), len(prof["digs"]))
        corr, wrong, blank = [], [], 0
        for i in range(nd):
            if fill[i]:
                continue
            if hashlib.sha1(rows[i]).digest() == prof["digs"][i]:
                corr.append(i)
            else:
                wrong.append(i)
                if not any(rows[i]):
                    blank += 1
        rr = runs(wrong)
        last_corr = max(corr) if corr else -1
        starts_after = bool(rr) and rr[0][0] == last_corr + 1
        tally["files"] += 1
        tally["one_run"] += (len(rr) == 1)
        tally["starts_after_last_correct"] += starts_after
        tally["blank_wrong_rows"] += blank
        tally["wrong_rows"] += len(wrong)
        recs.append(dict(scenario=z["scenario"], instance=z["instance"],
                         source=z["source"], bound=z["bound"], gap_end=z["gap_end"],
                         last_correct=last_corr, wrong_runs=rr,
                         n_wrong=len(wrong), blank=blank,
                         rows_decoded=len(rows), height=z["height"]))
    res = dict(zones=zjson, tally=dict(tally), detail=recs)
    with open(outjson, "w", encoding="utf-8", newline="\n") as f:
        json.dump(res, f, indent=1)
    print(json.dumps(dict(tally), indent=1))


main()
