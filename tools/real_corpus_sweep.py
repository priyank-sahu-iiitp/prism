"""Broad recovery sweep over the real-PNG corpus.

For each real PNG: plant it in a raw disk image split into k sequential
block-aligned fragments (random filler in the gaps), carve with the stream
validator, and score the recovered pixels against the original by render-hash.
Aggregate complete / partial / false-positive per source.

This turns "we recover our test images" into "we recover real-world PNGs from
several encoders and content types."

Usage:
  py tools/real_corpus_sweep.py "<corpus root>" [--per-source N] [--k 3]
     [--block 512] [--budget 60] [--out sweep.json]
Each immediate subdirectory of the corpus root is one source; --per-source 0
means every PNG.
"""
from __future__ import annotations

import argparse
import json
import struct
import sys
import time
from pathlib import Path

try:                                    # corpus filenames may be non-ASCII
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
from gen_scenarios import Builder, split_sequential      # noqa: E402
from score import score_scenario                          # noqa: E402
from pngcarver.carve import carve_image                   # noqa: E402


def png_block_span(path: Path, block: int) -> int:
    data = path.read_bytes()
    return (len(data) + block - 1) // block


def build_one(png: Path, work: Path, k: int, block: int, idx: int) -> Path | None:
    """Write a k-fragment SEQF disk image for one PNG; return the .dd path.
    The .dd is named by index (ASCII) so non-ASCII source names never reach
    console/path encoding."""
    import random
    span = png_block_span(png, block)
    if span < k + 2:            # too small to fragment into k runs
        return None
    # disk = padded file + generous gap/margin, rounded to blocks
    size = (span + 80 * k + 16) * block
    rng = random.Random(png.name)
    b = Builder(size, block, rng, "random")
    try:
        padded = b.add_file("f0", png)          # needs a decodable PNG (PIL)
    except Exception:
        return None
    b.gap(rng.randint(2, 12))
    split_sequential(b, "f0", padded, k=k)
    dd = work / (f"img{idx:04d}.dd")
    try:
        b.finish(dd, {"scenario": "seqf_real", "source": png.parent.name})
    except SystemExit:
        return None
    return dd


def sweep(corpus: Path, per_source: int, k: int, block: int, budget: float,
          workroot: Path):
    results = {}
    for src in sorted(p for p in corpus.iterdir() if p.is_dir()):
        pngs = sorted(src.rglob("*.png"))
        if per_source:
            step = max(1, len(pngs) // per_source)
            pngs = pngs[::step][:per_source]
        agg = {"source": src.name, "n": 0, "complete": 0, "partial": 0,
               "fp": 0, "skipped": 0, "carve_fail": 0, "part_rates": []}
        work = workroot / src.name
        work.mkdir(parents=True, exist_ok=True)
        for idx, png in enumerate(pngs):
            dd = build_one(png, work, k, block, idx)
            if dd is None:
                agg["skipped"] += 1
                continue
            agg["n"] += 1
            outdir = work / (f"carved_img{idx:04d}")
            if outdir.exists():          # never score stale outputs from a prior run
                import shutil
                shutil.rmtree(outdir, ignore_errors=True)
            try:
                carve_image(dd, outdir, blocksize=block,
                            validator_name="stream", max_runs=4, budget=budget)
                s = score_scenario(Path(str(dd) + ".json"), outdir)
            except Exception:
                agg["carve_fail"] += 1
                continue
            agg["complete"] += s["complete"]
            agg["partial"] += s["partial"]
            agg["fp"] += s["fp_distinct"]
            agg["part_rates"] += list(s["partial_rates"].values())
            # tidy: drop the big .dd, keep nothing heavy
            try:
                dd.unlink(); Path(str(dd) + ".json").unlink()
            except OSError:
                pass
        results[src.name] = agg
        rate = 100 * agg["complete"] / agg["n"] if agg["n"] else 0
        print(f"  {src.name:<16} {agg['complete']:>3}/{agg['n']:<3} complete "
              f"({rate:4.0f}%)  partial={agg['partial']}  FP={agg['fp']}  "
              f"skipped={agg['skipped']}")
    return results


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("corpus")
    ap.add_argument("--per-source", type=int, default=0)
    ap.add_argument("--k", type=int, default=3)
    ap.add_argument("--block", type=int, default=512)
    ap.add_argument("--budget", type=float, default=60.0)
    ap.add_argument("--out", default=None)
    ap.add_argument("--work", default=None)
    args = ap.parse_args()

    work = Path(args.work) if args.work else \
        Path("./_work/_realsweep")
    work.mkdir(parents=True, exist_ok=True)
    t0 = time.perf_counter()
    print(f"sweep: k={args.k}-fragment SEQF, block={args.block}, "
          f"per-source={args.per_source or 'all'}")
    res = sweep(Path(args.corpus), args.per_source, args.k, args.block,
                args.budget, work)

    tot = {kk: sum(r[kk] for r in res.values())
           for kk in ("n", "complete", "partial", "fp", "skipped", "carve_fail")}
    rate = 100 * tot["complete"] / tot["n"] if tot["n"] else 0
    print(f"\nTOTAL {tot['complete']}/{tot['n']} complete ({rate:.1f}%), "
          f"{tot['partial']} partial, {tot['fp']} FP, "
          f"{tot['skipped']} too-small-skipped, {tot['carve_fail']} carve-fail "
          f"[{time.perf_counter()-t0:.0f}s]")
    if args.out:
        Path(args.out).write_text(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
