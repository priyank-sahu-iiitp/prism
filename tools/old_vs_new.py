r"""Old versus new: the campaign's per-corpus outcomes against the archive's.

The draft's tables were built from the archive runs. The campaign re-carved
every corpus once under the frozen, tagged carver. This prints both sides so
every number that moved can be read side by side before a table is rebuilt.

Two things this has to get right, both of which caught an earlier version:

  * the campaign's six re-carved crash images live in phase1/crash-rerun2 and
    not in the frozen shard records, so a corpus total that ignores them is
    short by exactly those images;
  * destructive_6tool_FULL.json is the *reference* destructive run, not the
    derived one. The derived corpus (05-real-destructive) has its own
    results directory, and its scenario names (2frag_reorder,
    3frag_missing_end) share no spelling with the reference dataset's.
"""
import csv
import glob
import json
import os

CAMP = "J:/synthpng/07-campaign/phase1"
ARCH = "J:/synthpng"
KEYS = ("n", "truths", "complete", "partial", "fp")
TOOLS = ("synthpng", "hilgert", "scalpel3")
BASE = "J:/synthpng/07-campaign/baselines"

# corpus -> extra new-side run records (the full baseline re-runs, jobs A and B).
# Phase 2 is a 10 per cent sample and is deliberately NOT summed here.
NEWBASE = {
    "derived-reorder": [BASE + "/derived-reorder/shard*.json"],
    "derived-destructive": [BASE + "/derived-destructive/shard*.json"],
    "reference-reorder": [BASE + "/reference-scalpel3/shard*.json"],
    "reference-destructive": [BASE + "/reference-scalpel3/shard*.json",
                              CAMP + "/hilgert-refdestr/shard*.json"],
}


def ref_destructive(s):
    return "missing" in s


# corpus -> (archive globs, scenario filter)
ARCHIVE_MAP = {
    "reference-reorder": (["03-evaluation-evidence/hilgert_full_shard*.json",
                           "03-evaluation-evidence/hilgert_dataset_5tool_FULL.json",
                           "03-evaluation-evidence/scalpel3_full_results/*.json"],
                          lambda s: not ref_destructive(s)),
    "reference-destructive": (["03-evaluation-evidence/destructive_6tool_FULL.json",
                               "03-evaluation-evidence/destructive_results/*.json",
                               "03-evaluation-evidence/hilgert_full_shard*.json",
                               "03-evaluation-evidence/scalpel3_full_results/*.json"],
                              ref_destructive),
    "extension": (["03-evaluation-evidence/ext_5tool_FULL.json",
                   "03-evaluation-evidence/ext_results/*.json",
                   "03-evaluation-evidence/scalpel3_ext_results/*.json"], None),
    "derived-reorder": (["05-real-destructive/results/*.json"],
                        lambda s: "reorder" in s),
    "derived-destructive": (["05-real-destructive/results/*.json"],
                            lambda s: "missing" in s),
    "alloc-512": (["06-blocksize-sweep/results_512/*.json"], None),
    "alloc-4096": (["06-blocksize-sweep/results_4096/*.json"], None),
    "alloc-8192": (["06-blocksize-sweep/results_8192/*.json"], None),
    "alloc-16384": (["06-blocksize-sweep/results_16384/*.json"], None),
    "alloc-32768": (["06-blocksize-sweep/results_32768/*.json"], None),
    "alloc-65536": (["06-blocksize-sweep/results_65536/*.json"], None),
    "chunkcount": ([], None),
}


def archive(paths, keep, tool):
    seen = {}
    for pat in paths:
        for f in sorted(glob.glob(os.path.join(ARCH, pat))):
            try:
                j = json.load(open(f, encoding="utf-8"))
            except Exception:
                continue
            for scen, block in (j.get("per_scenario") or {}).items():
                if keep and not keep(scen):
                    continue
                v = block.get(tool)
                if v and scen not in seen:
                    seen[scen] = v
    out = {k: sum((v.get(k) or 0) for v in seen.values()) for k in KEYS}
    out["scenarios"] = len(seen)
    return out


