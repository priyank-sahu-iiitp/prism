"""Shared helpers for the dataset families driven by tools/make_datasets.py.

Two things live here that the scenario generators themselves do not provide:

1. `hilgert_manifest` — re-expresses our rich manifest in the schema used by
   Hilgert et al.'s published `info.json` (fkie-cad/png-carving,
   tests/data/pngs/info.json), so their tooling and ours consume the same
   ground truth. Their schema names an image
   `<png>_fragmented_at_block<N>_with_<K>_blocks[_reversed]` and records
   half-open byte ranges as the string "[start, end)".

2. `lockfile` — every image is generated from a seeded RNG, so a reviewer who
   re-runs the generator must obtain byte-identical images. We record the
   SHA-256 of every .dd in DATASETS.lock.json; `make_datasets.py verify`
   re-hashes and diffs. This is what makes the corpus reproducible rather
   than merely re-generatable.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

# Other-file-type filler: forensically the realistic case (a deleted PNG's
# gaps hold fragments of other files, not random bytes). We build the pool
# from real non-PNG binaries so the chunk-signature scan sees plausible noise.
FILLER_POOL_EXTS = (".jpg", ".jpeg", ".pdf", ".zip", ".gz")


def load_filler_pool(paths: list[Path], min_bytes: int = 1 << 20) -> bytes:
    """Concatenate non-PNG binaries into a filler pool of >= min_bytes."""
    pool = bytearray()
    for p in paths:
        if p.is_file():
            pool += p.read_bytes()
        if len(pool) >= min_bytes:
            break
    if not pool:
        raise SystemExit(
            "realfile filler: no source binaries found. Pass --filler-src "
            "pointing at a directory of JPEG/PDF/ZIP files.")
    while len(pool) < min_bytes:
        pool += bytes(pool)
    return bytes(pool)


def _rng(lo: int, hi: int) -> str:
    """Hilgert's half-open range notation."""
    return f"[{lo}, {hi})"


def hilgert_manifest(manifest: dict) -> dict:
    """Map one of our manifests onto Hilgert's info.json schema.

    Our manifest records, per file, `fragments` as [image_off, length,
    file_off] triples. Hilgert names fragments in *file* order (fragment 1,
    fragment 2, ...) and reports their *image* byte ranges, marking a scenario
    "_reversed" when the on-image order of those fragments is not ascending.
    Filler between the first and last fragment is their "non png bytes".
    """
    block = manifest["block"]
    out: dict[str, dict] = {}

    for f in manifest["files"]:
        frags = sorted(f["fragments"], key=lambda fr: fr[2])  # file order
        if not frags:
            continue
        image_offs = [fr[0] for fr in frags]
        reversed_order = image_offs != sorted(image_offs)

        span_lo = min(image_offs)
        span_hi = max(fr[0] + fr[1] for fr in frags)
        covered = sum(fr[1] for fr in frags)
        external_bytes = (span_hi - span_lo) - covered

        stem = Path(f["source"]).stem
        first_cut_block = frags[0][1] // block if len(frags) > 1 else 0
        name = (f"{stem}_fragmented_at_block{first_cut_block}"
                f"_with_{external_bytes // block}_blocks"
                f"{'_reversed' if reversed_order else ''}")

        entry = {
            "name": name,
            "block size": block,
            "number of external blocks": external_bytes // block,
            "number of external bytes": external_bytes,
            "non png bytes": _rng(frags[0][0] + frags[0][1], frags[1][0])
                             if len(frags) > 1 else _rng(0, 0),
        }
        for i, fr in enumerate(frags, start=1):
            entry[f"fragment {i}"] = _rng(fr[0], fr[0] + fr[1])
        if f["missing"]:
            entry["missing file ranges"] = [_rng(a, a + n)
                                            for a, n in f["missing"]]
        out[name] = entry

    return out


def write_hilgert_info(outdir: Path) -> int:
    """Aggregate every *.dd.json in outdir into one Hilgert-schema info.json."""
    info: dict[str, dict] = {}
    for mf in sorted(outdir.glob("*.dd.json")):
        info.update(hilgert_manifest(json.loads(mf.read_text())))
    if info:
        (outdir / "info.json").write_text(json.dumps(info, indent=4))
    return len(info)


def sha256_file(path: Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for blk in iter(lambda: fh.read(chunk), b""):
            h.update(blk)
    return h.hexdigest()


def write_lockfile(root: Path, lock_path: Path) -> int:
    """Record SHA-256 of every generated .dd under root."""
    entries = {
        str(p.relative_to(root)).replace("\\", "/"): sha256_file(p)
        for p in sorted(root.rglob("*.dd"))
    }
    lock_path.write_text(json.dumps(entries, indent=2, sort_keys=True))
    return len(entries)


def verify_lockfile(root: Path, lock_path: Path) -> tuple[int, list[str]]:
    """Re-hash and diff against the lockfile. Returns (checked, mismatches)."""
    if not lock_path.exists():
        raise SystemExit(f"no lockfile at {lock_path} — run `make_datasets.py "
                         f"all` first to create it")
    expected = json.loads(lock_path.read_text())
    bad: list[str] = []
    for rel, want in expected.items():
        p = root / rel
        if not p.exists():
            bad.append(f"MISSING  {rel}")
        elif sha256_file(p) != want:
            bad.append(f"MISMATCH {rel}")
    return len(expected), bad
