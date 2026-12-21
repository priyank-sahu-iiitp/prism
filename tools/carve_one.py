"""Carve one image in a fresh process and report its cost on stdout as JSON.

Why a process per image, rather than carving several in one worker:

The memory cap is enforced by polling the process peak RSS
(GetProcessMemoryInfo/PeakWorkingSetSize on Windows, VmHWM on Linux) on the
same counter the time budget uses. A process peak never falls. So in a worker
that carves many images, the first image to drive the peak near the cap makes
every later image in that worker trip immediately, and each one is recorded as
a memory-cap stop it did not earn. Measured on this machine, cap 400 MB:

    braid2_512_s0.dd  alone                  -> memcap_stop False (peak 195 MB)
    braid3_512_s0.dd  drives peak to 403 MB  -> memcap_stop True   (correct)
    braid2_512_s0.dd  again, same process    -> memcap_stop True   (false)

Windows has no API to reset a process peak, so the cap cannot be made
per-image inside one process. One process per image makes the lifetime peak
equal to that image's peak, which is what a per-worker cap of 4,000 MB is
meant to mean, and it also makes the per-image peak RSS a real measurement
instead of a running maximum.

The carver itself is unchanged; only how the harness invokes it changes.

Usage (the harness calls this; the arguments mirror its own configuration):
  py tools/carve_one.py <image> <outdir> --blocksize 512 --mem-cap-mb 4000 \
     --budget 360 --anchor-mode known --emission runs --max-runs 4
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from pngcarver.carve import carve_image            # noqa: E402
from pngcarver import resync                       # noqa: E402

# Keys worth carrying back to the harness. The full summary contains per-run
# detail that the harness does not read and that would bloat every record.
_KEEP = ("complete", "partial", "rows_recovered", "rows_total",
         "budget_exhausted", "memory_cap_exceeded", "outputs",
         "anchor_mode", "emission", "tool_version")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("image")
    ap.add_argument("outdir")
    ap.add_argument("--blocksize", type=int, default=512)
    ap.add_argument("--mem-cap-mb", type=int, default=3000)
    ap.add_argument("--budget", type=float, default=360.0)
    ap.add_argument("--anchor-mode", default="known")
    ap.add_argument("--emission", default="runs")
    ap.add_argument("--max-runs", type=int, default=4)
    ap.add_argument("--validator", default="stream")
    a = ap.parse_args()

    t0, c0 = time.perf_counter(), os.times()
    err, summary = None, {}
    try:
        summary = carve_image(
            Path(a.image), Path(a.outdir), blocksize=a.blocksize,
            validator_name=a.validator, max_runs=a.max_runs,
            miss_recovery=True, anchor_mode=a.anchor_mode,
            emission=a.emission, mem_cap_mb=a.mem_cap_mb,
            budget=a.budget) or {}
    except BaseException as exc:                             # noqa: BLE001
        # Reported, not swallowed: the harness counts an exception as a crash,
        # which blocks the results until it is explained.
        import traceback
        err = {"exception": type(exc).__name__, "message": str(exc),
               "traceback": traceback.format_exc()}

    c1 = os.times()
    out = {k: summary.get(k) for k in _KEEP if k in summary}
    out.update({
        "image": os.path.basename(a.image),
        "size_bytes": os.path.getsize(a.image),
        "wall_s": round(time.perf_counter() - t0, 3),
        "cpu_user_s": round(c1.user - c0.user, 3),
        "cpu_sys_s": round(c1.system - c0.system, 3),
        "cpu_s": round((c1.user - c0.user) + (c1.system - c0.system), 3),
        # A real per-image peak: this process carved exactly one image.
        "peak_rss_kb": int(resync._peak_rss() // 1024),
        "cpu_source": "os.times (one process per image)",
        "mem_cap_mb": a.mem_cap_mb,
        "peak_at_cap_abort_kb": int(resync.memory_cap_exceeded() // 1024),
        "error": err})
    # Sole line on stdout, so the harness never has to guess which line is the
    # record. The carver's own chatter goes to stderr.
    sys.stdout.write(json.dumps(out) + "\n")
    return 0 if err is None else 1


if __name__ == "__main__":
    sys.exit(main())
