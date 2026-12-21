r"""The seven same-geometry multi-file disks of the reorder reference corpus.

A single output credited for two different originals is only possible where
two non-interlaced sources on one disk share stride and height. Thirteen of
the 1,300 reference disks qualify; six are in the overwritten corpus and were
covered by the 2a re-grade. These are the other seven.
"""
import glob
import importlib.util
import json
import os
import sys

spec = importlib.util.spec_from_file_location(
    "at", os.path.join(os.path.dirname(os.path.abspath(__file__)), "attrib.py"))
at = importlib.util.module_from_spec(spec)
spec.loader.exec_module(at)

GT = "J:/synthpng/02-datasets/Hilgert_Dataset/ground-truth/ground-truth"
SRC = ("J:/synthpng/02-datasets/Hilgert_Dataset/png-source-files/"
       "png-source-files")
CARVED = "J:/synthpng/07-campaign/phase1/reference-reorder/evidence/carved"

CASES = [("2_frags_intertwined_non_sequential", "42"),
         ("3_files_intertwined", "22"),
         ("3_files_intertwined", "41"),
         ("4_files_intertwined", "34"),
         ("4_files_intertwined", "48"),
         ("with_png_in_between", "31"),
         ("with_png_in_between", "33")]

for scen, inst in CASES:
    d = os.path.join(CARVED, "%s__%s__synthpng" % (scen, inst))
    pngs = sorted(glob.glob(d + "/**/*.png", recursive=True))
    gtp = os.path.join(GT, scen, inst + ".img.json")
    names = [os.path.basename(f["name"])
             for f in json.load(open(gtp, encoding="utf-8"))["files"]]
    print("=" * 72)
    print("%s / %s   outputs=%d   sources=%d" % (scen, inst, len(pngs),
                                                 len(names)))
    print("   ground truth:", names)
    if not pngs:
        print("   NO OUTPUT KEPT")
        sys.stdout.flush()
        continue
    for p in pngs:
        try:
            ho, cso, _n, srcs, tags, cnt = at.attribute(p, gtp, SRC)
        except Exception as e:                                  # noqa: BLE001
            print("   %-18s UNREADABLE %s" % (os.path.basename(p), str(e)[:50]))
            continue
        credited = sorted({s for t in tags for s in t})
        print("   %-18s %dx%d rows=%d  credited sources=%d %s"
              % (os.path.basename(p), ho["w"], ho["h"], len(tags),
                 len(credited), credited))
        if len(credited) > 1:
            for k, v in cnt.most_common():
                print("        rows matching %-40s %d" % (str(list(k))[:40], v))
    sys.stdout.flush()
print("=" * 72)
print("done")
