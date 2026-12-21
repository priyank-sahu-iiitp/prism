"""Merge the block-size sweep shards into one table: three carvers across six
allocation units, split into the reordering scenarios (where reassembly is
possible) and the destructive ones (where it is not).

A cell is only reported when every scenario in that group is present. A cell
missing shards is marked with its coverage instead, because a partial cell
reads as a low score rather than as missing data.

  py merge_blocksize_sweep.py
"""
import json
from collections import defaultdict
from pathlib import Path

ROOT = Path(r"C:\synthpng-release\06-blocksize-sweep")
SIZES = [512, 4096, 8192, 16384, 32768, 65536]
TOOLS = ["synthpng", "hilgert", "scalpel3"]
REORDER = ["2frag_reorder", "3frag_reorder", "4frag_reorder"]
DESTRUCT = ["3frag_missing_end", "3frag_missing_middle"]
GROUPS = [("reorder", REORDER), ("destructive", DESTRUCT)]


def label(c):
    return "%d K" % (c // 1024) if c >= 1024 else "512 B"


def load(c, tool):
    """Collect a tool's scenarios at one cluster. Shards are keyed by scenario,
    so overlapping shard layouts (4-way vs 5-way) cannot double count."""
    per = {}
    for f in sorted((ROOT / ("results_%d" % c)).glob("%s_shard*.json" % tool)):
        try:
            j = json.loads(f.read_text())
        except Exception:
            continue
        for scen, rec in j.get("per_scenario", {}).items():
            if tool in rec:
                per[scen] = rec[tool]
    return per


cells = {}
for c in SIZES:
    for tool in TOOLS:
        per = load(c, tool)
        entry = {}
        for gname, members in GROUPS:
            have = [s for s in members if s in per]
            agg = defaultdict(int)
            for s in have:
                for k in ("n", "complete", "partial", "fp"):
                    agg[k] += per[s].get(k, 0)
            entry[gname] = {"have": len(have), "want": len(members), **agg}
        cells[(c, tool)] = entry


def fmt(g):
    if g["have"] == 0:
        return "%22s" % "pending"
    if g["have"] < g["want"]:
        return "%22s" % ("partial %d/%d scenarios" % (g["have"], g["want"]))
    return "%8d %6d %5d" % (g["complete"], g["partial"], g["fp"])


out = []
out.append("BLOCK-SIZE SWEEP: three carvers, six allocation units")
out.append("14 source PNGs held fixed across every size, 14 instances per")
out.append("scenario. Reorder = 2/3/4-fragment permutations, every byte still")
out.append("present. Destructive = one fragment overwritten, so completion is")
out.append("impossible by construction and partial recovery is the best")
out.append("available outcome.")
out.append("")
out.append("%-7s %-9s | %-22s | %-22s" % ("", "", "REORDER (42 files)",
                                          "DESTRUCTIVE (28 files)"))
out.append("%-7s %-9s | %8s %6s %5s | %8s %6s %5s"
           % ("block", "tool", "compl", "part", "FP", "compl", "part", "FP"))
out.append("-" * 73)
for c in SIZES:
    for tool in TOOLS:
        e = cells[(c, tool)]
        out.append("%-7s %-9s | %s | %s"
                   % (label(c), tool, fmt(e["reorder"]), fmt(e["destructive"])))
    out.append("")

done = sum(1 for v in cells.values()
           if all(v[g]["have"] == v[g]["want"] for g, _ in GROUPS))
out.append("complete cells: %d of %d" % (done, len(cells)))
pend = [(label(c), t) for (c, t), v in cells.items()
        if not all(v[g]["have"] == v[g]["want"] for g, _ in GROUPS)]
if pend:
    out.append("incomplete: " + ", ".join("%s/%s" % p for p in sorted(pend)))

text = "\n".join(out)
print(text)
(ROOT / "SWEEP_RESULTS.txt").write_text(text + "\n", encoding="utf-8")
(ROOT / "SWEEP_RESULTS.json").write_text(
    json.dumps({"%d_%s" % (c, t): v for (c, t), v in cells.items()}, indent=1),
    encoding="utf-8")
