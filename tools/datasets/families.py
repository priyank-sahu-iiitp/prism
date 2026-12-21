"""The six dataset families, each a generator over (name, builder_fn) pairs.

Every family reuses the scenario primitives in tools/gen_scenarios.py — the
Builder places block-aligned fragments and records the ground-truth manifest;
the families here only decide *which* scenarios to instantiate and over which
axes (fragment depth, seed, gap size, filler, braid width).

Families and the paper claim each supports:

  frag_depth      runtime vs fragment count   -> the tractability figure
  seed_battery    5 seeds x 10 scenarios      -> Wilson 95% CI on recovery
  miss_sweep      gap size 1..100 blocks      -> E3 recovery-rate decay curve
  filler_matrix   random / zero / realfile    -> E1 adaptive-budget claim
  braid_depth     2..4 interleaved PNGs       -> practical limit of BRAID
  hilgert26       their published scenarios   -> apples-to-apples comparison
"""
from __future__ import annotations

import random
from pathlib import Path

from gen_scenarios import (SCENARIOS, Builder, gen_braid, gen_miss,
                           split_sequential)


# ---------------------------------------------------------------------- #
# frag-depth: one PNG cut into exactly k sequential fragments
# ---------------------------------------------------------------------- #

def gen_frag_depth(b: Builder, sources, k: int) -> None:
    """One file, exactly k sequential block-aligned fragments, filler gaps."""
    b.gap(b.rng.randint(2, 16))
    padded = b.add_file("f0", sources[0])
    split_sequential(b, "f0", padded, k=k)


# ---------------------------------------------------------------------- #
# miss-sweep: MISS-middle with an explicit gap width in blocks
# ---------------------------------------------------------------------- #

def gen_miss_gap(b: Builder, sources, gap_blocks: int) -> None:
    """MISS-middle where the overwritten span is exactly gap_blocks wide."""
    padded = b.add_file("f0", sources[0])
    nblocks = len(padded) // b.block
    if gap_blocks >= nblocks - 2:
        raise SystemExit(f"gap {gap_blocks} blocks >= file size {nblocks}")
    b.gap(4)
    gs = (nblocks // 2) * b.block
    ge = gs + gap_blocks * b.block
    b.place("f0", padded, 0, gs)
    b.place_overwritten("f0", gs, ge - gs)
    b.place("f0", padded, ge, len(padded) - ge)


# ---------------------------------------------------------------------- #
# family drivers: each yields (stem, fn, kwargs, meta, block)
#
# `meta["src_idx"]` PINS the source PNG. Families that sweep a single axis
# (fragment depth, gap size, braid width) must hold the source image fixed,
# otherwise file size varies with the axis and the resulting runtime /
# recovery curve is confounded. Families that sample across scenarios
# (seed battery, filler matrix) omit it and take a seeded random rotation
# so the corpus covers several images.
# ---------------------------------------------------------------------- #

def family_frag_depth(depths, blocks):
    for blk in blocks:
        for k in depths:
            yield (f"frag{k}_{blk}", gen_frag_depth, {"k": k},
                   {"family": "frag_depth", "fragments": k, "src_idx": 0}, blk)


def family_seed_battery(seeds, blocks):
    for blk in blocks:
        for seed in seeds:
            for name, (fn, kwargs) in SCENARIOS.items():
                yield (f"{name}_{blk}_s{seed}", fn, kwargs,
                       {"family": "seed_battery", "scenario": name,
                        "seed": seed}, blk)


def family_miss_sweep(gaps, blocks):
    for blk in blocks:
        for g in gaps:
            yield (f"miss_gap{g:03d}_{blk}", gen_miss_gap, {"gap_blocks": g},
                   {"family": "miss_sweep", "gap_blocks": g, "src_idx": 0}, blk)


def family_filler_matrix(fillers, blocks):
    # filler is applied by the Builder, not the scenario fn; carried in meta
    for blk in blocks:
        for filler in fillers:
            for name, (fn, kwargs) in SCENARIOS.items():
                yield (f"{name}_{blk}_{filler}", fn, kwargs,
                       {"family": "filler_matrix", "scenario": name,
                        "filler": filler}, blk)


def family_braid_depth(widths, blocks):
    for blk in blocks:
        for k in widths:
            yield (f"braid{k}_{blk}", gen_braid, {"k": k},
                   {"family": "braid_depth", "braid_width": k,
                    "src_idx": 0}, blk)


# ---------------------------------------------------------------------- #
# hilgert26: their published scenarios, regenerated with our Builder
# ---------------------------------------------------------------------- #
#
# Reconstructed from Hilgert et al. tests/data/pngs/info.json naming:
#   <png>_fragmented_at_block<N>_with_<K>_blocks[_reversed]
# A scenario is (cut_block, external_blocks, reversed) applied to one source.
# Their images are 512-block only; we hold block=512 to match exactly.

HILGERT_CUTS = [
    (0, 2, False), (1, 2, False), (3, 2, False), (3, 3, False),
    (3, 2, True), (3, 3, True), (5, 2, False), (5, 4, False),
    (7, 2, False), (7, 3, True), (9, 2, False), (9, 5, False),
    (11, 2, True),
]


def gen_hilgert_cut(b: Builder, sources, cut_block: int, external: int,
                    rev: bool) -> None:
    """Bifragment at `cut_block` with `external` filler blocks between the
    two fragments; `rev` stores the second fragment before the first.

    `cut_block == 0` reproduces their degenerate case (info.json records
    "fragment 1": "[0, 0)"): the file is contiguous but preceded by the
    external blocks. Their carver must still skip the leading filler.
    """
    padded = b.add_file("f0", sources[0])
    cut = cut_block * b.block
    if cut >= len(padded):
        raise SystemExit(f"cut block {cut_block} past end of "
                         f"{sources[0].name} ({len(padded) // b.block} blocks)")
    if cut == 0:
        b.gap(external)
        b.place("f0", padded, 0, len(padded))
    elif rev:
        b.place("f0", padded, cut, len(padded) - cut)
        b.gap(external)
        b.place("f0", padded, 0, cut)
    else:
        b.place("f0", padded, 0, cut)
        b.gap(external)
        b.place("f0", padded, cut, len(padded) - cut)


def family_hilgert26(sources_n: int = 2):
    """13 cuts x 2 source PNGs = 26 scenarios, matching their Table 1 count."""
    for si in range(sources_n):
        for cut, ext, rev in HILGERT_CUTS:
            tag = f"b{cut}_x{ext}" + ("_rev" if rev else "")
            yield (f"hilgert_s{si}_{tag}", gen_hilgert_cut,
                   {"cut_block": cut, "external": ext, "rev": rev},
                   {"family": "hilgert26", "cut_block": cut,
                    "external_blocks": ext, "reversed": rev,
                    "src_idx": si}, 512)


FAMILIES = {
    "frag-depth":     family_frag_depth,
    "seed-battery":   family_seed_battery,
    "miss-sweep":     family_miss_sweep,
    "filler-matrix":  family_filler_matrix,
    "braid-depth":    family_braid_depth,
    "hilgert26":      family_hilgert26,
}

SUBDIRS = {
    "frag-depth":     "frag-scaling",
    "seed-battery":   "battery-5seeds",
    "miss-sweep":     "miss-gap-sweep",
    "filler-matrix":  "filler-variation",
    "braid-depth":    "braid-scaling",
    "hilgert26":      "hilgert-26",
}
