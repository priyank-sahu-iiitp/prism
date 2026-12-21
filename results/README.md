# Results

Per-tool and per-image records backing the tables in the accompanying paper.
Every file here was produced by the harness in `../tools/`.

| File | Backs |
|---|---|
| `reference_dataset_5tool.json` | Table 2 — five tools on the reference dataset (26 scenarios, 1300 disk images, 2000 ground-truth files) |
| `extension_corpus_5tool.json` | Table 3 — the extension corpus (450 images, nine scenarios at four, five and six fragments) |
| `real_corpus_per_image.csv` | per-image verdicts of the five carvers on the 471 in-order real PNGs (run of 20 July 2026; see `../ERRATA.md`) |
| `per_output/reference_dataset_per_output.csv` | Table 2 — one row per carved output, 19 of the 26 reference scenarios |
| `per_output/extension_corpus_per_output.csv` | Table 3 — one row per carved output, all 9 extension scenarios |

## Reproducing the table numbers

`reference_dataset_5tool.json` and `extension_corpus_5tool.json` carry a
`totals` object per tool (`complete`, `partial`, `fp`, `truths`) and a
`per_scenario` breakdown. Table 2 and Table 3 are those totals directly.

`real_corpus_per_image.csv` has one row per image and a verdict column per
tool, with values `COMPLETE`, `PARTIAL`, `FP`, or `NONE`. Table 5 is the
column-wise count of each verdict; Table 6 is the same grouped by `source`.

```python
import csv, collections
rows = list(csv.DictReader(open("real_corpus_per_image.csv", newline="", encoding="utf-8")))
for tool in ("synthpng", "hilgert", "foremost", "scalpel", "photorec"):
    complete = sum(1 for r in rows if r[tool] == "COMPLETE")
    print(tool, complete, f"{100 * complete / len(rows):.1f}%")
```

## Per-output records

`per_output/` holds one row per file a tool wrote:

| Column | Meaning |
|---|---|
| `scenario`, `instance` | which disk image |
| `tool` | which carver wrote the file |
| `output` | the carved file's name |
| `bytes`, `sha256` | size and hash of the carved file |
| `verdict` | `COMPLETE`, `PARTIAL` or `FP` under the grading rule of Section 5.3 |
| `duplicate` | whether the output repeats another output's content |
| `matched` | the ground-truth file it matched, if any |
| `row_fraction` | scanline recovery rate: fraction of rows recovered pixel-exactly |

Coverage is not complete. The extension file covers all nine scenarios. The
reference file covers 19 of the 26 scenarios; these seven report per-scenario
totals only, in `reference_dataset_5tool.json`:

- `2_files_intertwined`
- `2_frags_1st_missing_end_2nd_non_sequential`
- `2_frags_1st_missing_end_with_filler`
- `2_frags_2nd_missing_start_in_between_1st`
- `2_frags_missing_end`
- `2_frags_non_sequential`
- `2_frags_with_filler`

Where a scenario was carved in more than one run, the record from the final run
is kept. For every covered scenario the `COMPLETE` and `PARTIAL` counts in these
files equal the per-scenario totals in the JSON files.

## Notes on this data

The `source_png` column names the originating image. For the macOS screen
captures the original file names are replaced by the image id; the other four
sources keep their upstream file names.

This file replaces an earlier one that described a re-sourced corpus which
cannot be found and whose counts differ from the paper's; see `../ERRATA.md`.
The paper's figures for PRISM on this set come from the December campaign run
(441 complete, 4 partly recovered, 1 wrong output); this file gives the July
run, which is the source of the other carvers' figures.

Corpora themselves are not in this repository. The reference dataset is used
unchanged from its own published archive; the extension corpus is distributed
as a seeded generator with a lockfile of content hashes (`../DATASETS.md`,
`../DATASETS.lock.json`) rather than as binaries.
