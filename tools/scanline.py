r"""Scanline recovery rate per carver and corpus, from the per-output records.

The paper's claim is partial recovery, so the quantity that matters is not
"did a file come back" but "how much of a damaged file came back". Every
per-output CSV carries `row_fraction`, the share of the true image's scanlines
present in the emitted output, so that number is read rather than recomputed.

Two rules, both deliberate:

  * the population is **damaged files with recovered rows** -- outputs whose
    verdict is PARTIAL with a row_fraction above zero. A false positive has no
    matched truth and is not a recovery of anything, so it never enters the
    mean; counting it as a 0 would drag the mean down with files that were
    never recovered at all, which flatters nothing but misdescribes the
    measurement.
  * a carver that recovered no damaged file has **no** mean and no median. The
    cell is a dash, not a zero: Hilgert returning nothing from 850 damaged
    files is not "0 per cent of a file recovered", it is no measurement.

Self-check: python tools/scanline.py --self-check
"""
import csv
import glob
import os
import statistics
import sys

DASH = "--"

# corpus -> evidence globs. Same sources the count tables read, so a scanline
# rate and a count in the same row cannot come from different runs.
EVIDENCE = {
    "reference-destructive": [
        "J:/synthpng/07-campaign/phase1/reference-destructive/evidence/"
        "outputs_*.csv",
        "J:/synthpng/07-campaign/phase1/crash-rerun2/reference-destructive/"
        "evidence/outputs_*.csv",
        "J:/synthpng/07-campaign/phase1/hilgert-refdestr/evidence*/"
        "outputs_*.csv",
        "J:/synthpng/07-campaign/baselines/reference-scalpel3/evidence*/"
        "outputs_*.csv",
    ],
    "derived-destructive": [
        "J:/synthpng/07-campaign/phase1/derived-destructive/evidence/"
        "outputs_*.csv",
        "J:/synthpng/07-campaign/baselines/derived-destructive/evidence*/"
        "outputs_*.csv",
    ],
}


def rows(corpus, tool, keep=None):
    """Every PARTIAL output of one carver, as (scenario, instance, fraction)."""
    out = []
    for pat in EVIDENCE.get(corpus, []):
        for path in sorted(glob.glob(pat)):
            with open(path, newline="", encoding="utf-8") as fh:
                for r in csv.DictReader(fh):
                    if r["tool"] != tool:
                        continue
                    if keep and not keep(r["scenario"]):
                        continue
                    if r["verdict"] != "PARTIAL":
                        continue
                    if r.get("duplicate") == "1":
                        continue
                    try:
                        f = float(r["row_fraction"] or 0.0)
                    except ValueError:
                        continue
                    if f > 0.0:
                        out.append((r["scenario"], r["instance"], f))
    return out


def rate(corpus, tool, keep=None):
    """Mean and median scanline recovery rate, as per cent, or dashes."""
    v = [f for _, _, f in rows(corpus, tool, keep)]
    if not v:
        return {"n": 0, "mean": None, "median": None}
    return {"n": len(v),
            "mean": 100.0 * statistics.fmean(v),
            "median": 100.0 * statistics.median(v)}


def cells(corpus, tool, keep=None, fmt="%.1f"):
    """The two table cells, already formatted, dashes when unmeasured."""
    r = rate(corpus, tool, keep)
    if r["mean"] is None:
        return DASH, DASH
    return fmt % r["mean"], fmt % r["median"]


def self_check():
    import tempfile
    hdr = ("scenario,instance,tool,output,bytes,sha256,verdict,duplicate,"
           "matched,row_fraction\n")
    body = [
        # two real partial recoveries for synthpng
        "s1,0,synthpng,0.png,10,h,PARTIAL,0,t.png,0.80",
        "s1,1,synthpng,0.png,10,h,PARTIAL,0,t.png,0.40",
        # a false positive must not enter the mean as a zero
        "s1,2,synthpng,0.png,10,h,FP,0,,0.0",
        # a duplicate output must not be double counted
        "s1,1,synthpng,1.png,10,h,PARTIAL,1,t.png,0.40",
        # a complete recovery is not a partial recovery
        "s1,3,synthpng,0.png,10,h,COMPLETE,0,t.png,1.0",
        # the other carver recovered nothing partial at all
        "s1,0,hilgert,0.png,10,h,FP,0,,0.0",
        "s2,0,synthpng,0.png,10,h,PARTIAL,0,t.png,0.60",
    ]
    d = tempfile.mkdtemp()
    p = os.path.join(d, "outputs_x.csv")
    with open(p, "w", encoding="utf-8") as fh:
        fh.write(hdr + "\n".join(body) + "\n")
    EVIDENCE["fixture"] = [p]

    r = rate("fixture", "synthpng")
    assert r["n"] == 3, r                      # 0.80, 0.40, 0.60
    assert abs(r["mean"] - 60.0) < 1e-9, r     # not 45.0, which a 0 FP gives
    assert abs(r["median"] - 60.0) < 1e-9, r

    # a scenario filter narrows the population
    r2 = rate("fixture", "synthpng", keep=lambda s: s == "s2")
    assert r2["n"] == 1 and abs(r2["mean"] - 60.0) < 1e-9, r2

    # a carver with no partial recovery has no rate, and it is not zero
    h = rate("fixture", "hilgert")
    assert h["n"] == 0 and h["mean"] is None, h
    assert cells("fixture", "hilgert") == (DASH, DASH)
    assert cells("fixture", "synthpng") == ("60.0", "60.0")

    print("self-check OK: a false positive is not a nought-per-cent recovery, "
          "a duplicate output is counted once, and a carver that recovered "
          "nothing has a dash rather than a zero")
    return 0


if __name__ == "__main__":
    if "--self-check" in sys.argv:
        sys.exit(self_check())
    for c in ("reference-destructive", "derived-destructive"):
        for t in ("synthpng", "hilgert", "scalpel3"):
            r = rate(c, t)
            print("%-22s %-9s n=%-4d mean=%-6s median=%s"
                  % (c, t, r["n"],
                     "%.2f" % r["mean"] if r["mean"] is not None else DASH,
                     "%.2f" % r["median"] if r["median"] is not None
                     else DASH))
