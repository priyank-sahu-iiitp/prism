# Pre-registration: held-out evaluation

Written 2026-12-12 07:30:03 (UTC), before any held-out corpus is carved.

Repository state: `f0f78e0b02ddbabf53dc359fef7a9025a917e9b6` (`f0f78e0`)

This file fixes the configuration, the metrics and the hypotheses before the held-out results exist, so that none of the three can be chosen afterwards to suit them. The development cases are listed at the end and are excluded from every held-out claim.

## 1. Frozen evaluation configuration

| Parameter | Value |
|---|---|
| `anchor_mode` | `any` |
| `emission` | `runs` |
| `validator` | `stream` |
| `blocksize` | `512` |
| `max_runs` | `4` |
| `budget_s_per_image` | `300` |
| `mem_cap_mb_per_worker` | `3000` |
| `concurrent_workers` | `2` |
| `rounds` | `3` |

The per-image budget is one value for every corpus, configuration and carver, including the baselines. An image that exhausts it is recorded as a budget exhaustion and counted as a non-completion; the budget is never raised for a corpus that times out.

The memory cap is enforced, not merely documented: a search that exceeds it raises `MemoryCapExceeded`, which abandons that image and records `memory_cap_exceeded` with the observed peak. Time alone does not bound the restart path, because the replay short-circuit can miss and fall back to a sweep; one development case reached 2.5 GB.

**The cap and the worker count are one decision, and the machine sets it.** A cap is only meaningful if the host can supply it before the operating system intervenes. The campaign machine has 15.8 GB, of which about 3.8 GB is free once the browsers are closed and the WSL virtual machine is stopped. Under an earlier 4,000 MB cap a measured image of the reference corpus (`2_frags_1st_missing_end_2nd_missing_start/0.img`) reached a peak resident set of 3,773 MB without tripping the cap, which is the failure the cap exists to prevent: the host, not the carver, would have decided the outcome. The cap is therefore 3,000 MB with two workers, the same for every corpus, and the carver reaches its own limit first. Images whose search exceeds 3,000 MB are memory-cap stops and are counted as non-completions, exactly like budget exhaustions. Every memory figure in this document and in the per-image records is a binary megabyte, 1024 * 1024 bytes, so the enforced ceiling is 3,000 * 1024 * 1024 bytes and a record's `peak_rss_kb / 1024` is directly comparable with it. The cap was first enforced as 3,000 * 10^6 bytes, a real ceiling of 2,861 MB, which stopped an image peaking at 2,921 MB that its own record showed as under the cap; the units are stated here because that ambiguity is what produced the defect.

**A worker killed from outside is its own outcome.** If a carve worker dies without writing its record -- killed by the operating system under memory pressure, or by a user -- the parent survives it and records `os_killed` with the worker's exit code and the host memory free at that moment. It is never counted as a quiet non-recovery. The crash rule applies: the campaign stops and the cause is explained before any table is built from the run.

`emission=legacy` and `emission=suffix` are run only to populate the ablation table. No headline number comes from them.

**Content-pinning gate, per corpus.** Each held-out corpus must be pinned by content on Zenodo before its own carving begins, and a corpus pinned only by generator commit and seed is a reproducible recipe rather than a content pin. The gate is per corpus, not a single gate over all of them: the main campaign and the chunk-count controlled corpus proceed as soon as that corpus's manifest is deposited, and they do not wait on the planted corpus. The planted corpus is generated and carved separately, after its own lockfile has been uploaded as a new version of the same Zenodo record. Its results are reported in their own rows, with the DOI and date of the version that pinned them, so no reader has to take on trust that it was pinned before it was carved.

## 2. Metric definitions

**Correct sync.** Structural, and fixed here before any held-out carving. Each original source file's zlib stream is decoded and the bit offset of every true DEFLATE block header recorded. A restart's bit offset in the carver's post-gap payload is mapped into that stream, and:

- **correct sync**: the restart begins exactly at a true block header;
- **false sync**: anything else;
- **unlabelled**: the payload position cannot be mapped unambiguously. Reported as unlabelled and never guessed.

The mapping uses the fact that the payload is made of verbatim stream bytes, because the carver strips each IDAT's length, type and CRC before concatenating; the restart's position is located by unique substring match, and where the bytes are absent from the target stream the corpus's other source files are searched, since a restart reading another file's data is a false sync on content. For false syncs the evaluation also records whether and where the decoder re-locks onto a true block boundary, and how much output it produced before doing so.

This label reads no decompressed output, no row, no byte agreement and no taint, so scoring taint against it is not circular. Two earlier definitions were tried and rejected, and both are retained only as secondary diagnostics:

