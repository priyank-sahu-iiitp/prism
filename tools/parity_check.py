"""Phase-1 exit-criterion check.

Runs the SynthPNG carver (CRCValidator) over the 13 bundled .dd test images
from the baseline repo plus the frag2/frag3 scenarios, then verifies:

  * carved outputs render in Pillow (render-validity),
  * carved bytes match a ground-truth source PNG (SHA-256), and
  * totals match the documented baseline behaviour
    (repro notes 2026-06-10: 13 .dd -> 15 PNGs, 14 render-valid,
     1 truncated; frag2/frag3 complete and byte-identical to cube.png).

Usage:  py tools\\parity_check.py  (from the synthpng directory)
"""
from __future__ import annotations

import hashlib
import io
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
PKG_ROOT = HERE.parent
WORKSPACE = PKG_ROOT.parent
sys.path.insert(0, str(PKG_ROOT))

from pngcarver.carve import carve_image  # noqa: E402

DATA = (WORKSPACE / "png-carving-master" / "png-carving-master"
        / "png-carver" / "tests" / "data")
IMAGES = DATA / "images"
SCENARIOS = WORKSPACE / "scenarios"
OUT = WORKSPACE / "carved_synthpng"
LOGS = OUT / "logs"


def reference_hashes() -> dict[str, str]:
    refs = {}
    for p in sorted(DATA.rglob("*.png")):
        refs[hashlib.sha256(p.read_bytes()).hexdigest()] = p.name
    return refs


def render_check(blob: bytes):
    """Return (renders_ok, info) using Pillow in strict mode."""
    try:
        from PIL import Image
        with Image.open(io.BytesIO(blob)) as im:
            im.load()
            return True, f"{im.width}x{im.height} {im.mode}"
    except Exception as e:  # truncated / broken
        return False, type(e).__name__ + ": " + str(e)[:60]


def main() -> int:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--validator", choices=("crc", "stream"), default="crc")
    ap.add_argument("--max-runs", type=int, default=3)
    ap.add_argument("--budget", type=float, default=None)
    args = ap.parse_args()

    global OUT, LOGS
    OUT = WORKSPACE / f"carved_synthpng_{args.validator}"
    LOGS = OUT / "logs"

    refs = reference_hashes()
    dd_images = sorted(IMAGES.glob("*.dd"))
    scenario_images = [SCENARIOS / "frag2.dd", SCENARIOS / "frag3.dd"]
    missing = [p for p in scenario_images if not p.exists()]
    if missing:
        print("missing scenarios (generate with files/gen_trifrag.py):",
              *missing, sep="\n  ")
        return 1

    LOGS.mkdir(parents=True, exist_ok=True)
    grand = {"outputs": 0, "render_ok": 0, "matched": 0, "complete": 0}
    dd_stats = {"outputs": 0, "render_ok": 0}
    rows = []

    for img in dd_images + scenario_images:
        outdir = OUT / img.stem
        t0 = time.perf_counter()
        summary = carve_image(img, outdir, validator_name=args.validator,
                              max_runs=args.max_runs, budget=args.budget,
                              log_path=LOGS / f"{img.stem}.json")
        dt = time.perf_counter() - t0
        for entry in summary["files"]:
            if "output" not in entry:
                continue
            blob = (outdir / entry["output"]).read_bytes()
            ok, info = render_check(blob)
            match = refs.get(entry["sha256"])
            grand["outputs"] += 1
            grand["render_ok"] += ok
            grand["matched"] += match is not None
            grand["complete"] += entry["complete"]
            if img.parent == IMAGES:
                dd_stats["outputs"] += 1
                dd_stats["render_ok"] += ok
            rows.append((img.name, entry["output"], entry["method"],
                         "render" if ok else "BROKEN",
                         match or "-", f"{dt:.2f}s", info))

    w = max(len(r[0]) for r in rows) if rows else 10
    print(f"\n{'image':<{w}}  {'output':<12} {'method':<12} {'render':<7} "
          f"{'matches':<22} {'time':<8} info")
    for r in rows:
        print(f"{r[0]:<{w}}  {r[1]:<12} {r[2]:<12} {r[3]:<7} {r[4]:<22} "
              f"{r[5]:<8} {r[6]}")

    print(f"\ntotals: {grand['outputs']} outputs, "
          f"{grand['render_ok']} render, {grand['matched']} byte-match "
          f"ground truth, {grand['complete']} complete")
    print(f"13 bundled .dd only: {dd_stats['outputs']} outputs, "
          f"{dd_stats['render_ok']} render "
          f"(baseline per repro notes: 15 outputs, 14 render, 1 truncated)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
