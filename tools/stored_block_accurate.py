"""Accurate stored-block prevalence via a real DEFLATE block walk.

For each PNG: extract the IDAT zlib stream, strip the 2-byte zlib header and
4-byte Adler trailer, walk the DEFLATE blocks, and VALIDATE the walk by checking
the reconstructed output equals zlib.decompress(payload). Only files that
validate are tallied — a wrong walk is discarded, not miscounted.

Usage: py tools/stored_block_accurate.py "PNG Corpora" [--out accurate.json]
       [--smoke DIR]   # validate-only on one dir, print pass/fail counts
"""
from __future__ import annotations

import argparse
import json
import statistics
import struct
import sys
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from deflate_blocks import inflate_blocks  # noqa: E402


def idat_payload(data: bytes) -> bytes | None:
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    off, payload = 8, bytearray()
    while off + 12 <= len(data):
        ln = struct.unpack(">I", data[off:off + 4])[0]
        ct = data[off + 4:off + 8]
        if ct == b"IDAT":
            payload += data[off + 8:off + 8 + ln]
        elif ct == b"IEND":
            break
        off += 12 + ln
    return bytes(payload) if payload else None


def count_blocks(payload: bytes):
    """Return (n_stored, n_total) if the walk validates against zlib, else None."""
    try:
        ref = zlib.decompress(payload)
    except zlib.error:
        return None
    raw = payload[2:-4]  # strip zlib header + Adler-32
    try:
        out, blocks = inflate_blocks(raw)
    except Exception:
        return None
    if out != ref:
        return None
    stored = sum(1 for bt, _ in blocks if bt == 0)
    return stored, len(blocks)


def scan_source(src: Path) -> dict:
    n = validated = with_stored = 0
    stored_counts = []
    for p in sorted(src.rglob("*.png")):
        payload = idat_payload(p.read_bytes())
        if payload is None:
            continue
        n += 1
        r = count_blocks(payload)
        if r is None:
            continue
        validated += 1
        stored, _ = r
        stored_counts.append(stored)
        if stored:
            with_stored += 1
    out = {"source": src.name, "n": n, "validated": validated}
    if validated:
        out.update({
            "pct_with_stored_block": round(100 * with_stored / validated, 1),
            "stored_median": statistics.median(stored_counts),
            "stored_max": max(stored_counts),
        })
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("root")
    ap.add_argument("--out", default=None)
    ap.add_argument("--smoke", type=int, default=0,
                    help="validate only the first N PNGs found; print pass rate")
    args = ap.parse_args()
    root = Path(args.root)

    if args.smoke:
        pngs = sorted(root.rglob("*.png"))[:args.smoke]
        ok = bad = skip = 0
        for p in pngs:
            payload = idat_payload(p.read_bytes())
            if payload is None:
                skip += 1; continue
            r = count_blocks(payload)
            if r is None:
                bad += 1; print(f"  FAIL {p.name}")
            else:
                ok += 1; print(f"  ok   {p.name:<40} stored={r[0]:>3}/{r[1]}")
        print(f"\nsmoke: {ok} validated, {bad} failed, {skip} skipped")
        return 0 if bad == 0 else 1

    results = [scan_source(d) for d in sorted(root.iterdir()) if d.is_dir()]
    hdr = f"{'source':<16} {'N':>4} {'valid':>5} {'has-stored%':>11} {'med':>4} {'max':>4}"
    print(hdr); print("-" * len(hdr))
    for r in results:
        if r.get("validated"):
            print(f"{r['source'][:16]:<16} {r['n']:>4} {r['validated']:>5} "
                  f"{r['pct_with_stored_block']:>10}% {r['stored_median']:>4} {r['stored_max']:>4}")
        else:
            print(f"{r['source'][:16]:<16} {r['n']:>4} {r.get('validated',0):>5}   (none validated)")
    if args.out:
        Path(args.out).write_text(json.dumps(results, indent=2))
        print(f"\nwrote {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