- *at least one exact row*: circular. A false sync that emits an exact row is relabelled a correct sync by construction, so the hypothesis about emission cannot be tested. It also mislabels correct syncs whose every row was contaminated.
- *whole-tail byte agreement above a threshold*: confounded by dark image regions, where contamination coincides with the truth. Under the structural label the two populations overlap completely on the development cases, a false sync reaching 100.0 per cent agreement and a correct one falling to 30.1 per cent, so no threshold separates them.

**Yield.** The proportion of resolved accepted restarts from which the rule emits at least one row. A restart that emits nothing has abstained, not erred, and is never counted as an error.

**Emitting-restart precision.** Of the restarts that emit, the proportion whose entire emitted region is exact against the source. A single inexact row anywhere in the region makes the restart incorrect.

**Emitted-row precision.** Of the rows emitted, the proportion exact against the source, in the pixel domain after unfiltering. Filtered-byte equality is not used: a row can carry byte-exact filtered data and still decode to wrong pixels.

**Unresolved.** A case whose replay does not finish within its diagnostic cap is unresolved and appears in every denominator. It is never silently dropped and never counted as either outcome.

Zero-event results are reported as an observed count with a bound: rule of three per row, Wilson per restart. No zero is reported as "100 per cent" on its own.

## 3. Hypotheses to be tested on the held-out corpora

**H1. No emitted row is inexact.** For every row the rule emits on a held-out corpus, the row equals the source row in the pixel domain. This is the invariant the method claims; a single counterexample refutes it and must be reported as such.

**H2. No row emitted from a false sync is inexact.** For every restart that is not a correct sync under the structural definition above, every row the rule emits equals the source row in the pixel domain. Equivalently: a false sync may emit, but it may not emit anything wrong.

H2 is worded this way because the stronger form, *no false sync produces any emission*, is already refuted on the development cases and registering it would be registering a known falsehood. The refutation is recorded here so that the weaker wording cannot be mistaken for one chosen after seeing held-out results:

- development case 24 enters -38 bits from the nearest true block header and emits 462 rows, all of them exact. It re-locks onto the true block grid after 206 bytes of output.
- development case 28 enters +1 bit from the nearest true block header and emits 377 rows, all of them exact. It re-locks onto the true block grid after 0 bytes of output.

DEFLATE is only weakly self-synchronising: an entry a few bits from a true header can decode a short spurious block and then rejoin the true block structure, after which its output is the real data. Such a restart is a false sync by position and yet emits correct rows. H2 therefore tests what matters forensically -- that nothing wrong is put in front of an examiner -- rather than a positional property the method never claimed.

Both H1 and H2 are empirical and neither is guaranteed: the rule is not an acceptance test, and a false sync whose output came mostly from literals would survive it. They are registered precisely because they could fail. A single counterexample to either refutes it and must be reported as such.

**H3, secondary. A false sync that never re-locks emits nothing.** Recorded separately because it is the mechanism H2 relies on. Every false sync in the development cases that emitted had re-locked; the 4 that did not re-lock emitted nothing.

### Observed on the development cases, for reference only

These are observations, not targets, and not predictions for the held-out corpora. They are recorded so that a held-out result cannot be presented as confirming a figure that was never stated in advance.

| Quantity | Development observation |
|---|---|
| Resolved cases | 49 of 53 |
| Unresolved | 4 |
| Yield | 20 of 49, 40.8 per cent [28.2, 54.8] |
| Emitting-restart precision | 20 of 20 |
| Emitted-row precision | 7,404 of 7,404 |
| Correct syncs (structural) | 43, of which 18 emit |
| False syncs (structural) | 6, of which 2 emit |
| Unlabelled | 0 |
| Rows emitted from false syncs | 839, inexact 0 |

No threshold is set on yield. A lower held-out yield is a finding about the data, not a failure of the method, and will be reported as such.

## 4. Development cases, excluded from held-out claims

The rule, its two taint domains and the restart census were all developed while examining these 53 cases. Every number measured on them is a development number. They are listed so that their exclusion is checkable rather than asserted.

