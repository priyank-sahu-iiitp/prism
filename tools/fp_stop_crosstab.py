#!/usr/bin/env python3
"""Cross-tabulate every false positive against the stop reason of its image.

The question this answers: are the false positives produced by images that
ran to completion and accepted something wrong, or by images the budget or
the memory cap stopped part-way, which then wrote whatever partial output
they were holding? The first is an acceptance problem. The second is an
output policy problem -- the carver should not emit what it has not
finished checking -- and would be fixed in the writer, not the oracle.

Stop reason comes from the per-image timing record. For images carved
before the per-image flags existed it is derived, by the documented rule in
backfill_stop_flags.py, from peak RSS and wall time; derived rows are
counted separately so a reader can see how much of the table rests on the
derivation rather than on a recorded flag.

Usage:
    py tools/fp_stop_crosstab.py [--campaign J:/synthpng/07-campaign]
                                 [--corpora reference-destructive,...]
    py tools/fp_stop_crosstab.py --self-check
"""
from __future__ import annotations

import argparse
import csv
import glob
import json
import os
import sys
from collections import Counter, defaultdict

CAP_MIB = 3000.0
BUDGET_S = 300.0
DESTRUCTIVE = ["reference-destructive", "derived-destructive"]


def stop_reason(rec, budget):
    """'cap' | 'budget' | 'completed', and whether it was recorded or derived.

    A recorded flag always wins. The derivation is the same rule
    backfill_stop_flags.py documents: a peak at or above the cap is a cap
    stop; otherwise a wall at or beyond the budget is a budget stop; cap
    takes precedence because a carve that trips the cap stops there
    whatever the clock says.
    """
    if rec.get("stop_reason_source") == "recorded":
        if rec.get("memory_cap_exceeded"):
            return "cap", "recorded"
        if rec.get("budget_exhausted"):
            return "budget", "recorded"
        return "completed", "recorded"
    peak_mib = (rec.get("peak_rss_kb") or 0) / 1024.0
    if peak_mib >= CAP_MIB:
        return "cap", "derived"
    if (rec.get("wall_s") or 0.0) >= budget:
        return "budget", "derived"
    return "completed", "derived"


def load(campaign, corpus):
    """(scenario, instance) -> (reason, source), and the FP rows per image."""
    reasons, budget = {}, BUDGET_S
    runs = sorted(glob.glob(os.path.join(campaign, "phase1", corpus,
                                         "*.json")))
    # The six re-carved crash images are recorded apart from the frozen
    # shards; a corpus total that leaves them out is short by those images.
    # crash-rerun2 keeps each corpus's per-output evidence in its own
    # directory; crash-rerun wrote all three to one path and kept only the
    # last. Prefer the second, fall back to the first if it is absent.
    rr2 = sorted(glob.glob(os.path.join(campaign, "phase1", "crash-rerun2",
                                        corpus, corpus + ".json")))
    runs += rr2 or sorted(glob.glob(os.path.join(
        campaign, "phase1", "crash-rerun", corpus + ".json")))
    rerun_keys = set()
    for f in runs:
        with open(f, encoding="utf-8") as fh:
            j = json.load(fh)
        budget = float((j.get("config") or {}).get("budget_s") or BUDGET_S)
        is_rerun = "crash-rerun" in f.replace("\\", "/")
        for r in j.get("timings", []):
            if r.get("tool") not in (None, "synthpng"):
                continue
            inst = os.path.splitext(r["image"])[0]
            reasons[(r["scenario"], inst)] = stop_reason(r, budget)
            if is_rerun:
                rerun_keys.add((r["scenario"], inst))
    fps = defaultdict(list)
    evs = sorted(glob.glob(os.path.join(campaign, "phase1", corpus,
                                        "evidence", "outputs_*.csv")))
    ev2 = sorted(glob.glob(os.path.join(campaign, "phase1", "crash-rerun2",
                                        corpus, "evidence", "outputs_*.csv")))
    evs += ev2 or sorted(glob.glob(os.path.join(
        campaign, "phase1", "crash-rerun", "evidence", "outputs_*.csv")))
    for f in evs:
        # Scenario names repeat across corpora (3frag_missing_middle exists
        # in the derived and every alloc corpus), so a row from the shared
        # crash-rerun evidence is only this corpus's if this corpus actually
        # re-ran that image.
        shared = "crash-rerun" in f.replace("\\", "/")
        with open(f, newline="", encoding="utf-8", errors="replace") as fh:
            for row in csv.DictReader(fh):
                if shared and (row.get("scenario"),
                               str(row.get("instance"))) not in rerun_keys:
                    continue
                if row.get("scenario") == "scenario":
                    continue
                if row.get("tool") != "synthpng":
                    continue
                if (row.get("verdict") or "").upper() != "FP":
                    continue
                fps[(row["scenario"], str(row["instance"]))].append(
                    {"output": row["output"], "bytes": row.get("bytes"),
                     "sha256": (row.get("sha256") or "")[:12]})
    return reasons, fps


