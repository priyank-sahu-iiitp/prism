"""E3 evaluation: pixel-exact scanline recovery rate.

For each MISS scenario (OUT.dd + OUT.dd.json manifest), carves with the
stream validator, then compares the recovered PNG against the ground-truth
source row by row in RGBA space.

scanline recovery rate = pixel-exact rows / total rows.
"""
from __future__ import annotations

import io
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
PKG_ROOT = HERE.parent
sys.path.insert(0, str(PKG_ROOT))

from pngcarver.carve import carve_image  # noqa: E402


def rows_rgba(png_bytes: bytes):
    from PIL import Image
    with Image.open(io.BytesIO(png_bytes)) as im:
        im = im.convert("RGBA")
        raw = im.tobytes()
        w, h = im.size
    rb = w * 4
    return [raw[r * rb:(r + 1) * rb] for r in range(h)], w, h


def main() -> int:
    scenarios = [Path(p) for p in sys.argv[1:]]
    if not scenarios:
        print("usage: miss_eval.py SCENARIO.dd [...]")
        return 1
    print(f"{'scenario':<26} {'strategy':<13} {'head':>5} {'tail':>5} "
          f"{'exact':>5} {'height':>6} {'rate':>7} {'time':>7}")
    for img in scenarios:
        manifest = json.loads(Path(str(img) + ".json").read_text())
        truth = Path(manifest["source"]).read_bytes()
        outdir = img.parent / f"carved_{img.stem}"
        t0 = time.perf_counter()
        summary = carve_image(img, outdir, validator_name="stream",
                              log_path=img.parent / f"{img.stem}.log.json")
        dt = time.perf_counter() - t0
        entry = next((f for f in summary["files"]
                      if f.get("miss_recovery")), None)
        if entry is None:
            print(f"{img.name:<26} {'NO RECOVERY':<13} {'-':>5} {'-':>5} "
                  f"{'-':>5} {'-':>6} {'-':>7} {dt:6.1f}s")
            continue
        mi = entry["miss_recovery"]
        rec = (outdir / entry["output"]).read_bytes()
        t_rows, tw, th = rows_rgba(truth)
        r_rows, rw, rh = rows_rgba(rec)
        exact = sum(1 for a, b in zip(t_rows, r_rows) if a == b) \
            if (tw, th) == (rw, rh) else 0
        rate = exact / th
        print(f"{img.name:<26} {mi['strategy']:<13} {mi['rows_head']:>5} "
              f"{mi['rows_tail']:>5} {exact:>5} {th:>6} {rate:>7.1%} "
              f"{dt:6.1f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