| Case | Corpus | Image | Status | Sync | Emits |
|---|---|---|---|---|---|
| 0 | ref | `scenarios/2_frags_1st_missing_end_2nd_missing_start/43.img` | ok | false | no |
| 1 | ref | `scenarios/2_frags_1st_missing_end_2nd_missing_start_with_filler/35.img` | ok | false | no |
| 2 | ref | `scenarios/2_frags_1st_missing_end_2nd_missing_start_with_filler/43.img` | ok | false | no |
| 3 | ref | `scenarios/2_frags_1st_missing_end_2nd_missing_start_with_filler/49.img` | ok | false | no |
| 4 | ref | `scenarios/3_frags_missing_middle/10.img` | ok | correct | no |
| 5 | ref | `scenarios/3_frags_missing_middle/11.img` | ok | correct | yes |
| 6 | ref | `scenarios/3_frags_missing_middle/12.img` | ok | correct | no |
| 7 | ref | `scenarios/3_frags_missing_middle/15.img` | ok | correct | yes |
| 8 | ref | `scenarios/3_frags_missing_middle/16.img` | ok | correct | no |
| 9 | ref | `scenarios/3_frags_missing_middle/17.img` | ok | correct | yes |
| 10 | ? | `` | unresolved | -- | -- |
| 11 | ? | `` | unresolved | -- | -- |
| 12 | ref | `scenarios/3_frags_missing_middle/25.img` | ok | correct | yes |
| 13 | ref | `scenarios/3_frags_missing_middle/26.img` | ok | correct | no |
| 14 | ? | `` | unresolved | -- | -- |
| 15 | ref | `scenarios/3_frags_missing_middle/34.img` | ok | correct | yes |
| 16 | ref | `scenarios/3_frags_missing_middle/35.img` | ok | correct | no |
| 17 | ref | `scenarios/3_frags_missing_middle/40.img` | ok | correct | no |
| 18 | ref | `scenarios/3_frags_missing_middle/43.img` | ok | correct | yes |
| 19 | ref | `scenarios/3_frags_missing_middle/44.img` | ok | correct | yes |
| 20 | ref | `scenarios/3_frags_missing_middle/45.img` | ok | correct | yes |
| 21 | ? | `` | unresolved | -- | -- |
| 22 | ref | `scenarios/3_frags_missing_middle/7.img` | ok | correct | no |
| 23 | real | `scenarios/3frag_missing_middle/0.img` | ok | correct | yes |
| 24 | real | `scenarios/3frag_missing_middle/10.img` | ok | false | yes |
| 25 | real | `scenarios/3frag_missing_middle/11.img` | ok | correct | no |
| 26 | real | `scenarios/3frag_missing_middle/15.img` | ok | correct | no |
| 27 | real | `scenarios/3frag_missing_middle/2.img` | ok | correct | no |
| 28 | real | `scenarios/3frag_missing_middle/30.img` | ok | false (re-locks, 0 B spurious) | yes |
| 29 | real | `scenarios/3frag_missing_middle/34.img` | ok | correct | no |
| 30 | real | `scenarios/3frag_missing_middle/39.img` | ok | correct | no |
| 31 | real | `scenarios/3frag_missing_middle/40.img` | ok | correct | yes |
| 32 | real | `scenarios/3frag_missing_middle/44.img` | ok | correct | no |
| 33 | real | `scenarios/3frag_missing_middle/45.img` | ok | correct | yes |
| 34 | real | `scenarios/3frag_missing_middle/47.img` | ok | correct | no |
| 35 | real | `scenarios/3frag_missing_middle/5.img` | ok | correct | no |
| 36 | real | `scenarios/3frag_missing_middle/51.img` | ok | correct | no |
| 37 | real | `scenarios/3frag_missing_middle/55.img` | ok | correct | no |
| 38 | real | `scenarios/3frag_missing_middle/56.img` | ok | correct | no |
| 39 | real | `scenarios/3frag_missing_middle/6.img` | ok | correct | no |
| 40 | real | `scenarios/3frag_missing_middle/61.img` | ok | correct | no |
| 41 | real | `scenarios/3frag_missing_middle/62.img` | ok | correct | yes |
| 42 | real | `scenarios/3frag_missing_middle/64.img` | ok | correct | yes |
| 43 | real | `scenarios/3frag_missing_middle/65.img` | ok | correct | no |
| 44 | real | `scenarios/3frag_missing_middle/66.img` | ok | correct | no |
| 45 | real | `scenarios/3frag_missing_middle/70.img` | ok | correct | yes |
| 46 | real | `scenarios/3frag_missing_middle/75.img` | ok | correct | no |
| 47 | real | `scenarios/3frag_missing_middle/85.img` | ok | correct | no |
| 48 | real | `scenarios/3frag_missing_middle/87.img` | ok | correct | yes |
| 49 | real | `scenarios/3frag_missing_middle/90.img` | ok | correct | yes |
| 50 | real | `scenarios/3frag_missing_middle/92.img` | ok | correct | yes |
| 51 | real | `scenarios/3frag_missing_middle/95.img` | ok | correct | no |
| 52 | real | `scenarios/3frag_missing_middle/97.img` | ok | correct | yes |

Cases marked unresolved did not finish their replay within the diagnostic cap. They are development cases regardless.
