#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""Forensics on the wrong rows that sit after the gap, and two grader checks.

For every output with at least one wrong row after the gap:
  * where the correct rows after the gap run (contiguous ranges),
  * for each wrong row after the gap: is the reconstructed line all zero, does
    it equal the original's row at some OTHER index (a shifted placement), or
    does it match the original nowhere,
  * the byte offset in the file where the overwrite starts, and the boundary
    row recomputed two ways.

Grader checks:
  B1  the surviving head on the disk is byte-identical to the original's first
      <st> bytes, so the overwrite offset the grader uses is the real one;
  B2  the boundary row equals floor(bytes inflated from the head / stride),
      recomputed here from the disk, not from the stored reference;
  B3  how many wrong rows are blank lines (all-zero after reconstruction).

    py -I afterg.py <zones.json> <gt_root> <src_dir> <img_root> <out.json>
"""
import hashlib, json, os, sys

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


def head_bytes(entry, imgpath):
    frags = sorted(entry["fragments"], key=lambda f: int(f["position"]))
    pos = [int(f["position"]) for f in frags]
    absent = [p for p in range(max(pos) + 1) if p not in pos]
    cut = absent[0] if absent else None
    blob = bytearray()
    with open(imgpath, "rb") as fh:
        for f in frags:
            if cut is not None and int(f["position"]) >= cut:
                continue
            fh.seek(f["start_byte"])
            blob += fh.read(f["end_byte"] - f["start_byte"])
    return bytes(blob)


def main():
    zjson, gtroot, srcdir, imgroot, outjson = sys.argv[1:6]
    Z = json.load(open(zjson, encoding="utf-8"))
    root = Z["outputs_root"]
    recs = []
    for z in Z["detail"]:
        if not z.get("after_gap_rows"):
            continue
        scen, inst, name = z["scenario"], z["instance"], z["source"]
        prof = R["source_profile"](os.path.join(srcdir, name))
        meta = json.load(open(os.path.join(gtroot, scen, inst + ".img.json"),
                              encoding="utf-8"))
        entry = [e for e in meta["files"] if os.path.basename(e["name"]) == name][0]
        st, ln = R["lost_file_range"](entry, prof["size"])

        # --- B1/B2: recompute the boundary from the disk itself
        img = os.path.join(imgroot, scen, inst + ".img")
        head = head_bytes(entry, img) if os.path.exists(img) else b""
        b1 = (head == prof["blob"][:len(head)]) if head else None
        b1_len = len(head)
        produced = len(R["inflate_tolerant"](R["idat"](head))) if head else 0
        b2_bound = produced // prof["stride"] if head else None

        blob = open(os.path.join(root, z["output"]), "rb").read()
        hdr, rows, fill, ok = R["decode_rows"](blob)
        by_dig = {}
        for i, d in enumerate(prof["digs"]):
            by_dig.setdefault(d, []).append(i)

        wrong_after = []
        for i in z["after_gap_rows"]:
            line = rows[i] if i < len(rows) else b""
            dig = hashlib.sha1(line).digest()
            wrong_after.append(dict(
                row=i,
                blank=(not any(line)),
                matches_other_rows=by_dig.get(dig, [])[:8],
                len_line=len(line)))

        corr_after = [i for i in range(min(len(rows), len(prof["digs"])))
                      if not fill[i] and i >= z["gap_end"]
                      and hashlib.sha1(rows[i]).digest() == prof["digs"][i]]
        recs.append(dict(
            scenario=scen, instance=inst, source=name, output=z["output"],
            bound=z["bound"], gap_end=z["gap_end"], height=z["height"],
            lost_from_byte=st, lost_bytes=ln,
            head_matches_original=b1, head_bytes=b1_len,
            bound_recomputed_from_disk=b2_bound,
            correct_after_gap_runs=runs(corr_after),
            n_correct_after_gap=len(corr_after),
            wrong_after_gap=wrong_after))

    blanks = sum(1 for r in recs for w in r["wrong_after_gap"] if w["blank"])
    shifted = sum(1 for r in recs for w in r["wrong_after_gap"] if w["matches_other_rows"])
    res = dict(zones=zjson, files=len(recs),
               wrong_rows_after_gap=sum(len(r["wrong_after_gap"]) for r in recs),
               blank_lines=blanks, matching_another_row=shifted,
               boundary_disagreements=[
                   (r["scenario"], r["instance"], r["bound"], r["bound_recomputed_from_disk"])
                   for r in recs if r["bound"] != r["bound_recomputed_from_disk"]],
               head_mismatches=[(r["scenario"], r["instance"])
                                for r in recs if r["head_matches_original"] is False],
               detail=recs)
    with open(outjson, "w", encoding="utf-8", newline="\n") as f:
        json.dump(res, f, indent=1)
    print(json.dumps({k: v for k, v in res.items() if k != "detail"}, indent=1))


main()
