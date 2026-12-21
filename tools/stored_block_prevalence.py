"""Stored-block prevalence across the real-PNG corpus, stratified by source.

Answers the E3 Strategy-1 applicability question: for what fraction of real
PNGs does the IDAT stream contain DEFLATE stored blocks (the self-verifying,
byte-aligned re-entry points strategy 1 exploits)? Reuses corpus.analyze().

Usage: py tools/stored_block_prevalence.py "PNG Corpora" [--out prevalence.json]
  Each immediate subdirectory of the given root is treated as one source.
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from corpus import analyze  # noqa: E402


def scan_source(src_dir: Path) -> dict:
    rows = []
    for p in sorted(src_dir.rglob("*.png")):
        try:
            e = analyze(p)
        except Exception:
            e = None
        if e:
            rows.append(e)
    n = len(rows)
    if n == 0:
        return {"source": src_dir.name, "n": 0}
    cand = [e["stored_candidates"] for e in rows]
    with_stored_first = sum(1 for e in rows if e["first_block_stored"])
    with_any_cand = sum(1 for e in rows if e["stored_candidates"] > 0)
    return {
        "source": src_dir.name,
        "n": n,
        "pct_first_block_stored": round(100 * with_stored_first / n, 1),
        "pct_with_stored_candidate": round(100 * with_any_cand / n, 1),
        "stored_candidates_median": statistics.median(cand),
        "stored_candidates_max": max(cand),
        "pct_interlaced": round(100 * sum(e["interlaced"] for e in rows) / n, 1),
        "pct_multi_idat": round(100 * sum(e["idat_count"] > 1 for e in rows) / n, 1),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("root", help="corpus root; each subdir is one source")
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    root = Path(args.root)
    sources = [d for d in sorted(root.iterdir()) if d.is_dir()]
    results = [scan_source(d) for d in sources]

    hdr = (f"{'source':<16} {'N':>4} {'first=stored%':>13} "
           f"{'has-stored%':>11} {'cand med':>8} {'cand max':>8} "
           f"{'interlac%':>9} {'multiIDAT%':>10}")
    print(hdr)
    print("-" * len(hdr))
    tot_n = tot_first = tot_any = 0
    for r in results:
        if r["n"] == 0:
            print(f"{r['source'][:16]:<16}    0   (no PNGs)")
            continue
        print(f"{r['source'][:16]:<16} {r['n']:>4} "
              f"{r['pct_first_block_stored']:>12}% {r['pct_with_stored_candidate']:>10}% "
              f"{r['stored_candidates_median']:>8} {r['stored_candidates_max']:>8} "
              f"{r['pct_interlaced']:>8}% {r['pct_multi_idat']:>9}%")
        tot_n += r["n"]
    print("-" * len(hdr))
    print(f"{'TOTAL':<16} {tot_n:>4}")

    if args.out:
        Path(args.out).write_text(json.dumps(results, indent=2))
        print(f"\nwrote {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
