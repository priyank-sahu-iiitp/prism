# Errata (17 December 2026)

This archive is the code of commit 0684cea with the corrections below. The
carver (`pngcarver/`) and the grader are unchanged. Dated records
(`GRADING-RULE-2026-12-15*.md`, `FREEZE-CHECKLIST.md`, `HELD-OUT.md`,
`deposit/`, the `*.lock.json` files and `results/*.json`) are kept as they
were written; where they are wrong, the correction is stated here.

## Corrected in this archive

1. **Time limits.** `tools/make_aux_tables.py` said the 300 s limit applied
   "to PRISM only" and that the archived baseline runs had "no limit". In the
   December runs every carver had 300 s per disk. The archived runs logged
   120 s per image and tool (300 s on the cluster-size set), and the July run
   on the in-order real PNGs records no limit.
2. **Sources of the real PNGs.** `DATASETS.md` and `tools/make_tables.py`
   called 47 files "Commons archival photographs". They come from the PNGwing
   website (folder `Flickercc`). The "PNG test suite" files are 30 libpng.org
   samples and 1 PngSuite image. 471 files were admitted, not 472, and they
   hold 465 distinct images.
3. **Screen captures.** `DATASETS.md` described the 100 macOS screen captures
   as "captures of third-party video content ... measured under fair use".
   That is wrong. They were taken by the first author during ordinary study
   and work, not for this test, and are not released because they may contain
   private information.
4. **`results/real_corpus_per_image.csv`.** The earlier file described a
   "re-sourced" corpus of 472 images that cannot be found, with counts that
   differ from the records (for example 429 complete and 17 wrong outputs for
   Hilgert et al., against 431 and 15 in the record), and its README said these
   were the figures reported in the paper. It is replaced by the record of the
   run of 20 July 2026 on the 471 in-order real PNGs, with the screen-capture
   file names replaced by image numbers and the local disk-image paths removed.
5. **Missing, not overwritten.** On every test disk a missing piece is absent
   and the next piece follows directly; no other data stands in its place.
   `DATASETS.md` and `tools/posthoc/README.md` now say "missing" or "removed".
   The scenario names (`*_missing_*`) and the labels inside the tools, which
   still say "overwritten" in places, are unchanged.
6. **Personal paths.** Ten scripts in `tools/` wrote their output to a folder
   under the first author's user directory. They now default to
   `../paper-journal/`.
7. **Chunk-count set.** The paper calls the held-out set with 1 to 200 data
   chunks the chunk-count set; its file in the record and in the tools is named
   `blockcount`.

## Not corrected, stated here

- `GRADING-RULE-2026-12-15.md` line 14 and `tools/posthoc/README.md` call the
  piece-missing sets "overwritten"; see item 5.
- `HELD-OUT.md` describes a planted nps-2009 corpus. It was never built.
- `tools/make_tables.py` line 758 computes an interval over 471 files with the
  old count 472. That tool made the tables of an earlier draft; the paper does
  not use it.
- `pngcarver/carve.py` comments call removed pieces "overwritten". The carver
  is not changed.

## Corrected on 18 December 2026

8. **Carver.** The 13 files in `pngcarver/` are taken byte for byte from the
   campaign tree `93caee1` (tags `campaign-freeze-2026-12-12.6` and
   `campaign-freeze-2026-12-13.1`). The earlier archives held the same code
   with other line endings.
9. **Pre-registration files.** `deposit/DEPOSIT.md`, `FREEZE-CHECKLIST.md`,
   `HELD-OUT.md`, `MANIFEST.sha256` and `PREREGISTRATION.md` in the earlier
   archives were versions rebuilt after the pre-registration was published.
   They are replaced by the published versions (10.5281/zenodo.25119339),
   which are also the versions in the campaign tag.
10. **`TOOLS.lock.json`.** It gave Python 3.13.15, the `python.exe` on the
    path when the lock was written. The main runs used Python 3.14.2, as every
    run record states. The lock now gives 3.14.2 and Pillow 12.3.0, the
    version installed in that Python; the run records do not give the Pillow
    version. `deposit/TOOLS.lock.json` keeps the first record.
