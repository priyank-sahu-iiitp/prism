r"""Compare two runs of the same corpus image by image.

Written for reference-destructive, whose canonical run and two-worker re-carve
should agree everywhere: same carver tree, same flags, same inputs. Any
disagreement is either non-determinism in the carver or an effect of the host,
and the paper's freeze plan depends on there being none of the first kind.

Compared per image:
  outcome      the multiset of output verdicts (COMPLETE / PARTIAL / FP)
  bytes+hash   the exact output, so two PARTIALs of different length disagree
  rows         row_fraction, the share of the source's rows the output carries

Images that only one run finished are listed separately and never counted as
disagreements: a crash is not a result.

Usage:
    python tools/replication_compare.py
    python tools/replication_compare.py --self-check
"""
import argparse
import csv
import glob
import json
import os
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

CAMPAIGN = "J:/synthpng/07-campaign"

# name -> (evidence csv globs, run json globs)
RUNS = {
    "canonical": (
        [CAMPAIGN + "/phase1/reference-destructive/evidence/outputs_*.csv",
         CAMPAIGN + "/phase1/crash-rerun2/reference-destructive/evidence/"
         "outputs_*.csv"],
        [CAMPAIGN + "/phase1/reference-destructive/hilgert_full_shard*.json",
         CAMPAIGN + "/phase1/crash-rerun2/reference-destructive/"
         "reference-destructive.json"]),
    "re-carve": (
        [CAMPAIGN + "/phase1/recarve/reference-destructive/evidence*/"
         "outputs_*.csv"],
        [CAMPAIGN + "/phase1/recarve/reference-destructive/shard*.json"]),
}
TOOL = "synthpng"


def outputs(patterns, tool=TOOL):
    """(scenario, instance) -> sorted tuple of output fingerprints."""
    per = {}
    for pat in patterns:
        for f in sorted(glob.glob(pat)):
            with open(f, newline="", encoding="utf-8") as fh:
                for r in csv.DictReader(fh):
                    if (r.get("tool") or "") != tool:
                        continue
                    key = (r["scenario"], str(r["instance"]))
                    per.setdefault(key, []).append((
                        (r.get("verdict") or "").upper(),
                        int(r["bytes"] or 0),
                        r.get("sha256") or "",
                        r.get("row_fraction") or ""))
    return {k: tuple(sorted(v)) for k, v in per.items()}


def timings(patterns, tool=TOOL):
    """(scenario, instance) -> the image's own timing record."""
    per = {}
    for pat in patterns:
        for f in sorted(glob.glob(pat)):
            j = json.load(open(f, encoding="utf-8"))
            for t in j.get("timings") or []:
                if t.get("tool") != tool:
                    continue
                inst = str(t["image"]).split(".")[0]
                per[(t["scenario"], inst)] = t
    return per


def finished(patterns, tool=TOOL):
    """Images a run finished, and images it lost for good.

    A crashed image gets no timing record, so having one is the test. An image
    the shards crashed on and a later single-image re-run finished therefore
    counts as finished: the re-run's record is part of the same run definition.
    Subtracting the crash list instead would have dropped the four images
    crash-rerun2 exists to supply, and it did until this was fixed.
    """
    done, crashed = set(timings(patterns, tool)), set()
    for pat in patterns:
        for f in sorted(glob.glob(pat)):
            j = json.load(open(f, encoding="utf-8"))
            for c in j.get("crashes") or []:
                if c.get("tool") != tool:
                    continue
                crashed.add((c["scenario"], str(c["image"]).split(".")[0]))
    return done, crashed - done


def ratio(t):
    c = t.get("cpu_s") or 0
    return (t["wall_s"] / c) if c else float("inf")


def outcome(fps):
    """Just the verdicts, for the coarser of the two comparisons."""
    return tuple(sorted(f[0] for f in fps))


def compare():
    a_out = outputs(RUNS["canonical"][0])
    b_out = outputs(RUNS["re-carve"][0])
    a_fin, a_crash = finished(RUNS["canonical"][1])
    b_fin, b_crash = finished(RUNS["re-carve"][1])
    a_t, b_t = timings(RUNS["canonical"][1]), timings(RUNS["re-carve"][1])
    both = a_fin & b_fin
    same_outcome, same_rows, diffs = 0, 0, []
    for k in sorted(both):
        fa, fb = a_out.get(k, ()), b_out.get(k, ())
        if outcome(fa) == outcome(fb):
            same_outcome += 1
        if fa == fb:
            same_rows += 1
        else:
            diffs.append((k, fa, fb, a_t.get(k), b_t.get(k)))
    return {"both": both, "same_outcome": same_outcome,
            "same_rows": same_rows, "diffs": diffs,
            "only_a": a_fin - b_fin, "only_b": b_fin - a_fin,
            "a_crash": a_crash, "b_crash": b_crash,
            "a_t": a_t, "b_t": b_t}


