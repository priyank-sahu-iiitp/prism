# Datasets

Three corpora back the results in the accompanying paper, plus a set of
supporting families that isolate single variables. None of the disk images are
committed: this repository ships generators and content-hash lockfiles so a
rebuild can be proved identical.

| Corpus | Disks | Paper section | How to obtain |
|---|---:|---|---|
| Reference dataset | 1300 | 4.3, 4.4 | from its own published archive, used unchanged |
| Extension corpus | 450 | 4.4 | regenerate here, verify against `EXTENSION.lock.json` |
| Real-image corpus | 471 | 4.4 | not redistributed — see below |

## 1. Reference dataset

Published by Hilgert et al. (`fkie-cad/png-carving`) as a fixed set of
binaries. Used unchanged and in full: 26 scenarios at 50 instances, 1300 disk
images holding 2000 ground-truth files. Download it from their archive; nothing
in this repository modifies it.

## 2. Extension corpus

Nine scenarios — three arrangements at each of four, five and six fragments,
50 instances each — built from the reference dataset's own 73 source PNGs, its
512-byte cluster alignment, and its ground-truth schema.

```bash
# regenerate (needs the reference dataset's png-source-files/)
py tools/gen_hilgert_ext.py --sources <reference-dataset>/png-source-files                             --out ../Hilgert_Extended

# prove the rebuild matches ours, bit for bit
py tools/lock_hilgert_ext.py --verify --corpus ../Hilgert_Extended                              --lock EXTENSION.lock.json
```

A clean run prints:

```
sources: 73 match
rebuilt 450/450 bit-identical (0 image mismatches, 0 ground-truth mismatches, 0 not in lockfile)
```

`EXTENSION.lock.json` records the generator, seed, per-scenario count, fragment
counts and cluster size alongside a SHA-256 for every image and ground-truth
file, so the lockfile is self-describing: it states the parameters it was built
under rather than relying on the command above being typed correctly.

## 3. Real-image corpus

500 real PNGs from five sources; 471 span at least five 512-byte clusters and
decode, and were admitted. The 471 files hold 465 distinct images: six images
appear twice under different names (five in GovDocs1, one from PNGwing).
Per-image verdicts for five carvers are in `results/real_corpus_per_image.csv`
(see `ERRATA.md`).

The images are not redistributed here.

| Source (folder) | Admitted (distinct) | How it can be obtained |
|---|---:|---|
| GovDocs1 (`GOvDocx`) | 196 (191) | Digital Corpora GovDocs1, by file number; SHA-1 matches the GovDocs1 database |
| Wikimedia Commons thumbnails (`WIKIMEDIA`) | 97 (97) | 120-pixel thumbnails made by Wikimedia with ImageMagick; today's thumbnails have the same or nearly the same pixels but different bytes |
| libpng.org (30) and PngSuite (1) samples (`magick`) | 31 (31) | byte-identical to the copies on libpng.org and PngSuite |
| PNGwing (`Flickercc`) | 47 (46) | pngwing.com, matched by page and file name; 42 of the 45 pages found allow non-commercial use only, so these are not redistributed |
| macOS screen captures (`100 PNG SS`) | 100 (100) | **not released** |

The 100 macOS screen captures were taken by the first author during ordinary
study and work, not for this test. They are Real and Restricted data in the
sense of Garfinkel et al. (2009) and are not released because they may contain
private information. Their file names are replaced by image numbers.

---

# Supporting datasets

The families below sweep a single variable each and back the ablation and
recovery-rate claims. They are generated, not shipped.

## Quickstart

```bash
pip install -e .

# regenerate the whole corpus (~210 images, ~13 GB, 512 B and 4 KiB blocks)
py tools/make_datasets.py all --out ../disk-images

# prove the rebuild is bit-identical to ours
py tools/make_datasets.py verify --out ../disk-images
```

`verify` exits non-zero and names every file that differs. A clean run prints:

```
OK    210 images match DATASETS.lock.json bit-for-bit
```

Preview any family without touching the disk:

```bash
py tools/make_datasets.py all --out ../disk-images --dry-run
```

---

## Families

Each family isolates one axis. Output lands in its own subdirectory.

