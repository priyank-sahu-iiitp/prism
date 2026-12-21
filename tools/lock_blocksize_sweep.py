"""Write (and verify) a content-hash lockfile for the block-size sweep, so the
corpus can be redistributed as a seeded generator plus hashes rather than as
1.6 GB of binaries.

  write : py lock_blocksize_sweep.py --write
  verify: py lock_blocksize_sweep.py --verify
"""
import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(r"C:\synthpng-release\06-blocksize-sweep")
LOCK = ROOT / "BLOCKSIZE_SWEEP.lock.json"
SIZES = [512, 4096, 8192, 16384, 32768, 65536]


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for blk in iter(lambda: f.read(1 << 20), b""):
            h.update(blk)
    return h.hexdigest()


def collect():
    out = {}
    for c in SIZES:
        d = ROOT / ("cluster_%d" % c)
        entries = {}
        for img in sorted((d / "scenarios" / "scenarios").rglob("*.img")):
            key = "%s/%s" % (img.parent.name, img.name)
            entries[key] = {"bytes": img.stat().st_size, "sha256": sha256(img)}
        man = d / "manifest.csv"
        out["cluster_%d" % c] = {
            "images": entries,
            "manifest_sha256": sha256(man) if man.exists() else None,
        }
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--verify", action="store_true")
    a = ap.parse_args()
    if not (a.write or a.verify):
        ap.error("pass --write or --verify")

    data = collect()
    total = sum(len(v["images"]) for v in data.values())

    if a.write:
        LOCK.write_text(json.dumps(
            {"generator": "gen_blocksize_control.py",
             "seed": 42,
             "source_band_bytes": [524288, 8000000],
             "sources": 14,
             "per_scenario": 14,
             "cluster_sizes": SIZES,
             "total_images": total,
             "clusters": data}, indent=1), encoding="utf-8")
        print("wrote %s  (%d images)" % (LOCK.name, total))
        return 0

    if not LOCK.exists():
        print("no lockfile")
        return 1
    want = json.loads(LOCK.read_text())["clusters"]
    bad = missing = 0
    for ck, cv in want.items():
        have = data.get(ck, {}).get("images", {})
        for key, rec in cv["images"].items():
            got = have.get(key)
            if got is None:
                missing += 1
            elif got["sha256"] != rec["sha256"]:
                bad += 1
                print("MISMATCH %s/%s" % (ck, key))
    n = sum(len(v["images"]) for v in want.values())
    print("verified %d/%d bit-identical, %d mismatched, %d missing"
          % (n - bad - missing, n, bad, missing))
    return 1 if (bad or missing) else 0


if __name__ == "__main__":
    sys.exit(main())
