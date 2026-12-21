"""Wilson 95% confidence intervals from the seed-battery scores.

Groups per-image scores by (scenario, block size) and computes, per cell, the
pooled per-truth-file COMPLETE rate with a Wilson score interval, plus the mean
scanline recovery rate for partials. Wide intervals at n=5 seeds are honest and
reported as such.

Usage: py tools/battery_stats.py disk-images/battery-5seeds/scores [--out stats.json]
"""
from __future__ import annotations

import argparse
import json
import math
import re
from collections import defaultdict
from pathlib import Path

Z = 1.959963985  # 95%


def wilson(k: int, n: int) -> tuple[float, float, float]:
    """Return (point, lo, hi) Wilson score interval for k/n."""
    if n == 0:
        return (0.0, 0.0, 0.0)
    p = k / n
    d = 1 + Z * Z / n
    centre = (p + Z * Z / (2 * n)) / d
    half = (Z * math.sqrt(p * (1 - p) / n + Z * Z / (4 * n * n))) / d
    return (p, max(0.0, centre - half), min(1.0, centre + half))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("scores")
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    # cell key -> [truths, complete, partial, fp, partial_rates...]
    cells: dict[tuple[str, str], dict] = defaultdict(
        lambda: {"truths": 0, "complete": 0, "partial": 0, "fp": 0,
                 "rates": [], "n_images": 0})
    pat = re.compile(r"^(.*)_(512|4096)_s\d+$")
    for f in sorted(Path(args.scores).glob("*.json")):
        m = pat.match(f.stem)
        if not m:
            continue
        scen, blk = m.group(1), m.group(2)
        s = json.loads(f.read_text())
        c = cells[(scen, blk)]
        c["truths"] += s["truths"]; c["complete"] += s["complete"]
        c["partial"] += s["partial"]; c["fp"] += s["fp_distinct"]
        c["rates"] += list(s.get("partial_rates", {}).values())
        c["n_images"] += 1

    rows = []
    hdr = (f"{'scenario':<12} {'blk':>4} {'seeds':>5} {'truth':>5} "
           f"{'compl':>5} {'complete rate (Wilson 95% CI)':<30} "
           f"{'part':>4} {'mean scanline':>13} {'FP':>3}")
    print(hdr); print("-" * len(hdr))
    for (scen, blk), c in sorted(cells.items()):
        p, lo, hi = wilson(c["complete"], c["truths"])
        mean_rate = (sum(c["rates"]) / len(c["rates"])) if c["rates"] else None
        ci = f"{p:.2f}  [{lo:.2f}, {hi:.2f}]"
        mr = f"{mean_rate:.1%}" if mean_rate is not None else "-"
        print(f"{scen:<12} {blk:>4} {c['n_images']:>5} {c['truths']:>5} "
              f"{c['complete']:>5} {ci:<30} {c['partial']:>4} {mr:>13} {c['fp']:>3}")
        rows.append({"scenario": scen, "block": blk, "seeds": c["n_images"],
                     "truths": c["truths"], "complete": c["complete"],
                     "complete_rate": round(p, 4), "ci_lo": round(lo, 4),
                     "ci_hi": round(hi, 4), "partial": c["partial"],
                     "mean_scanline": round(mean_rate, 4) if mean_rate else None,
                     "fp": c["fp"]})

    tot_t = sum(c["truths"] for c in cells.values())
    tot_c = sum(c["complete"] for c in cells.values())
    tot_fp = sum(c["fp"] for c in cells.values())
    p, lo, hi = wilson(tot_c, tot_t)
    print("-" * len(hdr))
    print(f"OVERALL complete rate {p:.3f} [{lo:.3f}, {hi:.3f}] over {tot_t} "
          f"truth-files; {tot_fp} distinct FP")
    if args.out:
        Path(args.out).write_text(json.dumps(rows, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
