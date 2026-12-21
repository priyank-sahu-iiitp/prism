"""Phase 5: 6-scenario taxonomy generator with ground-truth manifests.

Types (block-aligned fragments, fixed seed, raw FAT32-free images):

  CONT   files stored contiguously
  SEQF   files split into k sequential fragments (filler gaps)
  NSQF   fragments stored out of order
  MISS   fragments missing: variant start / middle (in-place overwrite) /
         end (truncated)
  NEST   PNG stored inside the gap of another (depth 1 or 2)
  BRAID  2-4 PNGs interleaved run-by-run with no filler between

Manifest (SCENARIO.json): per-file source, byte SHA-256, render hash
(RGBA SHA-256 + dimensions), fragment map [(image_off, length, file_off)],
missing ranges. Dual verification per the methodology: byte hash for
COMPLETE, render rows for PARTIAL grading.

Usage:
  py tools\\gen_scenarios.py --battery OUTDIR [--size 64M] [--block 512]
                             [--seed 42] [--sources PNG ...]
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import random
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORKSPACE = HERE.parent.parent
DEFAULT_SOURCES_DIR = (WORKSPACE / "png-carving-master" / "png-carving-master"
                       / "png-carver" / "tests" / "data")


def parse_size(s: str) -> int:
    s = s.strip().upper()
    mult = 1
    if s.endswith("M"):
        mult, s = 1 << 20, s[:-1]
    elif s.endswith("K"):
        mult, s = 1 << 10, s[:-1]
    return int(s) * mult


def render_info(png_bytes: bytes):
    from PIL import Image
    with Image.open(io.BytesIO(png_bytes)) as im:
        im = im.convert("RGBA")
        return {"width": im.width, "height": im.height,
                "rgba_sha256": hashlib.sha256(im.tobytes()).hexdigest()}


class Builder:
    """Appends block-aligned segments and records fragment maps."""

    def __init__(self, size: int, block: int, rng: random.Random,
                 filler: str, filler_pool: bytes | None = None) -> None:
        self.size = size
        self.block = block
        self.rng = rng
        self.filler_mode = filler
        # "realfile" filler draws from a pool of other-file-type bytes (JPEG /
        # PDF): the forensically realistic case, and the one that stresses the
        # chunk-signature scan with plausible-looking noise.
        self.filler_pool = filler_pool
        if filler == "realfile" and not filler_pool:
            raise ValueError("realfile filler needs a non-empty filler_pool")
        self.buf = bytearray()
        self.files: dict[str, dict] = {}

    def _filler(self, nblocks: int) -> bytes:
        n = nblocks * self.block
        if self.filler_mode == "zero":
            return b"\x00" * n
        if self.filler_mode == "realfile":
            pool = self.filler_pool
            start = self.rng.randrange(len(pool))
            reps = -(-n // len(pool)) + 1
            return (pool * reps)[start:start + n]
        return self.rng.randbytes(n)

    def gap(self, nblocks: int) -> None:
        self.buf += self._filler(nblocks)

    def add_file(self, file_id: str, source: Path) -> bytes:
        data = Path(source).read_bytes()
        padded = data + b"\x00" * (-len(data) % self.block)
        self.files[file_id] = {
            "id": file_id,
            "source": str(source),
            "size": len(data),
            "padded_size": len(padded),
            "sha256": hashlib.sha256(data).hexdigest(),
            "render": render_info(data),
            "fragments": [],
            "missing": [],
        }
        return padded

    def place(self, file_id: str, padded: bytes, file_off: int,
              length: int) -> None:
        assert file_off % self.block == 0 and length % self.block == 0
        self.files[file_id]["fragments"].append(
            [len(self.buf), length, file_off])
        self.buf += padded[file_off:file_off + length]

    def place_overwritten(self, file_id: str, file_off: int,
                          length: int) -> None:
        self.files[file_id]["missing"].append([file_off, length])
        self.buf += self._filler(length // self.block)

    def cuts(self, padded_len: int, k: int) -> list[int]:
        """k-1 random interior cut points (block units) -> byte offsets."""
        nblocks = padded_len // self.block
        points = sorted(self.rng.sample(range(1, nblocks), k - 1))
        return [p * self.block for p in points]

    def finish(self, path: Path, meta: dict) -> None:
        if len(self.buf) > self.size:
            raise SystemExit(f"{path.name}: content {len(self.buf)} exceeds "
                             f"image size {self.size}")
        self.buf += self._filler((self.size - len(self.buf)) // self.block)
        path.write_bytes(self.buf)
        manifest = dict(meta)
        manifest["image"] = path.name
        manifest["image_size"] = self.size
        manifest["block"] = self.block
        manifest["files"] = list(self.files.values())
        Path(str(path) + ".json").write_text(json.dumps(manifest, indent=2))
        n_frag = sum(len(f["fragments"]) for f in self.files.values())
        print(f"  {path.name}: {len(self.files)} file(s), "
              f"{n_frag} fragment(s)")


def split_sequential(b: Builder, fid: str, padded: bytes, k: int,
                     gap_blocks=(4, 32)) -> None:
    cuts = b.cuts(len(padded), k)
    prev = 0
    for cut in cuts + [len(padded)]:
        b.place(fid, padded, prev, cut - prev)
        if cut != len(padded):
            b.gap(b.rng.randint(*gap_blocks))
        prev = cut


# ---------------------------------------------------------------------- #

def gen_cont(b: Builder, sources) -> None:
    for i, src in enumerate(sources[:3]):
        b.gap(b.rng.randint(2, 16))
        padded = b.add_file(f"f{i}", src)
        b.place(f"f{i}", padded, 0, len(padded))


def gen_seqf(b: Builder, sources) -> None:
    for i, src in enumerate(sources[:3]):
        b.gap(b.rng.randint(2, 16))
        padded = b.add_file(f"f{i}", src)
        split_sequential(b, f"f{i}", padded, k=b.rng.randint(2, 4))


def gen_nsqf(b: Builder, sources) -> None:
    for i, src in enumerate(sources[:2]):
        b.gap(b.rng.randint(2, 16))
        padded = b.add_file(f"f{i}", src)
        cuts = [0] + b.cuts(len(padded), 3) + [len(padded)]
        frags = [(cuts[j], cuts[j + 1] - cuts[j]) for j in range(3)]
        order = [1, 2, 0] if i % 2 == 0 else [2, 0, 1]
        for j in order:
            off, ln = frags[j]
            b.place(f"f{i}", padded, off, ln)
            b.gap(b.rng.randint(2, 8))


def gen_miss(b: Builder, sources, variant: str) -> None:
    padded = b.add_file("f0", sources[0])
    nblocks = len(padded) // b.block
    gap_blocks = max(2, nblocks // 12)
    b.gap(4)
    if variant == "start":
        b.place_overwritten("f0", 0, gap_blocks * b.block)
        b.place("f0", padded, gap_blocks * b.block,
                len(padded) - gap_blocks * b.block)
    elif variant == "middle":
        gs = (nblocks // 2) * b.block
        ge = gs + gap_blocks * b.block
        b.place("f0", padded, 0, gs)
        b.place_overwritten("f0", gs, ge - gs)
        b.place("f0", padded, ge, len(padded) - ge)
    elif variant == "end":
        keep = (nblocks - gap_blocks) * b.block
        b.place("f0", padded, 0, keep)
        b.files["f0"]["missing"].append([keep, len(padded) - keep])
    else:
        raise ValueError(variant)


def gen_nest(b: Builder, sources, depth: int) -> None:
    outer = b.add_file("f0", sources[0])
    cut0 = b.cuts(len(outer), 2)[0]
    b.gap(2)
    b.place("f0", outer, 0, cut0)
    b.gap(2)
    inner = b.add_file("f1", sources[1])
    if depth == 1:
        b.place("f1", inner, 0, len(inner))
    else:
        cut1 = b.cuts(len(inner), 2)[0]
        b.place("f1", inner, 0, cut1)
        b.gap(2)
        core = b.add_file("f2", sources[2])
        b.place("f2", core, 0, len(core))
        b.gap(2)
        b.place("f1", inner, cut1, len(inner) - cut1)
    b.gap(2)
    b.place("f0", outer, cut0, len(outer) - cut0)


def gen_braid(b: Builder, sources, k: int) -> None:
    padded = {}
    pos = {}
    for i, src in enumerate(sources[:k]):
        fid = f"f{i}"
        padded[fid] = b.add_file(fid, src)
        pos[fid] = 0
    b.gap(2)
    live = [f"f{i}" for i in range(k)]
    while live:
        for fid in list(live):
            remaining = (len(padded[fid]) - pos[fid]) // b.block
            if remaining <= 0:
                live.remove(fid)
                continue
            run = min(remaining, b.rng.randint(1, 8)) * b.block
            b.place(fid, padded[fid], pos[fid], run)
            pos[fid] += run
            if pos[fid] >= len(padded[fid]):
                live.remove(fid)


SCENARIOS = {
    "cont":        (gen_cont, {}),
    "seqf":        (gen_seqf, {}),
    "nsqf":        (gen_nsqf, {}),
    "miss_start":  (gen_miss, {"variant": "start"}),
    "miss_middle": (gen_miss, {"variant": "middle"}),
    "miss_end":    (gen_miss, {"variant": "end"}),
    "nest1":       (gen_nest, {"depth": 1}),
    "nest2":       (gen_nest, {"depth": 2}),
    "braid2":      (gen_braid, {"k": 2}),
    "braid3":      (gen_braid, {"k": 3}),
}


def default_sources() -> list[Path]:
    imgs = DEFAULT_SOURCES_DIR / "images"
    return [imgs / "cube.png", imgs / "erde.png", imgs / "flower.png",
            imgs / "logo.png", imgs / "ballon.png"]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--battery", metavar="OUTDIR",
                    help="generate the full taxonomy battery into OUTDIR")
    ap.add_argument("--size", default="64M")
    ap.add_argument("--block", type=int, default=512)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--filler", choices=("random", "zero"), default="random")
    ap.add_argument("--sources", nargs="*", default=None)
    args = ap.parse_args()

    if not args.battery:
        ap.error("--battery OUTDIR required")
    outdir = Path(args.battery)
    outdir.mkdir(parents=True, exist_ok=True)
    sources = ([Path(s) for s in args.sources] if args.sources
               else default_sources())
    size = parse_size(args.size)

    print(f"battery -> {outdir}  size={args.size} block={args.block} "
          f"seed={args.seed} filler={args.filler}")
    for name, (fn, kwargs) in SCENARIOS.items():
        rng = random.Random(f"{args.seed}/{name}")
        b = Builder(size, args.block, rng, args.filler)
        # rotate sources per scenario for variety, deterministically
        rot = rng.randrange(len(sources))
        srcs = sources[rot:] + sources[:rot]
        fn(b, srcs, **kwargs)
        b.finish(outdir / f"{name}_{args.block}.dd", {
            "scenario": name, "seed": args.seed,
            "filler": args.filler, **kwargs,
        })
    return 0


if __name__ == "__main__":
    sys.exit(main())
