"""Reproducible dataset builder for the SynthPNG evaluation corpus.

Every disk image is generated from a seeded RNG, so a reviewer who clones this
repository and runs `make_datasets.py all` obtains byte-identical images. The
SHA-256 of each image is recorded in DATASETS.lock.json; `make_datasets.py
verify` re-hashes and diffs. Alongside our own ground-truth manifests each
family also emits an `info.json` in the schema published by Hilgert et al.
(fkie-cad/png-carving, tests/data/pngs/info.json) so both toolchains read the
same ground truth.

Reviewer quickstart
-------------------
    pip install -e .
    py tools/make_datasets.py all --out ../disk-images
    py tools/make_datasets.py verify --out ../disk-images

Single family
-------------
    py tools/make_datasets.py frag-depth    --out ../disk-images --depths 2 3 4 5
    py tools/make_datasets.py seed-battery  --out ../disk-images --seeds 0 1 2 3 4
    py tools/make_datasets.py miss-sweep    --out ../disk-images --gaps 1 5 10 20 50 100
    py tools/make_datasets.py filler-matrix --out ../disk-images --filler-src DIR
    py tools/make_datasets.py braid-depth   --out ../disk-images --widths 2 3 4
    py tools/make_datasets.py hilgert26     --out ../disk-images

Add --dry-run to any family to list what would be written, with no I/O.
"""
from __future__ import annotations

import argparse
import random
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE / "datasets"))

from datasets._common import (FILLER_POOL_EXTS, load_filler_pool,  # noqa: E402
                              verify_lockfile, write_hilgert_info,
                              write_lockfile)
from datasets.families import FAMILIES, SUBDIRS  # noqa: E402
from gen_scenarios import Builder, default_sources, parse_size  # noqa: E402

LOCKFILE = HERE.parent / "DATASETS.lock.json"
DEFAULT_BLOCKS = (512, 4096)


def build_family(family: str, items, outroot: Path, sources, size: int,
                 base_seed: int, filler: str, filler_pool, dry_run: bool):
    outdir = outroot / SUBDIRS[family]
    if not dry_run:
        outdir.mkdir(parents=True, exist_ok=True)

    count = 0
    for stem, fn, kwargs, meta, block in items:
        path = outdir / f"{stem}.dd"
        if dry_run:
            print(f"  would write {path.relative_to(outroot)}")
            count += 1
            continue

        # Per-image seed derived from (base_seed, stem): changing one image's
        # parameters never perturbs any other image in the corpus.
        rng = random.Random(f"{base_seed}/{stem}")
        meta = dict(meta)
        src_idx = meta.pop("src_idx", None)
        this_filler = meta.get("filler", filler)
        b = Builder(size, block, rng, this_filler,
                    filler_pool if this_filler == "realfile" else None)

        # A pinned src_idx holds the source image fixed across the family's
        # swept axis; otherwise rotate deterministically for corpus variety.
        rot = src_idx % len(sources) if src_idx is not None \
            else rng.randrange(len(sources))
        srcs = sources[rot:] + sources[:rot]
        fn(b, srcs, **kwargs)
        b.finish(path, {"seed": base_seed, "filler": this_filler, **meta})
        count += 1

    if not dry_run and count:
        n = write_hilgert_info(outdir)
        print(f"  info.json (Hilgert schema): {n} entries")
    return count


def resolve_sources(args) -> list[Path]:
    if args.sources:
        srcs = [Path(s) for s in args.sources]
    else:
        srcs = default_sources()
    missing = [s for s in srcs if not s.is_file()]
    if missing:
        raise SystemExit("missing source PNG(s):\n  "
                         + "\n  ".join(str(m) for m in missing))
    return srcs


def resolve_filler_pool(args):
    if args.filler != "realfile" and args.cmd not in ("filler-matrix", "all"):
        return None
    if not args.filler_src:
        return None
    root = Path(args.filler_src)
    paths = [p for p in sorted(root.rglob("*"))
             if p.suffix.lower() in FILLER_POOL_EXTS]
    return load_filler_pool(paths)


