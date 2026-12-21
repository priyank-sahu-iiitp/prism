"""Derive per-image stop flags for images carved before the driver recorded them.

From campaign-freeze-2026-12-13.1 onward, hilgert_dataset_eval.py writes
`memory_cap_exceeded` and `budget_exhausted` into every timing record, taken
straight from the carver's own summary. Images carved before that have only
`peak_rss_kb` and `wall_s`, so their stop reason has to be derived, and this
tool is the one place that derivation is written down.

THE RULE

    memory_cap_exceeded := peak_rss_kb / 1024 >= MEM_CAP_MB      (3000 MiB)
    budget_exhausted    := not memory_cap_exceeded
                           and wall_s >= BUDGET_S                (300 s)

Cap before budget, because the carver treats them as mutually exclusive in
that order. Both inputs are already in the record and neither is re-measured.

WHAT IT CANNOT DO, AND WHY THAT IS NOT FIXED HERE

The rule reconciles exactly against the aggregated counts for five of the six
corpora in the 2026-12-13 campaign. It does not for reference-destructive:

    corpus                   n     derived_mc  agg_mc   derived_bud  agg_bud
    derived-destructive     199          1       1            0        0   OK
    derived-reorder         300          1       1            0        0   OK
    extension               449         10      10            0        0   OK
    real-corpus             471          0       0            0        0   OK
    reference-reorder       750          0       0            0        0   OK
    reference-destructive   546         76      72           24       25   MISMATCH

`peak_rss_kb` is the operating system's PeakWorkingSetSize for the whole
process -- interpreter, imported modules and allocator slack included -- while
the cap is enforced on the carver's own accounting. Four images reached an OS
peak at or just over 3,000 MiB without the carver's check firing (the boundary
cases sit at 3000.2 and 3000.5 MiB, inside 0.02 per cent of the cap), and one
recorded budget stop also peaked over it, so the rule claims it for the cap.
The records cannot say which four of the 76 are the false ones.

No threshold is tuned to close the gap. Any cut-off chosen to turn 76 into 72
is fitted to the same records it would then be scored on, which is the thing
the pre-registration forbids. The flags this tool emits therefore carry
`stop_reason_source: "derived"`, and a consumer that needs exact per-image
attribution in reference-destructive must re-carve it rather than trust these.

Usage:
    python backfill_stop_flags.py [--phase-dir DIR] [--write]
    python backfill_stop_flags.py --self-check

Without --write it only reports. With --write it adds the three keys to each
timing record in place, leaving every other field untouched.
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import sys

CAP_MIB = 3000
BUDGET_S = 300.0
DEFAULT_PHASE_DIR = r"J:\synthpng\07-campaign\phase1"


def derive(rec: dict) -> tuple[bool, bool]:
    """Return (memory_cap_exceeded, budget_exhausted) for one timing record."""
    peak_mib = (rec.get("peak_rss_kb") or 0) / 1024.0
    cap = peak_mib >= CAP_MIB
    budget = (not cap) and (rec.get("wall_s") or 0) >= BUDGET_S
    return cap, budget


def corpus_files(cdir: str) -> list[str]:
    return [f for f in glob.glob(os.path.join(cdir, "*.json"))
            if "evidence" not in f]


def process(phase_dir: str, write: bool) -> bool:
    """Report, and optionally write, derived flags. True if all corpora match."""
    hdr = ("%-24s %6s %11s %8s %12s %9s  %s"
           % ("corpus", "n", "derived_mc", "agg_mc", "derived_bud",
              "agg_bud", "verdict"))
    print(hdr)
    print("-" * len(hdr))
    all_ok = True
    for corpus in sorted(os.listdir(phase_dir)):
        cdir = os.path.join(phase_dir, corpus)
        if not os.path.isdir(cdir):
            continue
        files = corpus_files(cdir)
        if not files:
            continue
        n = mc = bud = agg_mc = agg_bud = 0
        recorded = 0
        for f in files:
            try:
                with open(f, encoding="utf-8") as fh:
                    d = json.load(fh)
            except Exception:                                # noqa: BLE001
                continue
            a = d.get("totals", {}).get("synthpng", {})
            agg_mc += a.get("memcap_stop", 0)
            agg_bud += a.get("budget_stop", 0)
            dirty = False
            for rec in d.get("timings", []):
                if rec.get("tool") != "synthpng":
                    continue
                n += 1
                if rec.get("stop_reason_source") == "recorded":
                    recorded += 1
                    mc += bool(rec.get("memory_cap_exceeded"))
                    bud += bool(rec.get("budget_exhausted"))
                    continue
                cap, budget = derive(rec)
                mc += cap
                bud += budget
                if write:
                    rec["memory_cap_exceeded"] = cap
                    rec["budget_exhausted"] = budget
                    rec["stop_reason_source"] = "derived"
                    dirty = True
            if dirty:
                with open(f, "w", encoding="utf-8") as fh:
                    json.dump(d, fh, indent=2)
        if n == 0:
            continue
        ok = (mc == agg_mc) and (bud == agg_bud)
        all_ok = all_ok and ok
        note = "OK" if ok else "MISMATCH"
        if recorded:
            note += "  (%d of %d recorded, not derived)" % (recorded, n)
        print("%-24s %6d %11d %8d %12d %9d  %s"
              % (corpus, n, mc, agg_mc, bud, agg_bud, note))
    print()
    print("ALL CORPORA RECONCILE" if all_ok
          else "RECONCILIATION FAILED -- see MISMATCH above; the rule is "
               "documented at the top of this file and is not tuned to fit")
    return all_ok


def self_check() -> None:
    """The rule, on the three cases that matter, plus the known shortfall."""
    # Cap stop: peak at the cap.
    assert derive({"peak_rss_kb": CAP_MIB * 1024, "wall_s": 120.0}) == (True, False)
    # Budget stop: under the cap, at the budget.
    assert derive({"peak_rss_kb": 400 * 1024, "wall_s": 300.0}) == (False, True)
    # Neither: light and quick.
    assert derive({"peak_rss_kb": 24 * 1024, "wall_s": 0.1}) == (False, False)
    # Cap wins when both would fire, matching the carver's own precedence.
    assert derive({"peak_rss_kb": CAP_MIB * 1024, "wall_s": 999.0}) == (True, False)
    # A missing peak must not be read as a cap stop.
    assert derive({"peak_rss_kb": None, "wall_s": 0.1}) == (False, False)
    # The known failure mode, stated as a test so it cannot be forgotten: an
    # image 0.2 MiB over the cap is indistinguishable here from a real cap
    # stop, and four such images are why reference-destructive does not
    # reconcile. The assertion records the behaviour, not an endorsement.
    assert derive({"peak_rss_kb": int(3000.2 * 1024), "wall_s": 240.3}) == (True, False)
    print("backfill_stop_flags self-check OK")


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--phase-dir", default=DEFAULT_PHASE_DIR)
    ap.add_argument("--write", action="store_true",
                    help="add the derived keys to the records in place")
    ap.add_argument("--self-check", action="store_true")
    args = ap.parse_args(argv)
    if args.self_check:
        self_check()
        return 0
    ok = process(args.phase_dir, args.write)
    # A mismatch is information, not a failure of this tool, so it does not
    # abort a pipeline; the caller decides. Exit 2 marks it distinctly.
    return 0 if ok else 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
