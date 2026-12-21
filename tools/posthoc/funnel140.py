r"""The 140 middle-overwritten block-count disks: one funnel, checked.

Steps the records can distinguish:
  1. 140 disks
  2. an IDAT chunk signature survives on the disk after the destroyed region
     (structural, read from the disk image and the ground truth)
  3. the carver accepted an entry point into the stream (bit_offset set)
  4. the emission rule let at least one row out (rows_tail > 0)

The memory-cap stops are NOT a later stage of this funnel: carve.py:807-816
catches MemoryCapExceeded raised by attempt_miss_recovery() itself, and its
comment says "the restart sweep is where the cap actually bites", so the cap
can abort before or after an entry point is found and no miss_recovery block
is written. Those disks are reported separately.
"""
import glob
import json
import os
import struct

REC = "J:/synthpng/07-campaign/heldout/chunkcount-records"
GT = "J:/synthpng/02-datasets/chunkcount-control/ground-truth/ground-truth"
IMG = "J:/synthpng/02-datasets/chunkcount-control/scenarios/scenarios"
MIDDLE = "3frag_missing_middle"


def boundary_of(scen, inst):
    """Disk offset where the material AFTER the destroyed part of the file
    begins. Fragments are contiguous on disk here: the middle piece was never
    written, so the boundary is the start_byte of the surviving fragment with
    the next position up."""
    p = os.path.join(GT, scen, inst + ".img.json")
    if not os.path.exists(p):
        return None
    fs = json.load(open(p, encoding="utf-8"))["files"]
    frs = sorted(((int(f2["position"]), int(f2["start_byte"]),
                   int(f2["end_byte"])) for f1 in fs for f2 in f1["fragments"]))
    if len(frs) < 2:
        return None
    return frs[1][1], frs                      # start of the second survivor


def idat_after(img, boundary):
    """Count IDAT chunk signatures on the disk at or after the boundary."""
    with open(img, "rb") as fh:
        fh.seek(boundary)
        b = fh.read()
    n, i = 0, 0
    while True:
        i = b.find(b"IDAT", i)
        if i < 0:
            break
        n += 1
        i += 4
    return n


rows = []
for p in sorted(glob.glob(REC + "/*.json")):
    base = os.path.basename(p)[:-5]
    scen, inst = base.rsplit("__", 1)
    if not scen.startswith(MIDDLE):
        continue
    d = json.load(open(p, encoding="utf-8"))
    mr = None
    for f in d.get("files") or []:
        if f.get("miss_recovery"):
            mr = f["miss_recovery"]
            break
    g = boundary_of(scen, inst)
    img = os.path.join(IMG, scen, inst + ".img")
    sig = idat_after(img, g[0]) if (g and os.path.exists(img)) else None
    rows.append({
        "scen": scen, "inst": inst,
        "blocks": int(scen.split("__c")[1]),
        "gap": (g[0] if g else None),
        "sig_after": sig,
        "memcap": bool(d.get("memory_cap_exceeded")),
        "has_mr": mr is not None,
        "entry": (mr or {}).get("bit_offset") is not None,
        "rows_tail": (mr or {}).get("rows_tail") or 0,
        "legacy": (mr or {}).get("rows_tail_legacy") or 0,
    })

n = len(rows)
memcap = [r for r in rows if not r["has_mr"]]
withsig = [r for r in rows if r["sig_after"]]
entry = [r for r in rows if r["entry"]]
emit = [r for r in rows if r["rows_tail"] > 0]
held = [r for r in rows if r["entry"] and r["rows_tail"] == 0]
nosig = [r for r in rows if r["sig_after"] == 0]

print("disks                                             %3d" % n)
print("  an IDAT signature survives after the gap        %3d" % len(withsig))
print("  none survives                                   %3d" % len(nosig))
print("  entry point accepted (bit_offset set)           %3d" % len(entry))
print("  at least one row written (rows_tail > 0)        %3d" % len(emit))
print("  entry accepted, every row withheld              %3d" % len(held))
print("  abandoned at the memory limit, no record        %3d" % len(memcap))
print()
print("cross-checks")
print("  entry accepted AND no signature after the gap   %3d"
      % len([r for r in entry if r["sig_after"] == 0]))
print("  memory-limit disks that had a signature         %3d of %d"
      % (len([r for r in memcap if r["sig_after"]]), len(memcap)))
print("  signature but no entry accepted                 %3d"
      % len([r for r in withsig if not r["entry"] and r["has_mr"]]))
print("  entry + withheld + emitted + memcap             %3d"
      % (len(held) + len(emit) + len(memcap)))
print()
print("per block count")
print("%-7s %6s %9s %7s %7s %8s %7s"
      % ("blocks", "disks", "sig after", "entry", "rows", "withheld", "memcap"))
for c in sorted({r["blocks"] for r in rows}):
    g = [r for r in rows if r["blocks"] == c]
    print("%-7d %6d %9d %7d %7d %8d %7d"
          % (c, len(g), len([r for r in g if r["sig_after"]]),
             len([r for r in g if r["entry"]]),
             len([r for r in g if r["rows_tail"] > 0]),
             len([r for r in g if r["entry"] and r["rows_tail"] == 0]),
             len([r for r in g if not r["has_mr"]])))
print()
print("the memory-limit disks:")
for r in memcap:
    print("   %-34s signatures after the gap=%s  gap=%s"
          % (r["scen"] + "/" + r["inst"], r["sig_after"], r["gap"]))
