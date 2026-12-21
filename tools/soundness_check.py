"""Soundness of the stream validator: E1 must never prune a recoverable file.

The zero-false-positive property of the baseline is about *acceptance* — a
candidate is only ever accepted by the chunk CRC32. E1 and E2 additionally
*reject* candidates before the oracle sees them, so they could in principle
prune away a composition the oracle would have accepted. That would be a false
*rejection*, and it is the one way the stream validator could be unsound.

This check carves every image twice — once with the baseline CRC-only oracle,
once with E1+E2 — and asserts, per image:

  SOUNDNESS   every file recovered under `crc` is also recovered under
              `stream`, byte-for-byte (stream's recovery set is a superset).

  NO-FP       every complete output under either validator byte-matches a
              ground-truth source PNG.

Exits non-zero on any violation. Note the converse is expected to fail: within
a fixed budget `stream` recovers strictly more than `crc` (that is the point),
so a superset -- not equality -- is the correct assertion.

Usage:
  py tools/soundness_check.py [--budget 300] [--max-runs 3]
"""
from __future__ import annotations

import argparse
import hashlib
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


def ground_truth_hashes() -> dict[str, str]:
    return {hashlib.sha256(p.read_bytes()).hexdigest(): p.name
            for p in sorted(DATA.rglob("*.png"))}


def recovered_set(summary: dict) -> set[str]:
    """SHA-256 of every *complete* carve. Partial/miss-recovered outputs are
    re-encoded by design and carry no meaningful byte hash."""
    return {e["sha256"] for e in summary["files"]
            if e.get("complete") and "sha256" in e}


def carve(img: Path, validator: str, outroot: Path, **kw) -> tuple[dict, float]:
    t0 = time.perf_counter()
    s = carve_image(img, outroot / validator / img.stem,
                    validator_name=validator, **kw)
    return s, time.perf_counter() - t0


def anomalies(summary: dict) -> int:
    return sum(r["stream_stats"]["stream_anomalies"]
               for f in summary["files"] for r in f["repairs"]
               if r.get("stream_stats"))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--budget", type=float, default=300.0)
    ap.add_argument("--max-runs", type=int, default=3)
    ap.add_argument("--strict-stream", action="store_true",
                    help="run the stream validator with the end-to-end "
                         "DEFLATE verification promoted to a second "
                         "acceptance gate; the superset assertion must "
                         "still hold, proving the gate costs nothing")
    ap.add_argument("--out", default=None,
                    help="scratch output root (default: a temp dir)")
    args = ap.parse_args()

    images = sorted(IMAGES.glob("*.dd"))
    for name in ("frag2.dd", "frag3.dd"):
        p = SCENARIOS / name
        if p.exists():
            images.append(p)
    if not images:
        print("no test images found", file=sys.stderr)
        return 1

    import tempfile
    outroot = Path(args.out) if args.out else Path(tempfile.mkdtemp(
        prefix="soundness_"))
    truth = ground_truth_hashes()

    kw = dict(max_runs=args.max_runs, budget=args.budget)
    violations: list[str] = []
    rows = []
    total_anom = 0

    for img in images:
        s_crc, t_crc = carve(img, "crc", outroot, **kw)
        s_str, t_str = carve(img, "stream", outroot,
                             stream_strict=args.strict_stream, **kw)
        total_anom += anomalies(s_str)

        r_crc = recovered_set(s_crc)
        r_str = recovered_set(s_str)

        lost = r_crc - r_str            # SOUNDNESS violation
        gained = r_str - r_crc          # expected: stream finds more
        fp = [h for h in (r_crc | r_str) if h not in truth]  # NO-FP violation

        for h in lost:
            violations.append(
                f"SOUNDNESS {img.name}: stream lost {truth.get(h, h[:12])} "
                f"that crc recovered")
        for h in fp:
            violations.append(
                f"NO-FP     {img.name}: complete output {h[:12]} matches no "
                f"ground-truth PNG")

        rows.append((img.name, len(r_crc), len(r_str), len(gained),
                     "OK" if not lost and not fp else "VIOLATION",
                     t_crc, t_str))

    w = max(len(r[0]) for r in rows)
    print(f"\n{'image':<{w}} {'crc':>4} {'stream':>7} {'extra':>6} "
          f"{'verdict':>10} {'t_crc':>9} {'t_stream':>9}")
    for name, nc, ns, ng, verdict, tc, ts in rows:
        print(f"{name:<{w}} {nc:>4} {ns:>7} {ng:>6} {verdict:>10} "
              f"{tc:>8.2f}s {ts:>8.2f}s")

    tot_crc = sum(r[1] for r in rows)
    tot_str = sum(r[2] for r in rows)
    mode = "strict (stream is a 2nd acceptance gate)" if args.strict_stream \
        else "default (stream verification counts anomalies only)"
    print(f"\nmode: {mode}")
    print(f"complete recoveries: crc={tot_crc}  stream={tot_str}  "
          f"(stream must be >= crc, and a superset)")
    print(f"stream anomalies on CRC-accepted candidates: {total_anom}")

    if violations:
        print(f"\nFAIL - {len(violations)} violation(s):")
        for v in violations:
            print(f"  {v}")
        return 1

    print("\nPASS - stream recovery set is a superset of crc's on every "
          "image; no complete output failed to match ground truth.")
    print("      E1/E2 reject candidates, but never a recoverable one.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
