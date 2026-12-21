r"""The honest denominator for "13 files recovered after the damage".

A file can only be recovered past the damage if some of its data survives
after the damaged part. The Hilgert ground truth lists the SURVIVING
fragments with their positions, so a gap in the position numbering is a
destroyed piece, and data survives after the damage when a surviving fragment
sits at a position above a missing one.

Counted over the 550 overwritten reference disks, and split by whether the
surviving fragments are in file order (ordered) or not (shuffled).
"""
import collections
import glob
import json
import os

GT = "J:/synthpng/02-datasets/Hilgert_Dataset/ground-truth/ground-truth"
CSV = ("J:/synthpng/07-campaign/phase1/reference-destructive/evidence/"
       "outputs_shard*.csv")
REG = ["I:/synthpng-outputs-550/regrade-2a-prism.json",
       "I:/synthpng-outputs-550/regrade-2a-prism-rerun.json"]
REGH = ["I:/synthpng-outputs-550/regrade-2a-hilgert.json"]

# the 11 scenarios of the overwritten corpus
import csv as _csv                                            # noqa: E402
scens = set()
for p in glob.glob(CSV):
    for r in _csv.DictReader(open(p, newline="", encoding="utf-8")):
        scens.add(r["scenario"])

INTERLACED = {"IceAlpha.png", "MagnoliaAlpha.png", "Morrones-en-malla.png",
              "OwlAlpha.png", "RedbrushAlpha.png",
              "lerone-pieters-759575-unsplash.png"}


def after_damage(frags):
    """(survives_after, ordered) for one file's surviving fragments."""
    pos = sorted(int(f["position"]) for f in frags)
    if not pos:
        return False, True
    missing = [p for p in range(pos[0], pos[-1] + 1) if p not in pos]
    survives = bool(missing) and max(pos) > min(missing)
    # ordered: on-disk start offsets rise with position
    byp = sorted(((int(f["position"]), int(f["start_byte"])) for f in frags))
    ordered = all(byp[i][1] < byp[i + 1][1] for i in range(len(byp) - 1))
    return survives, ordered


truths = []
for scen in sorted(scens):
    for p in sorted(glob.glob(os.path.join(GT, scen, "*.img.json"))):
        inst = os.path.basename(p).split(".")[0]
        for f in json.load(open(p, encoding="utf-8"))["files"]:
            name = os.path.basename(f["name"])
            s, o = after_damage(f["fragments"])
            truths.append({"scen": scen, "inst": inst, "src": name,
                           "survives": s, "ordered": o,
                           "interlaced": name in INTERLACED})

gradeable = [t for t in truths if not t["interlaced"]]
surv = [t for t in gradeable if t["survives"]]
print("ground-truth files on the 550 overwritten disks   %4d" % len(truths))
print("  excluded, the original is Adam7 interlaced      %4d"
      % len([t for t in truths if t["interlaced"]]))
print("  gradeable                                       %4d" % len(gradeable))
print("  of those, data survives AFTER the damaged part  %4d" % len(surv))
print("    in file order (ordered)                       %4d"
      % len([t for t in surv if t["ordered"]]))
print("    out of file order (shuffled)                  %4d"
      % len([t for t in surv if not t["ordered"]]))
print()
print("by scenario")
for scen in sorted(scens):
    g = [t for t in gradeable if t["scen"] == scen]
    s = [t for t in g if t["survives"]]
    print("   %-52s files=%-4d survive-after=%-4d" % (scen[:52], len(g), len(s)))

# ---- cross with the re-grade
idx = {(t["scen"], t["inst"], t["src"]): t for t in truths}
for lab, files in (("PRISM", REG), ("Hilgert", REGH)):
    det = []
    for f in files:
        det += json.load(open(f, encoding="utf-8"))["detail"]
    aft = [d for d in det if d["after"] > 0]
    print()
    print("%s: files credited with correct rows after the damage: %d"
          % (lab, len(aft)))
    ok = bad = 0
    for d in aft:
        t = idx.get((d["scenario"], d["instance"], d["source"]))
        if t and t["survives"]:
            ok += 1
        else:
            bad += 1
            print("    NOT a survives-after file: %s/%s %s"
                  % (d["scenario"], d["instance"], d["source"]))
    print("    of which the ground truth says data survives after: %d" % ok)
    # ordered / shuffled split of the credited files
    c = collections.Counter(
        "ordered" if idx[(d["scenario"], d["instance"], d["source"])]["ordered"]
        else "shuffled" for d in aft
        if (d["scenario"], d["instance"], d["source"]) in idx)
    print("    split:", dict(c))
