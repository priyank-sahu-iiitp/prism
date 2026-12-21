"""Extend the Hilgert reference dataset to 4, 5 and 6 fragments.

Their published set stops at k=4 and covers exactly one non-sequential
arrangement there (`4_frags_non_sequential_a_c_b_d`) against five permutation
scenarios at k=3. The baseline's generator emits
`front ++ sliding_window ++ back` = three contiguous runs = two skips, so a
k-fragment file needs k-1 skips and k>=4 is structurally out of its reach.
Filling in k=4 and adding k=5,6 tests that on their own dataset.

Output is byte-for-byte compatible with their format, so
`hilgert_dataset_eval.py` runs on it unchanged:

    <out>/scenarios/scenarios/<scenario>/<n>.img
    <out>/ground-truth/ground-truth/<scenario>/<n>.img.json
    <out>/png-source-files/png-source-files/     (junction to theirs)

Ground truth mirrors their schema exactly: fragments listed in DISK order,
`position` carrying the logical index as a string, `start_byte`/`end_byte`
giving the span within the disk image.

    py tools/gen_hilgert_ext.py --out Hilgert_Extended --per-scenario 50
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import random
import struct
from pathlib import Path

CLUSTER = 512          # their boundaries are 512-aligned, not 4K
MIN_FRAG_CLUSTERS = 8  # keep fragments meaningful; avoids degenerate slivers

# Arrangements to generate, named as they name theirs. Letters are logical
# fragment indices; the sequence is the order they are laid down on disk.
# Reverse orderings are the adversarial case; the others spread the skips.
ARRANGEMENTS = {
    4: ["d_c_b_a", "b_d_a_c", "c_a_d_b"],
    5: ["e_d_c_b_a", "b_d_a_e_c", "c_e_a_d_b"],
    6: ["f_e_d_c_b_a", "b_d_f_a_c_e", "d_a_f_c_e_b"],
}


def idat_count(blob: bytes) -> int:
    """Interior IDAT chunks are the anchors the repair navigates by. Files
    with very few of them (pngcrush-style single-IDAT output) leave the
    multi-run search nothing to grip, so record it per instance and report
    results stratified by it."""
    off, n = 8, 0
    while off + 8 <= len(blob):
        length = struct.unpack(">I", blob[off:off + 4])[0]
        ctype = blob[off + 4:off + 8]
        if ctype == b"IDAT":
            n += 1
        if ctype == b"IEND":
            break
        off += 12 + length
    return n


def split_points(size: int, k: int, rng: random.Random) -> list[int]:
    """k-1 interior split offsets, 512-aligned, each fragment non-trivial."""
    total = size // CLUSTER
    if total < k * MIN_FRAG_CLUSTERS:
        return []
    while True:
        cuts = sorted(rng.sample(range(MIN_FRAG_CLUSTERS,
                                       total - MIN_FRAG_CLUSTERS), k - 1))
        widths = [b - a for a, b in zip([0] + cuts, cuts + [total])]
        if all(w >= MIN_FRAG_CLUSTERS for w in widths):
            return [c * CLUSTER for c in cuts]


def build(blob: bytes, order: list[int], rng: random.Random):
    """Return (image bytes, fragment records in disk order)."""
    cuts = split_points(len(blob), len(order), rng)
    if not cuts:
        return None, None
    bounds = [0] + cuts + [len(blob)]
    pieces = {i: blob[bounds[i]:bounds[i + 1]] for i in range(len(order))}

    # Every fragment starts on a cluster boundary and occupies whole clusters;
    # the tail of a fragment shares no cluster with the next one. Only the
    # final logical fragment has a non-aligned length, and their single k=4
    # arrangement happens to place it last, which is why their offsets stay
    # aligned without padding. Under an arbitrary permutation it can land
    # anywhere, so pad each fragment out to its cluster boundary — that is
    # what a real allocator does, and the slack is what a carver must skip.
    img, frags, pos = bytearray(), [], 0
    for logical in order:
        piece = pieces[logical]
        img += piece
        frags.append({"position": str(logical),
                      "start_byte": pos,
                      "end_byte": pos + len(piece)})
        pos += len(piece)
        if pos % CLUSTER:                       # slack to the next boundary
            pad = CLUSTER - pos % CLUSTER
            img += b"\x00" * pad
            pos += pad
    return bytes(img), frags


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sources",
                    default="Hilgert_Dataset/png-source-files/png-source-files",
                    help="source PNGs; defaults to the reference dataset's own")
    ap.add_argument("--out", default="Hilgert_Extended")
    ap.add_argument("--per-scenario", type=int, default=50)
    ap.add_argument("--ks", type=int, nargs="+", default=[4, 5, 6])
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args()

    src_dir = Path(args.sources)
    sources = sorted(p for p in src_dir.glob("*.png"))
    if not sources:
        print(f"no PNGs under {src_dir}"); return 1
    print(f"{len(sources)} source PNGs from {src_dir}")

    out = Path(args.out)
    scen_root = out / "scenarios" / "scenarios"
    gt_root = out / "ground-truth" / "ground-truth"

    out.mkdir(parents=True, exist_ok=True)
    man = open(out / "manifest.csv", "w", newline="", encoding="utf-8")
    mw = csv.writer(man)
    mw.writerow(["scenario", "k", "arrangement", "instance", "source",
                 "source_bytes", "idat_chunks", "image_bytes"])

    made = 0
    for k in args.ks:
        for arr in ARRANGEMENTS[k]:
            order = [ord(c) - ord("a") for c in arr.split("_")]
            scen = f"{k}_frags_non_sequential_{arr}"
            (scen_root / scen).mkdir(parents=True, exist_ok=True)
            (gt_root / scen).mkdir(parents=True, exist_ok=True)
            # Seed per scenario so instances are reproducible and independent
            # of how many scenarios were generated before this one.
            rng = random.Random(f"{args.seed}:{scen}")
            n = 0
            for i in range(args.per_scenario):
                src = sources[i % len(sources)]
                blob = src.read_bytes()
                img, frags = build(blob, order, rng)
                if img is None:
                    print(f"  skip {src.name}: too small for k={k}")
                    continue
                (scen_root / scen / f"{n}.img").write_bytes(img)
                # Explicit encoding and newline, so the ground truth is
                # byte-identical whichever platform generates it. The default
                # translates \n to \r\n on Windows, and the corpus would then
                # fail to reproduce across operating systems.
                (gt_root / scen / f"{n}.img.json").write_text(json.dumps(
                    {"files": [{"name": f"data/pngs/{src.name}",
                                "hash": hashlib.sha256(blob).hexdigest(),
                                "fragments": frags}]}, indent=2),
                    encoding="utf-8", newline="")
                mw.writerow([scen, k, arr, n, src.name, len(blob),
                             idat_count(blob), len(img)])
                n += 1
            made += n
            man.flush()
            print(f"  {scen:<40} {n} images")
    man.close()
    print(f"\n{made} disk images under {out}")
    print("point hilgert_dataset_eval.py at", out.resolve())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