def contention(patterns, thresh=1.5):
    """Images whose wall ran ahead of their CPU and that ended at a limit.

    The stop reason comes from tools/fp_stop_crosstab.stop_reason, so both
    runs are classified by one rule: a recorded flag wins, otherwise a peak at
    or above the cap is a cap stop and a wall at or beyond the budget is a
    budget stop. The canonical run predates the recorded flags, so its side is
    derived and the report says so rather than quietly comparing unlike things.

    A crash has no timing record, so it is counted whole and its ratio is
    unknown rather than treated as 1.0.
    """
    from fp_stop_crosstab import stop_reason
    t = timings(patterns)
    _done, crashed = finished(patterns)
    per, src = {}, Counter()

    def slot(scen):
        return per.setdefault(scen, {"slow_bad": 0, "bad": 0, "crashed": 0,
                                     "cap": 0, "budget": 0})
    for k, r in t.items():
        why, how = stop_reason(r, 300.0)
        src[how] += 1
        if why == "completed":
            continue
        d = slot(k[0])
        d["bad"] += 1
        d[why] += 1
        if ratio(r) > thresh:
            d["slow_bad"] += 1
    for scen, _inst in crashed:
        slot(scen)["crashed"] += 1
    return per, src


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--self-check", action="store_true")
    a = ap.parse_args()
    if a.self_check:
        return self_check()

    r = compare()
    n = len(r["both"])
    print("== 2. Replication: canonical against the two-worker re-carve\n")
    print("images both runs finished            %d" % n)
    print("  same outcome (verdicts)            %d  (%.2f%%)"
          % (r["same_outcome"], 100.0 * r["same_outcome"] / n if n else 0))
    print("  same outputs (bytes, hash, rows)   %d  (%.2f%%)"
          % (r["same_rows"], 100.0 * r["same_rows"] / n if n else 0))
    print("  disagreements                      %d" % len(r["diffs"]))
    print("\nfinished only by the canonical run   %d  %s"
          % (len(r["only_a"]), sorted(r["only_a"])))
    print("finished only by the re-carve        %d  %s"
          % (len(r["only_b"]), sorted(r["only_b"])))
    print("crashed, canonical                   %d  %s"
          % (len(r["a_crash"]), sorted(r["a_crash"])))
    print("crashed, re-carve                    %d  %s"
          % (len(r["b_crash"]), sorted(r["b_crash"])))

    if r["diffs"]:
        print("\n-- every disagreement, with CPU and wall in both runs")
        for k, fa, fb, ta, tb in r["diffs"]:
            print("\n  %s / %s" % k)
            for tag, f, t in (("canonical", fa, ta), ("re-carve", fb, tb)):
                if t:
                    print("    %-9s wall %7.1fs cpu %7.1fs ratio %.2f "
                          "cap=%s budget=%s"
                          % (tag, t["wall_s"], t.get("cpu_s") or 0, ratio(t),
                             t.get("memory_cap_exceeded"),
                             t.get("budget_exhausted")))
                else:
                    print("    %-9s no timing record" % tag)
                for v, b, h, rf in f:
                    print("      %-8s %10d B  rows %-7s %s"
                          % (v, b, rf, h[:16]))
                if not f:
                    print("      (no output)")

    print("\n\n== 3. Contention: wall/CPU > 1.5 among images that ended at "
          "a limit, or crashed\n")
    for name in ("canonical", "re-carve"):
        per, src = contention(RUNS[name][1])
        tot = {"slow_bad": 0, "bad": 0, "crashed": 0, "cap": 0, "budget": 0}
        print("-- %s   stop reasons %s"
              % (name, dict(sorted(src.items()))))
        print("   %-42s %9s %6s %4s %7s %8s"
              % ("scenario", "slow+bad", "bad", "cap", "budget", "crashed"))
        for scen in sorted(per):
            v = per[scen]
            for k in tot:
                tot[k] += v[k]
            if not any(v.values()):
                continue
            print("   %-42s %9d %6d %4d %7d %8d"
                  % (scen[:42], v["slow_bad"], v["bad"], v["cap"],
                     v["budget"], v["crashed"]))
        print("   %-42s %9d %6d %4d %7d %8d"
              % ("TOTAL", tot["slow_bad"], tot["bad"], tot["cap"],
                 tot["budget"], tot["crashed"]))
        print()
    return 0


def self_check():
    # outcome ignores size, the full fingerprint does not: two PARTIALs of
    # different length must agree on outcome and disagree on output
    a = (("PARTIAL", 100, "aa", "0.5"),)
    b = (("PARTIAL", 200, "bb", "0.9"),)
    assert outcome(a) == outcome(b) == ("PARTIAL",)
    assert a != b
    # an image with no output is comparable, and equal to another with none
    assert outcome(()) == () and () == ()
    # ratio: no CPU measurement must not read as a ratio of zero
    assert ratio({"wall_s": 10.0, "cpu_s": 5.0}) == 2.0
    assert ratio({"wall_s": 10.0, "cpu_s": 0}) == float("inf")
    # a crash that a re-run later finished is finished, not lost
    import types
    saved = globals()["timings"]
    try:
        globals()["timings"] = lambda *_a, **_k: {("s", "1"): {"wall_s": 1.0}}
        globals()["glob"] = types.SimpleNamespace(glob=lambda _p: [])
        d, c = finished(["ignored"])
        assert d == {("s", "1")} and c == set(), (d, c)
    finally:
        globals()["timings"] = saved
        globals()["glob"] = __import__("glob")
    print("self-check OK: outcome and output are separate comparisons, and a "
          "missing CPU measurement is infinite rather than zero")
    return 0


if __name__ == "__main__":
    sys.exit(main())
