"""Lockfile for the k=4/5/6 extension corpus.

The extension is distributed as a generator rather than as 6.4 GB of images,
so "regenerable" has to be checkable rather than asserted. This writes a
SHA-256 for every generated image and every ground-truth file, and verifies a
rebuild against it.

Verification rebuilds each image in memory from the source PNGs and the seed
and hashes the bytes, so it needs no scratch space and never writes to the
corpus it is checking.

    py tools/lock_hilgert_ext.py --write   --corpus <dir> --out <lock.json>
    py tools/lock_hilgert_ext.py --verify  --corpus <dir> --lock <lock.json>
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import gen_hilgert_ext as gen                                    # noqa: E402


def sha(b) -> str:
    # Ground truth is rebuilt as str and compared against bytes on disk. The
    # generator wrote it with Path.write_text, whose default encoding is the
    # locale's; every name in the corpus is ASCII, so utf-8 reproduces those
    # bytes exactly. A non-ASCII source name would break that assumption and
    # show up here as a mismatch rather than passing silently.
    if isinstance(b, str):
        b = b.encode("utf-8")
    return hashlib.sha256(b).hexdigest()


def iter_expected(sources, per_scenario, seed, ks):
    """Reproduce the generator's emission order exactly."""
    for k in ks:
        for arr in gen.ARRANGEMENTS[k]:
            order = [ord(c) - ord("a") for c in arr.split("_")]
            scen = f"{k}_frags_non_sequential_{arr}"
            rng = random.Random(f"{seed}:{scen}")
            n = 0
            for i in range(per_scenario):
                src = sources[i % len(sources)]
                blob = src.read_bytes()
                img, frags = gen.build(blob, order, rng)
                if img is None:
                    continue
                gt = json.dumps({"files": [{
                    "name": f"data/pngs/{src.name}",
                    "hash": sha(blob),
                    "fragments": frags}]}, indent=2)
                yield scen, n, img, gt
                n += 1


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--corpus", default="Hilgert_Extended")
    ap.add_argument("--sources", default=None,
                    help="defaults to <corpus>/png-source-files/png-source-files")
    ap.add_argument("--out", default=None)
    ap.add_argument("--lock", default=None)
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--verify", action="store_true")
    ap.add_argument("--per-scenario", type=int, default=50)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--ks", type=int, nargs="+", default=[4, 5, 6])
    args = ap.parse_args()

    corpus = Path(args.corpus)
    src_dir = Path(args.sources) if args.sources else (
        corpus / "png-source-files" / "png-source-files")
    sources = sorted(p for p in src_dir.glob("*.png"))
    if not sources:
        print(f"no sources under {src_dir}"); return 1

    if args.write:
        entries = {}
        for gt_path in sorted(corpus.glob("ground-truth/ground-truth/*/*.img.json")):
            scen = gt_path.parent.name
            stem = gt_path.name[:-5]
            img_path = corpus / "scenarios" / "scenarios" / scen / stem
            entries[f"{scen}/{stem}"] = {
                "image_sha256": sha(img_path.read_bytes()),
                "image_bytes": img_path.stat().st_size,
                "ground_truth_sha256": sha(gt_path.read_bytes()),
            }
        lock = {
            "corpus": "Hilgert_Extended",
            "generator": "tools/gen_hilgert_ext.py",
            "seed": args.seed,
            "per_scenario": args.per_scenario,
            "ks": args.ks,
            "cluster_bytes": gen.CLUSTER,
            "source_count": len(sources),
            "source_sha256": {p.name: sha(p.read_bytes()) for p in sources},
            "files": entries,
        }
        out = Path(args.out or "Hilgert_Extended.lock.json")
        out.write_text(json.dumps(lock, indent=2))
        print(f"wrote {out}: {len(entries)} images, {len(sources)} sources")
        return 0

    if args.verify:
        lock = json.loads(Path(args.lock or "Hilgert_Extended.lock.json").read_text())

        bad_src = [n for n, h in lock["source_sha256"].items()
                   if sha((src_dir / n).read_bytes()) != h]
        if bad_src:
            print(f"FAIL: {len(bad_src)} source PNGs differ from the lockfile")
            for n in bad_src[:5]:
                print("   ", n)
            return 1
        print(f"sources: {len(lock['source_sha256'])} match")

        ok = img_bad = gt_bad = missing = 0
        for scen, n, img, gt in iter_expected(sources, lock["per_scenario"],
                                              lock["seed"], lock["ks"]):
            key = f"{scen}/{n}.img"
            rec = lock["files"].get(key)
            if rec is None:
                missing += 1
                continue
            good = True
            if sha(img) != rec["image_sha256"]:
                img_bad += 1; good = False
                print(f"  MISMATCH image {key}")
            if sha(gt) != rec["ground_truth_sha256"]:
                gt_bad += 1; good = False
                print(f"  MISMATCH ground truth {key}")
            ok += good

        total = len(lock["files"])
        print(f"rebuilt {ok}/{total} bit-identical "
              f"({img_bad} image mismatches, {gt_bad} ground-truth mismatches, "
              f"{missing} not in lockfile)")
        return 0 if (ok == total and not missing) else 1

    print("pass --write or --verify")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
