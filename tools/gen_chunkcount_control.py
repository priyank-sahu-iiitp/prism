r"""Chunk-count control corpus.

Section 7.1 reports that reach follows chunk count rather than fragment depth,
but in every corpus we have, chunk count is confounded with the encoder: the
files carrying few data chunks are few-chunk files *because* of which program
wrote them, and that program differs from the one that wrote the many-chunk
files in other ways too. Any claim that chunk count is the operative variable
is therefore unidentified.

This removes the confound. For each source image it emits several variants
that differ in chunk count and in nothing else:

  * the same IHDR, the same ancillary chunks, in the same order
  * the SAME compressed bytes, byte for byte -- the zlib stream is never
    re-encoded, only re-divided, so compression level, filter choices and
    encoder identity are all held fixed by construction
  * only the IDAT chunk boundaries move

So the variants of one source decode to identical pixels from an identical
stream, and the single thing that varies is how many IDAT chunks it is cut
into, which is the anchor density the method depends on. A difference in reach
across variants of one source cannot be attributed to the encoder.

Output follows the reference dataset's layout and ground-truth schema, so
hilgert_dataset_eval.py reads it unchanged, with the chunk size folded into
the scenario name:

    <out>/scenarios/scenarios/<scenario>__idat<size>/<n>.img
    <out>/ground-truth/ground-truth/<scenario>__idat<size>/<n>.img.json

Seeding follows the convention documented in Section 5.4: one stream per
scenario derived from the master seed, keyed here on scenario name, cluster
and IDAT size, so an instance is reproducible on its own.

    py tools/gen_chunkcount_control.py --out cc --cluster 512
    py tools/gen_chunkcount_control.py --out cc --cluster 512 --self-check

NOTE: generation only. Carving waits for the frozen, tagged build so every
table comes from one campaign.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import struct
import sys
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gen_blocksize_control import (          # noqa: E402  (reuse, do not fork)
    MIN_FRAG_CLUSTERS, SCENARIOS, build, idat_count,
)

PNG_SIG = b"\x89PNG\r\n\x1a\n"

# The variable under test is chunk COUNT, so target counts directly and derive
# the byte size per source. Targeting bytes instead makes the variants collapse
# to one chunk on a small source, which silently removes the contrast. Section
# 7.1 reports no source between 5 and 116 data chunks, so these land on both
# sides of that gap for every source large enough to reach them.
TARGET_CHUNKS = [1, 2, 4, 8, 120, 160, 200]
MIN_IDAT_PAYLOAD = 64     # below this a "chunk" is header overhead, not data


def size_for_target(stream_len: int, target: int) -> int | None:
    """Byte size that cuts stream_len into `target` chunks, or None if the
    stream is too short to be cut that finely."""
    if target <= 1:
        return 0
    if stream_len // target < MIN_IDAT_PAYLOAD:
        return None
    return -(-stream_len // target)       # ceil, so the count lands exactly


def split_png(blob: bytes):
    """(chunks, idat_stream). Chunks are (type, payload) with IDAT removed;
    the concatenated IDAT payloads come back as one zlib stream."""
    if blob[:8] != PNG_SIG:
        raise ValueError("not a PNG")
    out, idat, off = [], [], 8
    while off + 8 <= len(blob):
        (length,) = struct.unpack(">I", blob[off:off + 4])
        ctype = blob[off + 4:off + 8]
        payload = blob[off + 8:off + 8 + length]
        if ctype == b"IDAT":
            idat.append(payload)
        else:
            out.append((ctype, payload))
        off += 12 + length
        if ctype == b"IEND":
            break
    return out, b"".join(idat)


def _chunk(ctype: bytes, payload: bytes) -> bytes:
    return (struct.pack(">I", len(payload)) + ctype + payload
            + struct.pack(">I", zlib.crc32(ctype + payload) & 0xFFFFFFFF))


def rechunk(blob: bytes, idat_size: int) -> bytes:
    """Rebuild the file with the IDAT stream cut into idat_size pieces.
    idat_size == 0 puts the whole stream in one chunk. The stream itself is
    copied, never recompressed."""
    chunks, stream = split_png(blob)
    step = idat_size if idat_size > 0 else max(1, len(stream))
    out = bytearray(PNG_SIG)
    wrote_idat = False
    for ctype, payload in chunks:
        if ctype == b"IEND" and not wrote_idat:
            for i in range(0, len(stream), step):
                out += _chunk(b"IDAT", stream[i:i + step])
            wrote_idat = True
        out += _chunk(ctype, payload)
    return bytes(out)


def self_check(blob: bytes, variant: bytes) -> None:
    """The variant must be a different division of identical data."""
    c0, s0 = split_png(blob)
    c1, s1 = split_png(variant)
    assert s0 == s1, "compressed stream changed"
    assert [t for t, _ in c0] == [t for t, _ in c1], "non-IDAT chunks changed"
    assert [p for _, p in c0] == [p for _, p in c1], "non-IDAT payloads changed"
    assert zlib.decompress(s0) == zlib.decompress(s1), "pixels changed"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sources",
                    default=r"J:\synthpng\02-datasets\Hilgert_Dataset"
                            r"\png-source-files\png-source-files")
    ap.add_argument("--out", required=True)
    ap.add_argument("--cluster", type=int, default=512)
    ap.add_argument("--per-scenario", type=int, default=20)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--limit-sources", type=int, default=0)
    ap.add_argument("--self-check", action="store_true",
                    help="verify each variant decodes to identical pixels")
    args = ap.parse_args()

    floor = args.cluster * 4 * MIN_FRAG_CLUSTERS * 2
    sources = sorted(p for p in Path(args.sources).rglob("*.png")
                     if p.stat().st_size >= floor)
    if args.limit_sources:
        sources = sources[:args.limit_sources]
    if not sources:
        print("no sources at or above %d bytes" % floor)
        return 1
    print("%d sources, cluster %d, target chunk counts %s"
          % (len(sources), args.cluster, TARGET_CHUNKS))

    out = Path(args.out)
    scen_root, gt_root = out / "scenarios" / "scenarios", out / "ground-truth" / "ground-truth"
    out.mkdir(parents=True, exist_ok=True)
    man = open(out / "manifest.csv", "w", newline="", encoding="utf-8")
    man.write("scenario,cluster,target_chunks,idat_size,instance,source,"
              "source_bytes,variant_bytes,idat_chunks,image_bytes,"
              "sub_cluster_idat,variant_sha256\n")

    made = 0
    sub_flagged: dict[int, int] = {c: 0 for c in TARGET_CHUNKS}
    for target in TARGET_CHUNKS:
        tag = "c%d" % target
        for kind, k in SCENARIOS:
            scen = "%dfrag_%s__%s" % (k, kind, tag)
            (scen_root / scen).mkdir(parents=True, exist_ok=True)
            (gt_root / scen).mkdir(parents=True, exist_ok=True)
            # documented convention: one stream per scenario, keyed so that an
            # instance does not depend on how many were generated before it
            rng = random.Random("%d:%s:%d:%d"
                                % (args.seed, scen, args.cluster, target))
            n = skipped = 0
            for i in range(args.per_scenario):
                src = sources[i % len(sources)]
                blob = src.read_bytes()
                try:
                    _, stream = split_png(blob)
                    idat_size = size_for_target(len(stream), target)
                    if idat_size is None:
                        skipped += 1          # too small to reach this count
                        continue
                    variant = rechunk(blob, idat_size)
                except (ValueError, zlib.error, struct.error) as e:
                    print("  skip %s: %s" % (src.name, e))
                    continue
                if args.self_check:
                    self_check(blob, variant)
                img, frags = build(variant, kind, k, args.cluster, rng)
                if img is None:
                    continue
                # ground truth names the variant, because the variant is what
                # was written to the image; the source name is kept for joins
                (scen_root / scen / ("%d.img" % n)).write_bytes(img)
                (gt_root / scen / ("%d.img.json" % n)).write_text(json.dumps(
                    {"files": [{"name": "data/pngs/" + src.name,
                                "hash": hashlib.sha256(variant).hexdigest(),
                                "fragments": frags}]}, indent=2))
                # a variant whose IDAT payload is smaller than one
                # allocation unit is a different regime: the chunk no longer
                # spans a cluster, so anchor spacing stops tracking chunk
                # count. Flagged rather than dropped, so it can be reported
                # separately or excluded at analysis time.
                sub_cluster = int(0 < idat_size < args.cluster)
                sub_flagged[target] += sub_cluster
                man.write("%s,%d,%d,%d,%d,%s,%d,%d,%d,%d,%d,%s\n"
                          % (scen, args.cluster, target, idat_size, n,
                             src.name, len(blob), len(variant),
                             idat_count(variant), len(img), sub_cluster,
                             hashlib.sha256(variant).hexdigest()))
                n += 1
            made += n
            print("  %-34s %3d images%s"
                  % (scen, n, "  (%d sources too small)" % skipped if skipped else ""))
    man.close()
    # One value that pins every generated image. manifest.csv already carries a
    # SHA-256 per variant, so hashing the manifest pins the whole set, and a
    # held-out deposit can cite this single hash instead of 700 of them.
    with open(out / "manifest.csv", "rb") as _mf:
        manifest_sha = hashlib.sha256(_mf.read()).hexdigest()
    lock = {
        "seed": args.seed,
        "manifest_sha256": manifest_sha,
        "cluster": args.cluster,
        "target_chunks": TARGET_CHUNKS,
        "min_idat_payload": MIN_IDAT_PAYLOAD,
        "images": made,
        "sub_cluster_idat_by_target": sub_flagged,
        "note": ("sub_cluster_idat marks variants whose IDAT payload is "
                 "smaller than one allocation unit; at that point chunk "
                 "count stops being a proxy for anchor spacing, so these "
                 "are reported separately or excluded rather than pooled"),
    }
    (out / "lockfile.json").write_text(json.dumps(lock, indent=2))
    flagged = sum(sub_flagged.values())
    print("\n%d disk images under %s" % (made, out))
    if flagged:
        print("%d variants flagged sub_cluster_idat: %s"
              % (flagged, {k: v for k, v in sub_flagged.items() if v}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
