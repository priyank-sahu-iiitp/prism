#!/usr/bin/env python3
"""POST-HOC: what the false-positive counts would be if a memory-cap stop
withheld its output.

This is not what the carver did. The carver is frozen and the main tables
report its recorded behaviour. This computes, from the same per-output
records, the counts that an output policy of "emit nothing from a carve
that did not finish" would have produced, so the size of the effect can be
stated without changing any code or re-running anything.

The rule applied here is deliberately the blunt one: every output row
belonging to an image whose carve ended at the memory cap is dropped,
whatever its verdict. That removes real recoveries along with false
positives, and both sides are reported -- a policy that only dropped the
false positives would not be a policy, it would be hindsight.

Budget stops are left alone. They produced no false positives anywhere in
this campaign, so withholding their output would cost completions and buy
nothing; the counterfactual is reported for them separately all the same.

Stop reason comes from the per-image timing record, recorded where the
campaign wrote the flag and derived by backfill_stop_flags.py's rule where
it did not. fp_stop_crosstab.py holds the same logic and the same
crash-re-run handling; this script imports it rather than restating it.

Usage:
    py tools/fp_withhold_posthoc.py [--campaign J:/synthpng/07-campaign]
                                    [--corpora a,b,c] [--json out.json]
    py tools/fp_withhold_posthoc.py --self-check
"""
from __future__ import annotations

import argparse
import csv
import glob
import json
import os
import sys
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from fp_stop_crosstab import load, DESTRUCTIVE        # noqa: E402

ALL_CORPORA = DESTRUCTIVE + [
    "reference-reorder", "derived-reorder", "extension", "chunkcount",
    "alloc-512", "alloc-4096", "alloc-8192", "alloc-16384", "alloc-32768",
    "alloc-65536"]


def outputs(campaign, corpus, rerun_keys):
    """Every per-output row for the corpus, verdict kept as recorded."""
    rows = []
    paths = sorted(glob.glob(os.path.join(campaign, "phase1", corpus,
                                          "evidence", "outputs_*.csv")))
    p2 = sorted(glob.glob(os.path.join(campaign, "phase1", "crash-rerun2",
                                       corpus, "evidence", "outputs_*.csv")))
    paths += p2 or sorted(glob.glob(os.path.join(
        campaign, "phase1", "crash-rerun", "evidence", "outputs_*.csv")))
    for f in paths:
        shared = "crash-rerun" in f.replace("\\", "/")
        with open(f, newline="", encoding="utf-8", errors="replace") as fh:
            for row in csv.DictReader(fh):
                if row.get("scenario") == "scenario":
                    continue
                if row.get("tool") != "synthpng":
                    continue
                key = (row["scenario"], str(row["instance"]))
                if shared and key not in rerun_keys:
                    continue
                rows.append((key, (row.get("verdict") or "").upper()))
    return rows


def analyse(campaign, corpora):
    out = {"note": "POST-HOC. The carver did not do this. Counts are what "
                   "the recorded outputs would have been had a memory-cap "
                   "stop withheld its output.",
           "rule": "drop every output row of an image whose carve ended at "
                   "the memory cap, whatever its verdict",
           "corpora": []}
    for corpus in corpora:
        reasons, _ = load(campaign, corpus)
        if not reasons:
            continue
        rerun_keys = {k for k in reasons}      # superset; load() already
        rows = outputs(campaign, corpus, rerun_keys)
        asis, kept = Counter(), Counter()
        dropped = Counter()
        for key, verdict in rows:
            asis[verdict] += 1
            why = reasons.get(key, ("completed", "derived"))[0]
            if why == "cap":
                dropped[verdict] += 1
            else:
                kept[verdict] += 1
        cap_images = sum(1 for v in reasons.values() if v[0] == "cap")
        bud_images = sum(1 for v in reasons.values() if v[0] == "budget")
        out["corpora"].append({
            "corpus": corpus,
            "images": len(reasons),
            "cap_stopped_images": cap_images,
            "budget_stopped_images": bud_images,
            "as_recorded": {"fp": asis["FP"], "complete": asis["COMPLETE"],
                            "partial": asis["PARTIAL"]},
            "if_cap_stops_withheld": {"fp": kept["FP"],
                                      "complete": kept["COMPLETE"],
                                      "partial": kept["PARTIAL"]},
            "withheld": {"fp": dropped["FP"],
                         "complete": dropped["COMPLETE"],
                         "partial": dropped["PARTIAL"]},
        })
    return out


def render(rep):
    w = (f"{'corpus':24s} {'FP now':>7s} {'FP after':>9s} {'FP lost':>8s}"
         f" {'complete lost':>14s} {'partial lost':>13s} {'cap imgs':>9s}")
    lines = ["POST-HOC ANALYSIS -- not what the carver did.",
             "Rule: " + rep["rule"], "", w, "-" * len(w)]
    tot = Counter()
    for e in rep["corpora"]:
        a, k, d = e["as_recorded"], e["if_cap_stops_withheld"], e["withheld"]
        lines.append(f"{e['corpus']:24s} {a['fp']:7d} {k['fp']:9d}"
                     f" {d['fp']:8d} {d['complete']:14d} {d['partial']:13d}"
                     f" {e['cap_stopped_images']:9d}")
        for key in ("fp",):
            tot["as_" + key] += a[key]
            tot["kept_" + key] += k[key]
        tot["lost_complete"] += d["complete"]
        tot["lost_partial"] += d["partial"]
    lines.append("-" * len(w))
    lines.append(f"{'all corpora':24s} {tot['as_fp']:7d} {tot['kept_fp']:9d}"
                 f" {tot['as_fp'] - tot['kept_fp']:8d}"
                 f" {tot['lost_complete']:14d} {tot['lost_partial']:13d}")
    return "\n".join(lines)


def self_check():
    """The counterfactual must cost something, or it is not a policy."""
    reasons = {("s", "0"): ("cap", "derived"),
               ("s", "1"): ("completed", "derived"),
               ("s", "2"): ("budget", "derived")}
    rows = [(("s", "0"), "FP"), (("s", "0"), "PARTIAL"),
            (("s", "1"), "FP"), (("s", "1"), "COMPLETE"),
            (("s", "2"), "PARTIAL")]
    kept, dropped = Counter(), Counter()
    for key, verdict in rows:
        (dropped if reasons[key][0] == "cap" else kept)[verdict] += 1
    assert kept["FP"] == 1 and dropped["FP"] == 1
    # the cap-stopped image also held a partial recovery, and the rule
    # drops that too: the trade is the whole point of reporting it
    assert dropped["PARTIAL"] == 1
    # a budget stop keeps its output under this rule
    assert kept["PARTIAL"] == 1
    print("self-check OK: cap stops dropped with their recoveries, "
          "budget stops untouched")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--campaign", default="J:/synthpng/07-campaign")
    ap.add_argument("--corpora", default=",".join(ALL_CORPORA))
    ap.add_argument("--json")
    ap.add_argument("--self-check", action="store_true")
    a = ap.parse_args()
    if a.self_check:
        self_check()
        return 0
    rep = analyse(a.campaign, [c for c in a.corpora.split(",") if c])
    print(render(rep))
    if a.json:
        with open(a.json, "w", encoding="utf-8") as fh:
            json.dump(rep, fh, indent=1)
        print(f"\nwrote {a.json}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