def crosstab(campaign, corpora):
    out = {}
    for corpus in corpora:
        reasons, fps = load(campaign, corpus)
        if not reasons:
            out[corpus] = {"error": "no phase 1 records found"}
            continue
        images = Counter(r for r, _ in reasons.values())
        src = Counter(s for _, s in reasons.values())
        fp_images = Counter()
        fp_rows = Counter()
        unknown = []
        scens = {k[0] for k in reasons}
        for key, rows in fps.items():
            if key not in reasons:
                # The three crash re-runs shared one evidence directory, so
                # that CSV carries rows for scenarios belonging to other
                # corpora. Only an orphan inside this corpus's own scenarios
                # is an anomaly worth printing.
                if key[0] in scens:
                    unknown.append("/".join(key))
                continue
            reason = reasons[key][0]
            fp_images[reason] += 1
            fp_rows[reason] += len(rows)
        out[corpus] = {
            "images": dict(images), "flag_source": dict(src),
            "fp_images": dict(fp_images), "fp_rows": dict(fp_rows),
            "fp_rows_total": sum(fp_rows.values()),
            "fp_images_total": sum(fp_images.values()),
            "fp_without_a_timing_record": unknown,
        }
    return out


def render(tab):
    lines = []
    for corpus, t in tab.items():
        lines.append(f"== {corpus}")
        if "error" in t:
            lines.append(f"   {t['error']}")
            continue
        lines.append(f"   {'stop reason':12s} {'images':>7s} {'FP images':>10s}"
                     f" {'FP rows':>8s} {'FP rows/image':>14s}")
        for reason in ("completed", "budget", "cap"):
            n = t["images"].get(reason, 0)
            fi = t["fp_images"].get(reason, 0)
            fr = t["fp_rows"].get(reason, 0)
            lines.append(f"   {reason:12s} {n:7d} {fi:10d} {fr:8d}"
                         f" {(fr / n if n else 0):14.3f}")
        lines.append(f"   {'total':12s} {sum(t['images'].values()):7d}"
                     f" {t['fp_images_total']:10d} {t['fp_rows_total']:8d}")
        lines.append(f"   flag source: {t['flag_source']}")
        if t["fp_without_a_timing_record"]:
            lines.append("   FP with no timing record: "
                         + ", ".join(t["fp_without_a_timing_record"][:10]))
    return "\n".join(lines)


def self_check():
    rec = {"stop_reason_source": "recorded", "memory_cap_exceeded": True,
           "budget_exhausted": False, "peak_rss_kb": 10, "wall_s": 9.0}
    assert stop_reason(rec, 300.0) == ("cap", "recorded")
    rec = {"stop_reason_source": "recorded", "memory_cap_exceeded": False,
           "budget_exhausted": True, "peak_rss_kb": 10, "wall_s": 301.0}
    assert stop_reason(rec, 300.0) == ("budget", "recorded")
    # a recorded run that stopped for neither reason is a completion even
    # when its wall sits past the budget: the recorded flag is the authority
    rec = {"stop_reason_source": "recorded", "memory_cap_exceeded": False,
           "budget_exhausted": False, "peak_rss_kb": 10, "wall_s": 396.7}
    assert stop_reason(rec, 300.0) == ("completed", "recorded")
    # with no recorded flag the rule derives from peak RSS first
    rec = {"peak_rss_kb": int(3000.2 * 1024), "wall_s": 120.0}
    assert stop_reason(rec, 300.0) == ("cap", "derived")
    rec = {"peak_rss_kb": 1024 * 100, "wall_s": 305.0}
    assert stop_reason(rec, 300.0) == ("budget", "derived")
    rec = {"peak_rss_kb": 1024 * 100, "wall_s": 12.0}
    assert stop_reason(rec, 300.0) == ("completed", "derived")
    print("self-check OK: recorded flags win, derivation puts the cap first")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--campaign", default="J:/synthpng/07-campaign")
    ap.add_argument("--corpora", default=",".join(DESTRUCTIVE))
    ap.add_argument("--json")
    ap.add_argument("--self-check", action="store_true")
    a = ap.parse_args()
    if a.self_check:
        self_check()
        return 0
    tab = crosstab(a.campaign, [c for c in a.corpora.split(",") if c])
    print(render(tab))
    if a.json:
        with open(a.json, "w", encoding="utf-8") as fh:
            json.dump(tab, fh, indent=1)
        print(f"\nwrote {a.json}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
