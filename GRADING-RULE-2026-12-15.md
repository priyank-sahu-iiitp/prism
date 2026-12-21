# Post-hoc re-grading rule, fixed 15 December 2026

Written and committed **before any re-grading result was computed or looked at**,
so that the rule cannot be chosen to suit the numbers it produces. This is
grading only: no carving was re-run, and no carver code was changed. Every
input is a saved output from the frozen campaign.

## Why this exists

The campaign graded an output by matching it whole against a ground-truth file:
`COMPLETE` if it matched one, `PARTIAL` if it carried some of one, `FP` if it
matched none. That grading cannot see a truncated file that nevertheless holds
correct image rows, so it scores every baseline carver at nought on the
overwritten corpora without asking whether any of their output is right. This
rule asks that question.

## The rule

1. **Decode each output as far as its data allows, including truncated files.**
   Read `IHDR` for width, height, bit depth, colour type and interlace.
   Concatenate every `IDAT` payload in file order, including a final `IDAT`
   whose CRC fails or whose length runs past the end of the file. Inflate with
   a streaming decompressor and keep whatever bytes it produced before it
   raised or ran out of input. A missing `IEND`, a bad CRC and a truncated
   final chunk are **not** grounds to discard the file.

2. **Count only rows really decoded from the file.** With
   `stride = 1 + ceil(width * channels * bitdepth / 8)`, the decoded row count
   is `len(inflated) // stride`: a trailing partial scanline is not a row.
   Rows past that point do not exist and are never counted, whatever the
   height in `IHDR` says.

   **Carver fill is not decoded data.** A row whose raw scanline, filter byte
   included, is entirely zero is recorded separately as `fill-suspect` and is
   excluded from the correct-row counts. This is reported both ways, because
   a genuinely black row stored with filter type 0 is byte-identical to fill
   and no rule can separate the two from the output alone. Both counts are
   given for every carver so the choice cannot favour one of them.

3. **A row is correct if it matches the original at the same position.**
   Unfilter the decoded scanlines in sequence, then compare row `i` of the
   output against row `i` of the original source file in the pixel domain.
   Equality is exact over all channels. A row that matches the original at a
   different index is **not** correct: position is part of the claim.

4. **Interlaced outputs are excluded and counted separately.** Adam7 row `i`
   is not picture row `i`, so rule 3 does not apply to them. They are reported
   as an excluded count, never as failures.

5. **The original is the ground-truth source PNG** named by the campaign's
   per-output record, decoded with a standard library decoder. Where a record
   names no source, the output is graded against every source in that
   scenario's ground truth and credited with the best match, which can only
   favour the carver being graded.

## What is reported, per carver and per corpus

- files with at least one correct row;
- files with correct rows **after** the damaged region;
- files with correct rows **only before** the damaged region;
- mean share of the original's rows recovered from before the damage, and from
  after it;
- wrong rows: decoded, non-fill rows that do not match the original at their
  own index.

Damage position comes from the scenario's ground truth, not from the output.

## Standing limits on the result

- This is **post-hoc**. It was not pre-registered, it forms no part of the
  method, and it is labelled post-hoc wherever it appears.
- It re-grades **saved outputs only**. The 471-file real corpus kept no carved
  outputs, so it cannot be re-graded at all and is reported as absent, not as
  nought.
- A carver credited with correct rows here was still scored as a non-recovery
  by the campaign's own grading, and both figures are reported together.
