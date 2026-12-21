"""Generate MISS scenarios: a contiguous PNG whose middle blocks are
overwritten in place (the baseline's open problem: gap inside the IDAT).

Usage: py tools\\gen_miss.py SRC.png OUT.dd GAP_START_BLOCK GAP_BLOCKS
       [--filler random|zero] [--lead BLOCKS]

Writes OUT.dd plus OUT.dd.json (ground-truth manifest).
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

BS = 512


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("src")
    ap.add_argument("out")
    ap.add_argument("gap_start_block", type=int)
    ap.add_argument("gap_blocks", type=int)
    ap.add_argument("--filler", choices=("random", "zero"), default="random")
    ap.add_argument("--lead", type=int, default=4,
                    help="filler blocks before the file")
    args = ap.parse_args()

    data = Path(args.src).read_bytes()
    pad = (-len(data)) % BS
    data += b"\x00" * pad

    filler = (os.urandom(args.gap_blocks * BS) if args.filler == "random"
              else b"\x00" * (args.gap_blocks * BS))
    gs = args.gap_start_block * BS
    ge = gs + args.gap_blocks * BS
    if ge >= len(data):
        raise SystemExit("gap extends past file end")
    body = data[:gs] + filler + data[ge:]
    lead = os.urandom(args.lead * BS)
    trail = os.urandom(8 * BS)
    Path(args.out).write_bytes(lead + body + trail)

    manifest = {
        "source": str(args.src),
        "png_offset": len(lead),
        "png_size": len(data),
        "gap_file_range": [gs, ge],
        "gap_image_range": [len(lead) + gs, len(lead) + ge],
        "filler": args.filler,
    }
    Path(args.out + ".json").write_text(json.dumps(manifest, indent=2))
    print(f"{args.out}: png@{len(lead)} size={len(data)} "
          f"gap=[{gs},{ge}) filler={args.filler}")


if __name__ == "__main__":
    main()
