"""CLI: pngcarver IMAGE [options]  (or: py -m pngcarver)"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .carve import carve_image


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="pngcarver",
        description="pngcarver — stream-aware syntactical PNG carver "
                    "(SynthPNG). Carves complete and fragmented PNGs from "
                    "raw disk images; recovers partial scanlines after "
                    "gaps where data was destroyed.")
    ap.add_argument("image", help="raw disk image to carve")
    ap.add_argument("-o", "--outdir", default=None,
                    help="output directory (default: carved_<image> beside "
                         "the image)")
    ap.add_argument("-b", "--blocksize", type=int, default=512,
                    help="allocation block size of the source filesystem "
                         "(default 512; use 4096 for modern filesystems)")
    ap.add_argument("--validator", choices=("crc", "stream"),
                    default="stream",
                    help="stream = E1+E2 stream-aware validation (default, "
                         "fast); crc = baseline-parity CRC-only search")
    ap.add_argument("--rounds", type=int, default=3,
                    help="highest repair round to run (0-3, default 3)")
    ap.add_argument("--max-runs", type=int, default=4,
                    help="max fragment runs per chunk interior in the "
                         "deepest composition search (default 4; baseline "
                         "parity: 3)")
    ap.add_argument("--feed-budget", type=int, default=65536,
                    help="stream validator: inflations per probe window, "
                         "after which the E1 rejection rate is reported "
                         "(default 65536). Not a ceiling")
    ap.add_argument("--min-reject-rate", type=float, default=0.0,
                    help="stream validator: switch E1 off once its "
                         "rejection rate over a probe window falls below "
                         "this. Default 0.0 = never disable (E1 measured "
                         "never-harmful, 120x on random filler and "
                         "break-even on zero filler). Set 1.0 to disable "
                         "E1 outright for the E2-only ablation")
    ap.add_argument("--strict-stream", action="store_true",
                    help="require a CRC-accepted candidate to also verify "
                         "end-to-end as a DEFLATE stream. CRC32 alone is a "
                         "32-bit test (P(false accept) ~ N/2^32: negligible "
                         "per image, ~0.69 over a 5e9-candidate corpus); "
                         "this second gate drives it to ~0. Off by default "
                         "because it could reject a spec-malformed file the "
                         "baseline oracle accepts")
    ap.add_argument("--budget", type=float, default=300.0,
                    help="wall-clock budget in seconds for the repair "
                         "search per image (default 300; 0 = unlimited)")
    ap.add_argument("--no-miss-recovery", action="store_true",
                    help="disable gap resync / partial recovery "
                         "(baseline-parity behavior)")
    ap.add_argument("--anchor-mode", choices=("known", "any"),
                    default="known",
                    help="anchor grammar: 'known' accepts only the "
                         "registered chunk types (published behaviour); "
                         "'any' additionally accepts a CRC-valid chunk of an "
                         "unregistered ancillary type (default: known)")
    ap.add_argument("--emission", choices=("runs", "suffix", "legacy"),
                    default="runs",
                    help="which recovered rows to emit after a gap resync: "
                         "'runs' emits every row taint tracking proves is "
                         "not window-derived, as maximal clean runs; "
                         "'suffix' emits only the last run and only when "
                         "the band ends clean; 'legacy' emits every placed "
                         "row, the published behaviour (default: runs)")
    ap.add_argument("--mem-cap-mb", type=int, default=0,
                    help="per-worker peak-memory cap in MB; a search that "
                         "exceeds it abandons the image and records why "
                         "(0 = no cap). Time alone does not bound the restart "
                         "path, which can fall back to a sweep")
    ap.add_argument("--log", default=None, help="write JSON decision log")
    ap.add_argument("-q", "--quiet", action="store_true")
    args = ap.parse_args(argv)

    if not Path(args.image).exists():
        print(f"error: {args.image} not found", file=sys.stderr)
        return 1

    summary = carve_image(
        args.image, args.outdir, blocksize=args.blocksize,
        validator_name=args.validator, rounds=args.rounds,
        max_runs=args.max_runs, stream_feed_budget=args.feed_budget,
        stream_min_reject_rate=args.min_reject_rate,
        stream_strict=args.strict_stream,
        miss_recovery=not args.no_miss_recovery,
        anchor_mode=args.anchor_mode, emission=args.emission,
        mem_cap_mb=args.mem_cap_mb,
        budget=args.budget if args.budget > 0 else None,
        log_path=args.log, verbose=not args.quiet)

    t = summary["totals"]
    if not args.quiet:
        note = "  [budget exhausted]" if summary["budget_exhausted"] else ""
        print(f"[*] done in {summary['elapsed_s']}s: "
              f"{t['files_complete']}/{t['png_signatures']} complete, "
              f"{t['files_written']} written, "
              f"{t['candidates_tested']} candidates tested{note}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