def cmd_verify(args) -> int:
    outroot = Path(args.out)
    checked, bad = verify_lockfile(outroot, LOCKFILE)
    if bad:
        print(f"FAIL  {len(bad)}/{checked} images differ from the lockfile:")
        for line in bad[:40]:
            print(f"  {line}")
        if len(bad) > 40:
            print(f"  ... and {len(bad) - 40} more")
        return 1
    print(f"OK    {checked} images match DATASETS.lock.json bit-for-bit")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(
        prog="make_datasets.py",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=[*FAMILIES, "all", "verify"])
    ap.add_argument("--out", default="../disk-images",
                    help="root output directory (default: ../disk-images)")
    ap.add_argument("--size", default="64M", help="image size (default 64M)")
    ap.add_argument("--seed", type=int, default=42, help="base RNG seed")
    ap.add_argument("--blocks", type=int, nargs="+", default=list(DEFAULT_BLOCKS),
                    help="block sizes (default: 512 4096)")
    ap.add_argument("--sources", nargs="*", default=None,
                    help="source PNGs (default: Hilgert's tests/data/images)")
    ap.add_argument("--filler", choices=("random", "zero", "realfile"),
                    default="random")
    ap.add_argument("--filler-src", default=None,
                    help="directory of JPEG/PDF/ZIP files for realfile filler")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--no-lock", action="store_true",
                    help="do not write DATASETS.lock.json (use for scratch "
                         "builds outside the canonical --out directory, which "
                         "would otherwise overwrite the committed lockfile)")
    # family axes
    ap.add_argument("--depths", type=int, nargs="+", default=[2, 3, 4, 5])
    ap.add_argument("--seeds", type=int, nargs="+", default=[0, 1, 2, 3, 4])
    ap.add_argument("--gaps", type=int, nargs="+",
                    default=[1, 5, 10, 20, 50, 100])
    ap.add_argument("--widths", type=int, nargs="+", default=[2, 3, 4])
    args = ap.parse_args()

    if args.cmd == "verify":
        return cmd_verify(args)

    outroot = Path(args.out)
    sources = resolve_sources(args)
    size = parse_size(args.size)
    filler_pool = resolve_filler_pool(args)

    fillers = ["random", "zero"] + (["realfile"] if filler_pool else [])
    axes = {
        "frag-depth":    lambda: FAMILIES["frag-depth"](args.depths, args.blocks),
        "seed-battery":  lambda: FAMILIES["seed-battery"](args.seeds, args.blocks),
        "miss-sweep":    lambda: FAMILIES["miss-sweep"](args.gaps, args.blocks),
        "filler-matrix": lambda: FAMILIES["filler-matrix"](fillers, args.blocks),
        "braid-depth":   lambda: FAMILIES["braid-depth"](args.widths, args.blocks),
        "hilgert26":     lambda: FAMILIES["hilgert26"](),
    }
    todo = list(axes) if args.cmd == "all" else [args.cmd]

    if args.cmd in ("all", "filler-matrix") and not filler_pool:
        print("note: --filler-src not given; skipping the realfile filler "
              "variant (random + zero still generated)\n")

    total = 0
    for fam in todo:
        print(f"[{fam}] -> {outroot / SUBDIRS[fam]}")
        total += build_family(fam, axes[fam](), outroot, sources, size,
                              args.seed, args.filler, filler_pool,
                              args.dry_run)
        print()

    if args.dry_run:
        print(f"dry run: {total} image(s) would be generated")
        return 0

    if args.no_lock:
        print(f"generated {total} image(s); lockfile not written (--no-lock)")
        return 0

    n = write_lockfile(outroot, LOCKFILE)
    print(f"generated {total} image(s); lockfile records {n} "
          f"-> {LOCKFILE.name}")
    print("reviewers: `py tools/make_datasets.py verify` to confirm a "
          "bit-identical rebuild")
    return 0


if __name__ == "__main__":
    sys.exit(main())