| Family | Subdirectory | Images | Axis swept | Supports |
|---|---|---:|---|---|
| `frag-depth` | `frag-scaling/` | 8 | fragments 2→5 | runtime vs fragment count (tractability) |
| `seed-battery` | `battery-5seeds/` | 100 | 5 seeds × 10 scenarios | Wilson 95 % CI on recovery rates |
| `miss-sweep` | `miss-gap-sweep/` | 12 | gap 1→100 blocks | E3 recovery-rate decay curve |
| `filler-matrix` | `filler-variation/` | 60 | random / zero / realfile | E1 adaptive-budget claim |
| `braid-depth` | `braid-scaling/` | 6 | 2→4 interleaved PNGs | practical limit of BRAID |
| `hilgert26` | `hilgert-26/` | 26 | their published cuts | apples-to-apples comparison |

Individually:

```bash
py tools/make_datasets.py frag-depth    --out ../disk-images --depths 2 3 4 5
py tools/make_datasets.py seed-battery  --out ../disk-images --seeds 0 1 2 3 4
py tools/make_datasets.py miss-sweep    --out ../disk-images --gaps 1 5 10 20 50 100
py tools/make_datasets.py braid-depth   --out ../disk-images --widths 2 3 4
py tools/make_datasets.py hilgert26     --out ../disk-images
py tools/make_datasets.py filler-matrix --out ../disk-images --filler-src /path/to/binaries
```

Common flags: `--size 64M`, `--blocks 512 4096`, `--seed 42`, `--sources a.png b.png`.

### Controlled sources

Families that sweep a single axis (`frag-depth`, `miss-sweep`, `braid-depth`,
`hilgert26`) **pin the source PNG**, so fragment count / gap size / braid width
is the only variable. Families that sample across scenarios (`seed-battery`,
`filler-matrix`) rotate sources deterministically for corpus variety. Without
the pin, a runtime-vs-depth curve would confound fragment count with file size.

### `realfile` filler

`filler-matrix` generates `random` and `zero` filler unconditionally. The
forensically realistic third variant — gaps holding fragments of *other* files —
needs a pool of non-PNG binaries:

```bash
py tools/make_datasets.py filler-matrix --out ../disk-images --filler-src ~/corpora/mixed
```

Any directory containing `.jpg .jpeg .pdf .zip .gz` works. Without
`--filler-src` the family still builds, and prints a note that the `realfile`
variant was skipped.

---

## Ground truth

Two manifests accompany every image.

**`<image>.dd.json` — ours.** Per source file: byte SHA-256, render hash
(RGBA SHA-256 + dimensions), the fragment map as `[image_offset, length,
file_offset]` triples, and the removed ranges for MISS scenarios (a removed
piece is absent from the disk; the next piece follows directly). The render
hash is what grades PARTIAL recoveries: a re-encoded PNG is pixel-identical but
byte-different, so a byte hash alone would score it as a miss.

**`info.json` — Hilgert schema.** Each family also emits an aggregate manifest
in the exact schema of `fkie-cad/png-carving`'s
`tests/data/pngs/info.json`, keyed by their naming convention:

```
<png>_fragmented_at_block<N>_with_<K>_blocks[_reversed]
```

with half-open byte ranges written `"[start, end)"`. Their tooling and ours
therefore consume the same ground truth, and their published scenarios can be
scored by our harness without translation.

---

## Running the evaluation

```bash
# carve + score one family
py tools/run_battery.py ../disk-images/frag-scaling --validator stream

# baseline-parity mode (reproduces Hilgert's algorithm exactly)
py tools/run_battery.py ../disk-images/frag-scaling --validator crc --max-runs 3
```

`run_battery.py` writes `scores/<image>.json` per scenario with precision,
recall, F1, per-file partial recovery rates, and wall time.

---

## Storage

The full corpus is roughly 13 GB of disk images plus 10–15 GB of carved output.
`*.dd`, `*.img` and `carved_*/` are gitignored — never commit them. Only the
generator, the manifests' schema, and the lockfiles (`EXTENSION.lock.json`,
`DATASETS.lock.json`) belong in the repo.

Generate a subset while iterating:

```bash
py tools/make_datasets.py frag-depth --out ../disk-images --size 8M --blocks 512
```
