# PRISM: Provenance-Tracked Recovery of PNG Rows Beyond Missing Data

PRISM is a syntactical carver for PNG files in raw disk images. When one
piece of a PNG file is missing, existing carvers return at most the rows
before the gap. PRISM restarts decoding after the gap, places each recovered
row by the image size in the header, and tracks which decoded bytes depend
on the lost data. Every row that depends on lost data is left blank.

This repository holds the code used in the paper:

> P. K. Sahu, S. Anand, B. Singh and N. K. Bharadwaj. *PRISM:
> Provenance-Tracked Recovery of PNG Rows Beyond Missing Data.*

- Archived copy of this code, the records and the released test disks:
  <https://doi.org/10.5281/zenodo.25311401>
- Reference dataset of Hilgert et al. (2019), used in the tests:
  <https://doi.org/10.5281/zenodo.3368393>

The Python package is called `pngcarver`. Some files still use the project's
working name, SynthPNG.

## How it works

The steps follow Section 3 of the paper.

1. **Chunk walk.** From every PNG signature, PRISM follows each chunk's
   length field to the next chunk and checks its CRC-32. A file whose chunks
   all check through IEND is written as found.
2. **Search for the next piece.** When a chunk fails, PRISM searches the
   unused clusters for anchors, the type fields of the 18 chunk types
   registered in PNG 1.2, and tests candidate positions in three rounds.
   This step follows Hilgert et al. (2019).
3. **Decoding up to the damage.** PRISM decodes until the first error and
   keeps the whole rows decoded before it, the *head rows*.
4. **Restart after the gap.** PRISM gives the decoder 32 KiB of zero bytes
   in place of the lost output. It tries a stored DEFLATE block first, and
   otherwise every bit of every byte in up to 1 MiB of the data after the
   gap. A starting point is accepted only if it passes four tests.
5. **Placing the rows.** The restarted output is the end of the image, so
   PRISM places it by subtracting its length from the size the header
   declares.
6. **Provenance tracking (the new step).** PRISM decodes the restarted
   stream again with its own decoder, which marks every byte that comes from
   the window of zeros. It carries these marks through the PNG row filters.
   A row is withheld if any of its bytes is marked, or if its filter reads a
   withheld row above it.
7. **Output.** PRISM writes a new PNG file: the head rows, blank rows for
   rows that were lost or withheld, and every clean row at its position.

| File | Role |
|---|---|
| `pngcarver/scan.py` | One pass over the disk image that indexes PNG signatures and chunk types |
| `pngcarver/chunks.py` | Chunk types, ordering rules and header parsing |
| `pngcarver/jump.py` | Chunk walk with CRC-32 checks (step 1) |
| `pngcarver/anchors.py`, `generators.py`, `validate.py`, `crcmath.py` | Search for the next piece (step 2) |
| `pngcarver/resync.py` | Restart after the gap and placement (steps 4 and 5) |
| `pngcarver/taint.py` | Provenance tracking and the output rule (step 6) |
| `pngcarver/pngfilter.py` | PNG row filters |
| `pngcarver/carve.py` | Runs the steps in order and writes the outputs (steps 3 and 7) |

## Install

PRISM needs Python 3.10 or later. The runs in the paper used Python 3.14.2
on Windows 11. The carver uses only the Python standard library. The test
harness and the grading also need Pillow (12.3.0 in the paper).

```
py -m pip install -e .            # the carver only
py -m pip install -e ".[tools]"   # with Pillow, for the harness and grading
```

On Linux or macOS, use `python3` in place of `py`.

## Run

```
pngcarver DISK.img -o OUTDIR
py -m pngcarver DISK.img -o OUTDIR    # without installing
pngcarver.bat DISK.img -o OUTDIR      # Windows launcher, without installing
```

The settings of the main runs in the paper:

```
py -m pngcarver DISK.img -o OUTDIR -b 512 --budget 300 --mem-cap-mb 3000 --anchor-mode known --emission runs --max-runs 4
```

| Option | Default | Meaning |
|---|---|---|
| `-o`, `--outdir` | `carved_<image>` | Folder for the outputs |
| `-b`, `--blocksize` | 512 | Cluster size of the disk, in bytes |
| `--budget` | 300 | Time limit for the search, in seconds per disk (0: no limit) |
| `--mem-cap-mb` | 0 | Memory limit per run, in MiB (0: no limit) |
| `--anchor-mode` | `known` | `known`: only the 18 registered chunk types are anchors; `any`: also a chunk of another type whose CRC-32 checks |
| `--emission` | `runs` | Rows written after a restart. `runs`: every clean row (the output rule of the paper); `suffix`: only the last clean run; `legacy`: every decoded row |
| `--rounds` | 3 | Highest round of the search for the next piece (0 to 3) |
| `--max-runs` | 4 | Largest number of cluster runs tested inside one broken chunk |
| `--validator` | `stream` | `stream`: test candidates by decoding them; `crc`: test them by CRC-32 only |
| `--no-miss-recovery` | off | Do not restart after a gap |
| `--log FILE` | none | Write a JSON record of each decision |

## Reading the output

- A file whose chunks all check is written byte for byte as found.
- After a restart, PRISM writes a **new** PNG file, not the bytes found on
  the disk: a new header, one data chunk compressed again, and blank rows
  where rows were lost or withheld. Its hash matches no original file.
  Report it as a reconstruction.
- A blank row holds zero bytes. It shows as black, transparent or the first
  palette colour, so it can look like a real black row. The log (`--log`)
  lists the head rows, the first restarted row and every run of rows written.
- A recovered row is a lead, not proof. Confirm it from other evidence
  before relying on it.

## Limits

These are measured in the paper (Sections 5.5 and 6.2).

- On every test disk the missing piece is absent and the next piece follows
  directly. A gap that holds other data was not tested.
- PRISM looks for data after the gap only forward from the broken chunk's
  declared end. It restarted on none of the 45 reference files whose later
  piece lies earlier on the disk.
- The output rule records whether a byte came from the disk, not from which
  file. On one reference disk (disk 30), rows of a second photograph entered
  one output.
- The rule does not cover the head rows. The stage before the gap can
  continue past it while the data still decode; this wrote 449 wrong rows on
  the reference disks.
- PRISM does not restart in interlaced files, or in files whose header is
  lost.

## Other contents

| Path | What it holds |
|---|---|
| `tools/` | Test-disk builders, the test harness (`hilgert_dataset_eval.py`), the grading, and scripts for tables |
| `tools/posthoc/` | The grading by row and other analyses chosen after the experiment |
| `results/` | Per-output results of the main runs |
| `deposit/` | The pre-registration files as deposited, unchanged |
| `DATASETS.md`, `DATASETS.lock.json`, `HELD-OUT.md` | How the test sets were built, and their hashes |
| `GRADING-RULE-*.md` | The rule for the grading by row |
| `TOOLS.lock.json` | Tool versions used in the runs |
| `ERRATA.md` | Corrections made after the deposit |

The test disks are not in this repository. The released sets are in the
Zenodo record above. Real images and the disks built from them are not
released; see `DATASETS.md` and the paper's Data availability statement.

## Licence

MIT. See `LICENSE`. Images in the test disks keep their own licences.

## Contact

Priyank Kumar Sahu, Indian Institute of Information Technology, Pune:
priyankkumarsahu@iiitp.ac.in
