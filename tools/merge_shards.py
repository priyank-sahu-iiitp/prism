"""Merge per-shard results from hilgert_dataset_eval.py into one report."""
from __future__ import annotations

import argparse
import glob
import json
import sys
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

KEYS = ("n", "truths", "complete", "partial", "fp", "equiv", "fail")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("dir")
    ap.add_argument("--pattern", default="hilgert_full_shard*.json")
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    files = sorted(glob.glob(str(Path(args.dir) / args.pattern)))
    if not files:
        print("no shard files found"); return 1

    totals, per_scen, tools = {}, {}, []
    done = 0
    for f in files:
        try:
            d = json.loads(Path(f).read_text())
        except Exception as exc:
            print(f"  skip {Path(f).name}: {exc}"); continue
        done += d.get("scenarios_done", 0)
        for tool, a in d.get("totals", {}).items():
            if tool not in totals:
                totals[tool] = {k: 0 for k in KEYS}
                totals[tool]["secs"] = 0.0
                tools.append(tool)
            for k in KEYS:
                totals[tool][k] += a.get(k, 0)
            totals[tool]["secs"] += a.get("secs", 0.0)
        per_scen.update(d.get("per_scenario", {}))
        print(f"  merged {Path(f).name}: {d.get('scenarios_done','?')} scenarios")

    print(f"\n{len(per_scen)} scenarios, {done} shard-scenarios accounted for")
    print("\n================ FULL DATASET TOTALS ================")
    hdr = (f"{'tool':<10} {'strict':>14} {'orig-convention':>18} "
           f"{'partial':>8} {'FP':>5} {'fail':>5} {'hours':>7}")
    print(hdr); print("-" * len(hdr))
    for t in tools:
        a = totals[t]
        tr = a["truths"] or 1
        print(f"{t:<10} {a['complete']:>6}/{a['truths']:<6} "
              f"({100*a['complete']/tr:>4.1f}%) "
              f"{a['equiv']:>6}/{a['truths']:<6} ({100*a['equiv']/tr:>4.1f}%) "
              f"{a['partial']:>8} {a['fp']:>5} {a['fail']:>5} "
              f"{a['secs']/3600:>7.2f}")

    if args.out:
        Path(args.out).write_text(json.dumps(
            {"totals": totals, "per_scenario": per_scen,
             "scenarios": len(per_scen)}, indent=2))
        print("\nwrote", args.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
