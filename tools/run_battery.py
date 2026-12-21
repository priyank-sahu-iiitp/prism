"""Phase 5/6 end-to-end battery runner: carve every scenario in a battery
directory with SynthPNG and score against the manifests.

Usage: py tools\\run_battery.py BATTERY_DIR [--validator stream]
       [--max-runs 4] [--budget 120]
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

from pngcarver.carve import carve_image  # noqa: E402
from score import score_scenario        # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("battery")
    ap.add_argument("--validator", choices=("crc", "stream"),
                    default="stream")
    ap.add_argument("--max-runs", type=int, default=4)
    ap.add_argument("--budget", type=float, default=120.0)
    args = ap.parse_args()

    battery = Path(args.battery)
    images = sorted(battery.glob("*.dd"))
    if not images:
        print(f"no .dd scenarios in {battery}")
        return 1

    rows = []
    agg = {"truths": 0, "complete": 0, "partial": 0, "fp": 0}
    for img in images:
        outdir = battery / f"carved_{img.stem}"
        # Clean stale outputs: a prior run may have written a file this run
        # suppresses, and score_scenario would otherwise count it.
        if outdir.exists():
            shutil.rmtree(outdir)
        t0 = time.perf_counter()
        carve_image(img, outdir, validator_name=args.validator,
                    max_runs=args.max_runs, budget=args.budget,
                    log_path=battery / "logs" / f"{img.stem}.json")
        dt = time.perf_counter() - t0
        s = score_scenario(Path(str(img) + ".json"), outdir)
        s["time_s"] = round(dt, 2)
        rows.append(s)
        for k_src, k_dst in (("truths", "truths"), ("complete", "complete"),
                             ("partial", "partial"), ("fp_distinct", "fp")):
            agg[k_dst] += s[k_src]
        (battery / "scores").mkdir(exist_ok=True)
        (battery / "scores" / f"{img.stem}.json").write_text(
            json.dumps(s, indent=2))

    print(f"\n{'scenario':<18} {'truth':>5} {'compl':>5} {'part':>5} "
          f"{'FP':>3} {'prec':>6} {'recall':>6} {'F1':>6} {'time':>8} "
          f"partial-rates")
    for s in rows:
        pr = " ".join(f"{k}={v:.0%}" for k, v in s["partial_rates"].items())
        print(f"{s['scenario']:<18} {s['truths']:>5} {s['complete']:>5} "
              f"{s['partial']:>5} {s['fp_distinct']:>3} "
              f"{s['precision']:>6.2f} {s['recall']:>6.2f} {s['f1']:>6.2f} "
              f"{s['time_s']:>7.1f}s {pr}")
    n = agg["truths"]
    print(f"\naggregate: {agg['complete']}/{n} complete, "
          f"{agg['partial']} partial, {agg['fp']} distinct FP")
    return 0


if __name__ == "__main__":
    sys.exit(main())
