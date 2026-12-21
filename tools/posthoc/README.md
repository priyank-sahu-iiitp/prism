# Post-hoc analysis, December 2026

Nothing here carves. Every script reads saved outputs and the frozen records
and writes a JSON file; `J:` is read only and the results go to
`I:/synthpng-outputs-550/`. They are kept in the repository because the
numbers in sections 5 to 7 of the paper come from them and from nowhere else.

Run them with `py -I` (they import no project module except `regrade.py`,
which the others load by path).

## The grader

| script | what it does |
|---|---|
| `regrade.py` | the row-exact grader. Implements `GRADING-RULE-2026-12-15.md` as amended by AMENDMENT-1 (commit 531df7d). A row counts as correct when its reconstructed scanline is byte-identical to the same row index of the original. Rows written as blanks are all-zero segments and are counted neither way. |
| `regrade_chunkcount.py` | the same grading for the block-count family, whose re-encoded variants were not kept. The boundary row is computed from the surviving head on the disk, which is a byte-exact prefix of the variant. Written and smoke-tested; the full pass has not been run. |

Known limitation, recorded and not worked around: `regrade.py` raises
`ValueError` on a ground-truth entry whose `position` is the empty string.
The Hilgert ground truth writes that for a file stored in one fragment — 100
entries, all in `non_fragmented` and `with_png_in_between`, both outside the
11 piece-missing scenarios. See
`I:/synthpng-outputs-550/FAILURE-2026-12-15-regrade-2b-scalpel3.txt`.

## What produced which number

| script | result |
|---|---|
| `zones.py`, `zones_real.py` | every wrong row split into four zones: the top part, its last row, inside the gap, after the gap. Reference 449 = 21/0/428/0, Hilgert 176 = 17/0/159/0, real set 240 = 0/0/209/31. |
| `afterg.py` | the wrong rows after the gap, and two grader checks: the surviving head on the disk is byte-identical to the original's prefix, and the boundary row recomputed from the disk agrees with the stored reference. No disagreement in any file. |
| `pattern.py` | the wrong rows of a file form one contiguous run beginning at the first row the head could not produce. True for 229 of 229 PRISM files and 79 of 79 Hilgert files. |
| `denom13.py` | the denominator for the recovery claim: of 778 gradeable reference files, 91 have a middle piece gone with data surviving after it (46 ordered, 45 shuffled). |
| `funnel140.py` | the five groups of `tab:funnel` over the 140 chunk-count disks with the middle piece missing (named `blockcount` in the record). |
| `disk30.py`, `attrib.py`, `multisrc_reorder.py` | the cross-file contamination on `2_frags_1st_missing_end_2nd_missing_start_with_filler/30`, and the sweep for any other output crediting more than one source. One case in 1,300 reference disks. |
| `verify_2b.py` | sha256 of the copied scalpel and scalpel3 outputs against the campaign CSVs. 450/450, 651/651, 655/655. |

## amended-2026-12-15/

Copies of three frozen held-out scripts with the amendment that uncovered the
70 accepted restarts. The originals under
`J:/synthpng/07-campaign/heldout/taint/` are untouched.

`suffix_check.py` accepted a restart only when `rows_tail > 0`, that is only
when the emission rule let a row out. The amended line accepts a restart when
it entered the stream at all. That is what turned 31 into 70; the 39 added
cases had every row withheld. `structlabel.py` and `taint_driver.py` take the
case count from the amended loader instead of a hard-coded 31.
