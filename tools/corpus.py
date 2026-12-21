"""Phase 5: corpus stratification + stored-block indicators.

Indexes every PNG under the given directories: dimensions, color type,
bit depth, interlace, IDAT count/layout, zlib FLEVEL, whether the first
DEFLATE block is stored, and a cheap count of plausible stored-block
headers in the stream (upper bound on strategy-1 re-entry points).

Usage: py tools\\corpus.py DIR [DIR ...] [--out corpus.json]
"""
from __future__ import annotations

import argparse
import json
import struct
import sys
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from pngcarver.chunks import parse_ihdr  # noqa: E402


def analyze(path: Path) -> dict | None:
    data = path.read_bytes()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    off = 8
    ihdr = None
    idat_sizes = []
    payload = bytearray()
    while off + 12 <= len(data):
        ln = struct.unpack(">I", data[off:off + 4])[0]
        ct = data[off + 4:off + 8]
        if ct == b"IHDR":
            ihdr = parse_ihdr(data[off + 8:off + 8 + ln])
        elif ct == b"IDAT":
            idat_sizes.append(ln)
            payload += data[off + 8:off + 8 + ln]
        elif ct == b"IEND":
            break
        off += 12 + ln
    if ihdr is None or not payload:
        return None

    flevel = (payload[1] >> 6) if len(payload) >= 2 else None
    # first DEFLATE block type: 3 header bits after the 2-byte zlib header
    first_btype = (payload[2] >> 1) & 3 if len(payload) >= 3 else None
    # cheap upper bound on stored-block re-entry candidates
    stored_candidates = 0
    deflate = payload[2:]
    for i in range(1, len(deflate) - 4):
        ln = deflate[i] | (deflate[i + 1] << 8)
        if ln and (ln ^ (deflate[i + 2] | (deflate[i + 3] << 8))) == 0xFFFF \
                and deflate[i - 1] >> 3 == 0:
            stored_candidates += 1
    try:
        raw_size = len(zlib.decompress(bytes(payload)))
    except zlib.error:
        raw_size = None
    return {
        "file": path.name,
        "bytes": len(data),
        "width": ihdr.width, "height": ihdr.height,
        "color_type": ihdr.color_type, "bit_depth": ihdr.bit_depth,
        "interlaced": bool(ihdr.interlace),
        "idat_count": len(idat_sizes),
        "idat_max": max(idat_sizes),
        "flevel": flevel,
        "first_block_stored": first_btype == 0,
        "stored_candidates": stored_candidates,
        "raw_size": raw_size,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("dirs", nargs="+")
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    entries = []
    for d in args.dirs:
        for p in sorted(Path(d).rglob("*.png")):
            try:
                e = analyze(p)
            except Exception as exc:
                print(f"  ! {p.name}: {type(exc).__name__}: {exc}")
                continue
            if e:
                entries.append(e)

    print(f"{'file':<34} {'size':>9} {'dims':>11} {'ct':>2} {'bd':>2} "
          f"{'il':>2} {'idat':>4} {'flv':>3} {'st1':>3} {'stcand':>6}")
    for e in entries:
        print(f"{e['file'][:34]:<34} {e['bytes']:>9} "
              f"{str(e['width']) + 'x' + str(e['height']):>11} "
              f"{e['color_type']:>2} {e['bit_depth']:>2} "
              f"{int(e['interlaced']):>2} {e['idat_count']:>4} "
              f"{str(e['flevel']):>3} {int(e['first_block_stored']):>3} "
              f"{e['stored_candidates']:>6}")
    n = len(entries)
    multi = sum(1 for e in entries if e["idat_count"] > 1)
    inter = sum(1 for e in entries if e["interlaced"])
    stored = sum(1 for e in entries if e["first_block_stored"])
    print(f"\n{n} PNGs: {multi} multi-IDAT, {inter} interlaced, "
          f"{stored} with stored first block")
    if args.out:
        Path(args.out).write_text(json.dumps(entries, indent=2))
        print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
