"""5-tool head-to-head over the real-PNG corpus, keeping every carved output.

Same disk images / same five tools as real_corpus_tool_comparison.py, but:
  - nothing is deleted: every disk image and every tool's carved output is
    kept on disk, laid out as
        <outroot>/<source>__<image_stem>/<tool>/...
    e.g. disk-images/_carved_all/100 PNG SS__img0000/synthpng/e00.png
                                 100 PNG SS__img0000/hilgert/e00.png
                                 100 PNG SS__img0000/foremost/...
  - a per-image, per-tool result table is written as a CSV
    (real_sweep_5tool_full_table.csv) with one row per disk image and one
    column per tool: COMPLETE / PARTIAL(rate) / FP / NONE.

Usage:
  py tools/real_corpus_tool_comparison_keepall.py "<corpus root>"
     [--per-source N] [--k 3] [--block 512] [--budget 60]
     [--tools synthpng hilgert foremost scalpel photorec]
     [--out-root DIR] [--csv FILE]
"""
from __future__ import annotations

import argparse
import csv
import sys
import time
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
from real_corpus_sweep import build_one                  # noqa: E402
from real_corpus_tool_comparison import (                 # noqa: E402
    ALL_TOOLS, EXTERNAL_RUNNERS, flatten_pngs, run_synthpng, run_hilgert,
)
from score import score_scenario                          # noqa: E402


def safe_name(s: str) -> str:
    return s.replace(" ", "_")


def sweep(corpus: Path, per_source: int, k: int, block: int, budget: float,
         tools: list[str], outroot: Path, ddroot: Path) -> list[dict]:
    rows: list[dict] = []
    for src in sorted(p for p in corpus.iterdir() if p.is_dir()):
        pngs = sorted(src.rglob("*.png"))
        if per_source:
            step = max(1, len(pngs) // per_source)
            pngs = pngs[::step][:per_source]
        ddwork = ddroot / src.name
        ddwork.mkdir(parents=True, exist_ok=True)
        t_src0 = time.perf_counter()
        n_ok = {t: 0 for t in tools}
        for idx, png in enumerate(pngs):
            dd = build_one(png, ddwork, k, block, idx)
            if dd is None:
                continue
            manifest = Path(str(dd) + ".json")
            image_key = f"{safe_name(src.name)}__{dd.stem}"
            imgroot = outroot / image_key
            imgroot.mkdir(parents=True, exist_ok=True)
            row = {"source": src.name, "image": dd.stem,
                  "source_png": png.name, "disk_image": str(dd)}
            for tool in tools:
                tooldir = imgroot / tool
                try:
                    if tool == "synthpng":
                        run_synthpng(dd, tooldir, block, budget)
                        flat = tooldir
                    elif tool == "hilgert":
                        run_hilgert(dd, tooldir, budget)
                        flat = tooldir / "flat"
                        flatten_pngs(tooldir, flat)
                    else:
                        EXTERNAL_RUNNERS[tool](dd, tooldir, budget)
                        flat = tooldir / "flat"
                        flatten_pngs(tooldir, flat)
                    s = score_scenario(manifest, flat)
                except Exception as exc:
                    row[tool] = f"ERR:{type(exc).__name__}"
                    continue
                if s["complete"] >= 1:
                    row[tool] = "COMPLETE"
                    n_ok[tool] += 1
                elif s["partial"] >= 1:
                    rate = next(iter(s.get("partial_rates", {}).values()), None)
                    row[tool] = f"PARTIAL({rate:.2f})" if rate is not None \
                        else "PARTIAL"
                elif s["fp_distinct"] >= 1:
                    row[tool] = "FP"
                else:
                    row[tool] = "NONE"
            rows.append(row)
        elapsed = time.perf_counter() - t_src0
        print(f"=== {src.name}  ({len(pngs)} images, {elapsed:.0f}s) ===  "
              + "  ".join(f"{t}={n_ok[t]}" for t in tools))
    return rows


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("corpus")
    ap.add_argument("--per-source", type=int, default=0)
    ap.add_argument("--k", type=int, default=3)
    ap.add_argument("--block", type=int, default=512)
    ap.add_argument("--budget", type=float, default=60.0)
    ap.add_argument("--tools", nargs="+", default=ALL_TOOLS)
    ap.add_argument("--out-root", default=None)
    ap.add_argument("--dd-root", default=None)
    ap.add_argument("--csv", default=None)
    args = ap.parse_args()

    outroot = Path(args.out_root) if args.out_root else \
        Path("./_work/_carved_all")
    ddroot = Path(args.dd_root) if args.dd_root else \
        Path("./_work/_all_disk_images")
    outroot.mkdir(parents=True, exist_ok=True)
    ddroot.mkdir(parents=True, exist_ok=True)
    csv_path = Path(args.csv) if args.csv else \
        Path("./_work/real_sweep_5tool_full_table.csv")

    t0 = time.perf_counter()
    print(f"keep-all 5-tool sweep: k={args.k}, block={args.block}, "
          f"per-source={args.per_source or 'all'}, tools={args.tools}")
    rows = sweep(Path(args.corpus), args.per_source, args.k, args.block,
                args.budget, args.tools, outroot, ddroot)

    fieldnames = ["source", "image", "source_png", "disk_image"] + args.tools
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()
        for r in rows:
            w.writerow(r)

    print(f"\n{len(rows)} images x {len(args.tools)} tools, "
          f"[{time.perf_counter()-t0:.0f}s total]")
    print(f"per-image-per-tool table -> {csv_path}")
    print(f"carved outputs -> {outroot}\\<source>__<image>\\<tool>\\")
    return 0


if __name__ == "__main__":
    sys.exit(main())
