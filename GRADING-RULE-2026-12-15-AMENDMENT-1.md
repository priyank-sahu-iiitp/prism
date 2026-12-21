# Amendment 1 to the post-hoc re-grading rule

Dated 15 December 2026, **committed before any re-grading result was computed
or looked at**. Amends `GRADING-RULE-2026-12-15.md`. Written because four
points were put to the author of the rule and only one of them was already
covered.

## A. Truncation and CRC — already covered, restated for the record

Rule 1 of the original already says that a final `IDAT` whose CRC fails or
whose length runs past the end of the file is still decoded, and that a missing
`IEND`, a bad CRC and a truncated final chunk are not grounds to discard the
file. **No change.**

## B. One method of choosing the original, for every carver — CHANGED

The original rule 5 said the original is "the ground-truth source PNG named by
the campaign's per-output record", falling back to a best match only where no
source is named. **That is withdrawn.** It is not one method: PRISM's outputs
on these disks carry a named match in 601 of 683 records, while the baselines'
outputs are almost all `FP` and name nothing, so the two carvers would have
been graded by different procedures and the comparison would have been
worthless.

Replaced by the procedure the campaign's own scorer uses
(`tools/hilgert_dataset_eval.py`, `score_outputs`), so that the re-grade
differs from the campaign in exactly one respect, its tolerance of truncation:

> Every output is compared against **every** ground-truth source file listed
> for that disk image, and credited with its best match. The per-output
> `matched` field in the campaign records is ignored. Dimensions must agree
> with the candidate original before rows are compared.

## C. Counting a file once — ADDED

Not covered before. Added, again matching the campaign scorer, which keeps a
single `best` per ground-truth file:

> Counts are per **ground-truth file**, not per output. Where several outputs
> match one original, that original is counted once and is credited with the
> best result any of them achieved. Wrong rows are counted per distinct output
> hash, because a wrong output duplicated twice wastes an examiner's time
> twice; the two conventions are different and every table says which it uses.

## D. The boundary between before and after the damage — ADDED

Not covered before. The ground-truth schema records, per surviving fragment, a
`position` giving its index in the file and a `start_byte`/`end_byte` pair
giving where it sits **on the disk**, not in the file. Verified on
`3_frags_missing_middle/0.img`: source `ACC_nutrimouse_correlation01.png` is
58,190 bytes, surviving fragments are position 0 (disk 0–10,240) and position 2
(disk 10,240–49,486), and 10,240 + 39,246 = 49,486 survives, so 8,704 bytes at
position 1 are gone and they are file bytes 10,240–18,944.

> 1. Order the surviving fragments by `position`. Each one's length is
>    `end_byte - start_byte`.
> 2. The lost length is the source file's size less the total surviving
>    length. Where exactly one `position` is absent, the lost range in **file**
>    bytes begins at the summed length of the surviving fragments before it and
>    runs for the lost length. **Where more than one position is absent the
>    schema does not determine the split, and those disks are reported as
>    `boundary-undetermined` and excluded from the before/after columns, never
>    counted as failures.**
> 3. Map that file-byte range into rows using the **original** file only:
>    decompress the original's zlib stream while tracking compressed bytes
>    consumed, and take the uncompressed offset at which consumption reaches
>    the first lost `IDAT` payload byte. Divide by the stride for the row
>    index. Rows below that index are "before the damage"; rows at or above it
>    are "after".
> 4. A lost range that falls entirely outside the `IDAT` payload — in the
>    header, the palette or the trailer — has no row boundary. Those disks are
>    reported separately and are not forced into either column.

## What does not change

The rule remains post-hoc, forms no part of the method, re-grades saved outputs
only, and reports fill-suspect rows both ways. The 471-file real corpus kept no
outputs and cannot be re-graded at all.
