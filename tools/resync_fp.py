"""E3 resync false-positive rate.

E3 re-enters a DEFLATE stream after a gap. Strategy 1 scans for stored-block
headers (LEN == ~LEN); strategy 2 attempts a raw-inflate restart at every
(byte, bit) offset. Both accept a re-entry point only if the decode:

  * parses cleanly to the stream's final block (`d.eof`),
  * leaves exactly 4-5 bytes over (the zlib Adler-32 trailer),
  * produces no more output than the IHDR-declared raw size, and
  * carries a valid filter byte (<= 4) at every end-anchored scanline.

A reviewer will ask how often *random* bytes satisfy all four. This measures
it: feed random buffers to both strategies under realistic IHDR bounds and
count survivors. Any survivor is a false positive, since random data is not a
truncated PNG stream.

Reports the rate and the implied bound on E3's precision.

Usage:
  py tools/resync_fp.py [--trials 2000] [--bytes 4096] [--seed 7]
"""
from __future__ import annotations

import argparse
import random
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from pngcarver.resync import bit_brute_resync, find_stored_resync  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--trials", type=int, default=2000,
                    help="random buffers per strategy (default 2000)")
    ap.add_argument("--bytes", type=int, default=4096,
                    help="bytes per buffer (default 4096)")
    ap.add_argument("--seed", type=int, default=7)
    # a 640x480 RGBA image: stride = 1 + 640*4, expected = 480 * stride
    ap.add_argument("--width", type=int, default=640)
    ap.add_argument("--height", type=int, default=480)
    ap.add_argument("--channels", type=int, default=4)
    args = ap.parse_args()

    stride = 1 + args.width * args.channels
    expected = args.height * stride
    rng = random.Random(args.seed)

    print(f"IHDR bound: {args.width}x{args.height}x{args.channels}  "
          f"stride={stride}  expected_raw={expected:,} B")
    print(f"trials: {args.trials} random buffers of {args.bytes} B each\n")

    # bit-brute tries every (byte, bit) restart in the buffer; stored-block
    # only probes offsets whose LEN/NLEN redundancy already holds, so its
    # entry-point count is data-dependent and counted as one probe per sweep.
    entries_per_sweep = {
        "bit-brute    (strategy 2)": max(0, args.bytes - 4) * 8,
        "stored-block (strategy 1)": 1,
    }

    total_hits = 0
    for name, fn in (("stored-block (strategy 1)", find_stored_resync),
                     ("bit-brute    (strategy 2)", bit_brute_resync)):
        hits = 0
        t0 = time.perf_counter()
        for _ in range(args.trials):
            buf = rng.randbytes(args.bytes)
            hit = fn(buf, 0, expected_total=expected, stride=stride,
                     deadline=time.perf_counter() + 5.0)
            if hit is not None:
                hits += 1
        dt = time.perf_counter() - t0
        total_hits += hits
        entries = args.trials * entries_per_sweep[name]
        print(f"{name}:  {hits} survivor(s) / {args.trials} sweeps "
              f"({entries:,} entry points)   {dt:.1f}s")

    print()
    if total_hits:
        print(f"WARNING: {total_hits} false positive(s) observed. "
              f"E3 precision is not 1.0 and must be reported as such.")
        return 1

    # Rule of three: with 0 events in n trials, the one-sided 95% upper
    # bound on the underlying rate is 3/n.
    n_sweeps = args.trials
    n_entries = args.trials * entries_per_sweep["bit-brute    (strategy 2)"]
    print("No false positive on either strategy.")
    print(f"  95% upper bound, per resync sweep : p < {3/n_sweeps:.2e}")
    print(f"  95% upper bound, per entry point  : p < {3/n_entries:.2e}")
    print("\nThe four survivor criteria are jointly near-impossible for "
          "random data: reaching a final DEFLATE block, leaving exactly the "
          "4-byte Adler trailer, staying under the IHDR size bound, and "
          "emitting a valid filter byte on every end-anchored scanline.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