def campaign(corpus, tool, keep=None):
    """Per-image union of the shard records and the crash re-runs."""
    per = {}
    files = sorted(glob.glob(os.path.join(CAMP, corpus, "*.json")))
    for pat in NEWBASE.get(corpus, []):
        files += sorted(glob.glob(pat))
    # crash-rerun (first attempt) wrote all three corpora into ONE evidence
    # directory and clobbered itself; crash-rerun2 is the corrected run and is
    # the only one read here.
    files += sorted(glob.glob(os.path.join(CAMP, "crash-rerun2", corpus, "*.json")))
    agg = {k: 0 for k in KEYS}
    scens = set()
    for f in files:
        j = json.load(open(f, encoding="utf-8"))
        rerun = "crash-rerun" in f.replace("\\", "/")
        for scen, block in (j.get("per_scenario") or {}).items():
            if keep and not keep(scen):
                continue
            v = block.get(tool)
            if not v:
                continue
            scens.add(scen)
            for k in KEYS:
                agg[k] += v.get(k) or 0
        if rerun:
            per[f] = [(t["scenario"], t["image"]) for t in j.get("timings", [])]
    agg["scenarios"] = len(scens)
    agg["rerun_images"] = sum(len(v) for v in per.values())
    return agg


def main():
    hdr = f"{'corpus':24s} {'tool':9s} " + " ".join(
        f"{k:>18s}" for k in ("n", "complete", "partial", "fp"))
    print(hdr)
    print("-" * len(hdr))
    changed = []
    notrun = []
    for corpus, (paths, keep) in ARCHIVE_MAP.items():
        for tool in TOOLS:
            new = campaign(corpus, tool, keep)
            old = archive(paths, keep, tool) if paths else None
            if new["n"] == 0 and (old is None or old["n"] == 0):
                continue
            if old is None or old["n"] == 0:
                print(f"{corpus:24s} {tool:9s} "
                      f"{'(no archive run)':>18s} "
                      f"{new['complete']:>18d} {new['partial']:>18d} "
                      f"{new['fp']:>18d}")
                continue
            if new["n"] == 0:
                # pair not re-carved: tables keep the verified archive numbers
                print(f"{corpus:24s} {tool:9s} "
                      f"{'(not re-carved, archive kept)':>38s}"
                      f"  n={old['n']} complete={old['complete']} fp={old['fp']}")
                notrun.append((corpus, tool))
                continue
            cells = []
            for k in ("n", "complete", "partial", "fp"):
                o, n = old[k], new[k]
                cells.append(f"{o:>7d} ->{n:>7d}{'*' if o != n else ' '}")
                if o != n:
                    changed.append((corpus, tool, k, o, n))
            print(f"{corpus:24s} {tool:9s} " + " ".join(cells))
    print()
    print(f"{len(changed)} value(s) changed. * marks each one.")
    print(f"{len(notrun)} tool/corpus pair(s) not re-carved; their table numbers stay as verified in the archive.")
    print()
    print("real corpus")
    csvp = os.path.join(ARCH, "03-evaluation-evidence",
                        "real_sweep_5tool_full_table.csv")
    if os.path.exists(csvp):
        rows = list(csv.DictReader(open(csvp, newline="", encoding="utf-8")))
        print(f"  archive table: {len(rows)} rows "
              f"(the draft's \\realN = 471)")
    rc = os.path.join(CAMP, "real-corpus", "real_corpus.json")
    if os.path.exists(rc):
        j = json.load(open(rc, encoding="utf-8"))
        t = j.get("totals") or {}
        for tool, v in t.items():
            print(f"  campaign {tool:9s} "
                  + " ".join(f"{k}={v.get(k)}" for k in
                             ("n", "complete", "partial", "fp")))
    else:
        print(f"  campaign: no real_corpus.json at {rc}")


if __name__ == "__main__":
    main()
