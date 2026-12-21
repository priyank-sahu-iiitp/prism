"""Block-size control corpus.

Scalpel3 reports 99-100 percent on fragmented PNG, but its entire evaluation
uses a 16 KiB carving block size, whereas the reference dataset fragments at
512 bytes. Comparing on the reference dataset alone therefore confounds the
carver with the allocation unit it was validated against.

This generates the same scenarios, from the same source images, at two block
sizes, so block size is the only thing that differs. Output follows the
reference dataset's layout and ground-truth schema, so hilgert_dataset_eval.py
reads it unchanged:

    <out>/scenarios/scenarios/<scenario>/<n>.img
    <out>/ground-truth/ground-truth/<scenario>/<n>.img.json

Scenarios cover both families the paper cares about: reordering, where every
byte survives, and destruction, where interior bytes are overwritten.

    py tools/gen_blocksize_control.py --out ctl --cluster 512
    py tools/gen_blocksize_control.py --out ctl --cluster 16384
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import struct
from pathlib import Path

MIN_FRAG_CLUSTERS = 2


def idat_count(blob: bytes) -> int:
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


def cuts_for(size: int, k: int, cluster: int, rng: random.Random):
    total = size // cluster
    if total < k * MIN_FRAG_CLUSTERS:
        return None
    while True:
        c = sorted(rng.sample(range(MIN_FRAG_CLUSTERS,
                                    total - MIN_FRAG_CLUSTERS), k - 1))
        widths = [b - a for a, b in zip([0] + c, c + [total])]
        if all(w >= MIN_FRAG_CLUSTERS for w in widths):
            return [x * cluster for x in c]


def lay_down(pieces, order, cluster):
    """Place fragments on disk in `order`, each starting on a cluster
    boundary, and record the ground truth in disk order."""
    img, frags, pos = bytearray(), [], 0
    for logical in order:
        p = pieces[logical]
        img += p
        frags.append({"position": str(logical),
                      "start_byte": pos, "end_byte": pos + len(p)})
        pos += len(p)
        if pos % cluster:
            pad = cluster - pos % cluster
            img += b"\x00" * pad
            pos += pad
    return bytes(img), frags


def build(blob, kind, k, cluster, rng):
    """kind: 'reorder' keeps every byte; 'missing_end' and 'missing_middle'
    overwrite one fragment so no reassembly can succeed."""
    cuts = cuts_for(len(blob), k, cluster, rng)
    if cuts is None:
        return None, None
    bounds = [0] + cuts + [len(blob)]
    pieces = {i: blob[bounds[i]:bounds[i + 1]] for i in range(k)}

    if kind == "reorder":
        order = list(range(k))
        while order == list(range(k)):
            rng.shuffle(order)
        return lay_down(pieces, order, cluster)

    if kind == "missing_end":
        keep = list(range(k - 1))
        return lay_down({i: pieces[i] for i in keep}, keep, cluster)

    if kind == "missing_middle":
        gone = k // 2
        keep = [i for i in range(k) if i != gone]
        return lay_down({i: pieces[i] for i in keep}, keep, cluster)

    raise ValueError(kind)


SCENARIOS = [("reorder", 2), ("reorder", 3), ("reorder", 4),
             ("missing_end", 3), ("missing_middle", 3)]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sources",
                    default=r"C:\synthpng-release\02-datasets\Hilgert_Dataset"
                            r"\png-source-files\png-source-files")
    ap.add_argument("--out", required=True)
    ap.add_argument("--cluster", type=int, required=True)
    ap.add_argument("--per-scenario", type=int, default=20)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--min-source-bytes", type=int, default=0,
                    help="skip sources smaller than this; default k*cluster*2")
    ap.add_argument("--max-source-bytes", type=int, default=0,
                    help="skip sources larger than this; 0 = no cap. Pair it "
                         "with --min-source-bytes to hold one source band "
                         "fixed across every cluster size")
    ap.add_argument("--limit-sources", type=int, default=0,
                    help="use only the first N sources after filtering, so "
                         "every cluster size draws the same set")
    args = ap.parse_args()

    src_dir = Path(args.sources)
    floor = args.min_source_bytes or args.cluster * 4 * MIN_FRAG_CLUSTERS * 2
    # walk subdirectories: the real corpus is organised one folder per encoder
    # source, and a scenario should draw across all of them rather than
    # exhausting the first alphabetically
    ceiling = args.max_source_bytes or (1 << 62)
    found = sorted(p for p in src_dir.rglob("*.png")
                   if floor <= p.stat().st_size <= ceiling)
    groups = {}
    for p in found:
        groups.setdefault(p.parent.name, []).append(p)
    sources = []
    if len(groups) > 1:
        order = sorted(groups)
        i = 0
        while len(sources) < len(found):
            for g in order:
                if i < len(groups[g]):
                    sources.append(groups[g][i])
            i += 1
        print("interleaved %d sources across %d encoder groups"
              % (len(sources), len(groups)))
    else:
        sources = found
    if args.limit_sources:
        sources = sources[:args.limit_sources]
    if not sources:
        print("no sources at or above %d bytes" % floor)
        return 1
    print("%d sources >= %s bytes, cluster %s"
          % (len(sources), f"{floor:,}", f"{args.cluster:,}"))

    out = Path(args.out)
    scen_root = out / "scenarios" / "scenarios"
    gt_root = out / "ground-truth" / "ground-truth"
    out.mkdir(parents=True, exist_ok=True)
    man = open(out / "manifest.csv", "w", newline="", encoding="utf-8")
    man.write("scenario,cluster,instance,source,source_bytes,idat_chunks,image_bytes\n")

    made = 0
    for kind, k in SCENARIOS:
        scen = "%dfrag_%s" % (k, kind)
        (scen_root / scen).mkdir(parents=True, exist_ok=True)
        (gt_root / scen).mkdir(parents=True, exist_ok=True)
        rng = random.Random("%d:%s:%d" % (args.seed, scen, args.cluster))
        n = 0
        for i in range(args.per_scenario):
            src = sources[i % len(sources)]
            blob = src.read_bytes()
            img, frags = build(blob, kind, k, args.cluster, rng)
            if img is None:
                continue
            (scen_root / scen / ("%d.img" % n)).write_bytes(img)
            (gt_root / scen / ("%d.img.json" % n)).write_text(json.dumps(
                {"files": [{"name": "data/pngs/" + src.name,
                            "hash": hashlib.sha256(blob).hexdigest(),
                            "fragments": frags}]}, indent=2))
            man.write("%s,%d,%d,%s,%d,%d,%d\n"
                      % (scen, args.cluster, n, src.name, len(blob),
                         idat_count(blob), len(img)))
            n += 1
        made += n
        print("  %-24s %3d images" % (scen, n))
    man.close()
    print("\n%d disk images under %s" % (made, out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
