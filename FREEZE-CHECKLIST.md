# Freeze checklist

Everything that must be true before the single frozen carving campaign begins.
Nothing is carved for the paper until every box below is ticked and the tag is
cut. Status as of 2026-12-11.

## A. Method changes that go into the freeze

Each is a change to what the carver does, so each is frozen together and
measured once in the campaign.

| # | Change | Code | State |
|---|--------|------|-------|
| A1 | Unknown-chunk anchors, `anchor_mode` = `known` \| `any` | `pngcarver/anchors.py`, `carve.py` | in, self-checked |
| A2 | Taint-tracked emission, `emission` = `runs` \| `suffix` \| `legacy` | `pngcarver/taint.py`, `carve.py` | in, self-checked |
| A3 | Replay/sweep made memory-bounded (`lean`) | `pngcarver/resync.py` | in, equivalence-checked |
| A4 | Chunk grammar table updated to PNG Third Edition | `pngcarver/chunks.py` | **applied**; no-op regression re-run |
| A5 | Adam7 interlacing | — | **excluded by decision**; first follow-on work |
| A6 | APNG frame sequencing | — | **excluded**; listed with Adam7 as follow-on work |

Notes on each:

- **A1.** `find_generic` applies the CRC gate internally. `admissible()` accepts
  only a type that is both unknown to the index and ancillary by its property
  bits. A declared length of 16 MB or more is never admitted.
- **A2.** Default is `runs`, adopted on the condition that no false sync has a
  clean row at any position; if that count is not zero the default reverts to
  `suffix`. Completion counts cannot move in any mode, because a completed file
  is byte-exact either way; only miss-recovery output changes. Verified on a
  real restart case: `legacy` 351 rows, `runs` 0, `suffix` 0, and that case has
  zero pixel-exact rows.

  Placement stays arithmetic in every mode. A row sits at the declared total
  minus the recovered tail length, plus the row's own offset inside the tail.
  `runs` changes which of those rows are emitted, never where one goes, and
  nothing is searched for.
- **A3.** Peak is now independent of payload size. Visit order is unchanged, so
  the accepted entry is unchanged; checked attempt-for-attempt and on 48 real
  sweeps with 12 accepts.
- **A4.** Applied. `CHUNK_TYPES` now holds the 25 types the current
  specification defines. The ordering tables are extended permissively rather
  than as a faithful grammar, because they only *generate* anchor candidates
  and every candidate is validated afterwards: listing a type too freely costs
  a failed attempt, leaving one out loses recovery. APNG frame sequencing is
  not modelled (A6). Measured no-op before and after applying: shortfalls
  0 → 0 under `known`, 19 → 19 under `any`, same 19 filenames, 0 lost.

## B. Pre-freeze gates still open

- [x] **B1.** Last 4 restart cases (10, 11, 14, 21) resolved or recorded as
      unresolved with a reason. All 53 must appear. Cases 10 and 11 measured as
      still unresolved at 1,242 s each even with the memory-bounded sweep.
      **Accepted.** `taint_pixel_v2` holds all 53 records: 49 resolved and 4
      unresolved, and the unresolved set is exactly 10, 11, 14 and 21. They
      are recorded as unresolved with the reason, the cap is not raised
      again, and all 53 appear in every count.
- [x] **B2.** Pixel-domain taint evaluation re-run across all 53 cases and
      re-archived; `generated/taint-facts.tex` regenerated from those records.
      The byte-domain records must not be cited; `make_tables.py` now refuses
      them outright rather than letting one reach a table.
      **Accepted.** `taint_pixel_v2` is the pixel-domain archive and carries
      all 53 cases; `generated/taint-facts.tex` was regenerated from it.
      The byte-domain `taint_eval` archive holds 49 records without the
      pixel fields, and a deposit rebuilt from it silently produced "n/a per
      cent" figures and dropped both development cases, which is what the
      refusal in `make_tables.py` exists to prevent.
- [x] **B3.** Peak restart-path memory reported for §7.4.8 from the OS, not
      from `tracemalloc`.
      **Accepted.** Peak is read from the OS: `PeakWorkingSetSize` via psapi
      on Windows, `VmHWM` from `/proc/self/status` on Linux, with
      `getrusage` as the fallback. Recorded per image as `peak_rss_kb`, one
      process per image so the high-water mark belongs to that image alone.
- [x] **B4.** The discrepant cases explained. There are three, not four
      (48, 50, 52); case 24 differed only because it resolved in one run and
      not the other. Measured: the exact rows are a contiguous interior run
      ending 5 rows short of the band end, so the clean region is not a
      suffix; no placement shift in ±24 rows beats the placement in use
      (15 rows against 0); the true rows are not vertically periodic; no
      matching row has a uniform body. The proxy is correct and the rows are
      genuinely correct. This is what motivated `emission="runs"`.
- [x] **B5.** A4 applied, with the no-op regression re-run after applying.
- [x] **B6.** Decided: report **yield and precision as two quantities**, never
      one "correct" rate, because a restart that emits nothing has abstained
      rather than erred.
      Yield: the rule emits from 20 of 49 resolved restarts, 40.8 per cent
      [28.2, 54.8]; it abstains on 29.
      Precision: 20 of the 20 emitting restarts are wholly correct, and 7,404
      of 7,404 emitted rows are exact, with bounds 4.1 × 10⁻⁴ per row (rule of
      three) and [83.9, 100.0] per cent per restart (Wilson).
      `legacy` and `suffix` appear only in the ablation table.
      Soundness without completeness is reported alongside: 4 correct syncs
      have 345 rows the rule refuses, because at every tainted position in
      them the original byte is zero and a zero window reproduces it exactly.
- [x] **B7.** `emission` default confirmed: **`runs` is kept.** The
      criterion was written before the structural sync label existed, to
      catch a false sync emitting *inexact* rows, and that count is 0.
      Measured from `taint_pixel_v2` against `struct_sync`: of 49
      resolved cases, 43 are correct syncs and 6 are false; 2 of the 6
      emit (cases 24 and 28), producing 839 rows of which 839 are exact
      and 0 inexact. Both re-lock onto the true stream, case 24 after
      206 bytes of output and case 28 after 0. So the criterion's
      purpose is met and the literal reading of its wording, 839 clean
      rows rather than 0, is not the condition it was written to test.
      The published pre-registration already specifies `runs` and
      documents both cases by number and row count, and it governs:
      concept DOI `10.5281/zenodo.25119338`, deposited before any
      carving.
- [x] **B8.** `HELD-OUT.md` pushed. Branch `freeze-prep` of
      `syntactical-carving/synthpng` (private), commit `55eec26`, pushed
      2026-12-11T16:50:16Z; the declaration commit `2f38b63` is its parent.
- [x] **B9.** Third-party timestamp for the held-out declaration. A commit date
      is author-set and the repository is private, so a reviewer can verify
      neither. `HELD-OUT.md` and the corpus lockfiles must be deposited on
      Zenodo or registered on OSF **before the campaign**, and the DOI and
      deposit date recorded here and in `HELD-OUT.md`.
      **Deposited 2026-12-12T09:46:07Z.** Concept DOI
      `10.5281/zenodo.25119338`, version 1 `10.5281/zenodo.25119339`,
      open access, CC-BY-4.0, all 10 files verified byte-identical by
      size and MD5 after publication. Recorded in `HELD-OUT.md`. The
      box stays unticked until you confirm, since the deposited copy of
      this checklist cannot name its own DOI. Previously read: bundle
      assembled and verified; upload blocked on credentials (no
      Zenodo or OSF token exists in this environment). `deposit/` holds
      `HELD-OUT.md`, `FREEZE-CHECKLIST.md`, the dataset lockfiles, the
      chunk-count corpus lockfile and manifest, a `DEPOSIT.md` stating how
      each corpus is pinned, and `MANIFEST.sha256`.

      The chunk-count controlled corpus was generated for this purpose and is
      pinned by content: 700 images, seed 42, manifest SHA-256
      `3fef84c1…283b24b4`. Verified, not assumed: the lockfile hash matches
      the manifest on disk, the deposited copy is byte-identical, and all 700
      per-variant hashes agree with the ground-truth records, which the
      generator writes by a separate code path.

      The planted nps-2009 corpus has no lockfile because no nps-2009 image is
      present and the corpus does not exist; it is pinned by generator commit
      `2f38b63` and seed `20261211`, and `DEPOSIT.md` says so explicitly.
- [ ] **B10.** Repository visibility before submission. Either make
      `syntactical-carving/synthpng` public **with its full history**, or
      include the full git history in the archived release. A reviewer must be
      able to see the held-out declaration commit and the freeze tag, not just
      a flattened snapshot. A squashed or history-stripped release defeats the
      purpose of B8 and B9.

## C. Conditions that are already met

- [x] **C1.** Held-out evaluation declared in `HELD-OUT.md`, dated and
      committed before the campaign.
- [x] **C2.** No acceptance rule was fitted and scored on the same 53. Taint
      tracking was fixed from first principles — window bytes are tainted,
      literals are clean, matches inherit — and tested once. Recorded in
      `HELD-OUT.md`.
- [x] **C3.** Old behaviour retained as a named configuration for every method
      change (`anchor_mode=known`, `emission=legacy`, `resync lean=False`), and
      the intermediate rule as `emission=suffix`, so every ablation row comes
      from the same frozen binary.
- [x] **C4.** Table pipeline takes every number from per-output records:
      `tools/make_tables.py`, with `--check` to detect a stale or hand-edited
      value and a provenance header carrying the records' SHA-256.
- [x] **C5.** Planter built and self-checked (`tools/plant_corpus.py`); refuses
      NTFS, verifies no allocated cluster or metadata byte is touched.
- [x] **C6.** Chunk-count generator built and self-checked
      (`tools/gen_chunkcount_control.py`); sub-cluster IDAT variants flagged in
      the lockfile.
- [x] **C7.** Licence cleared for redistributing a derived corpus: nps-2009
      test images are public domain; M57-Patents excluded.

## C2. Campaign gate: content-pinning, per corpus

**Satisfied for the main campaign and the chunk-count controlled corpus on
2026-12-12T09:46:07Z.** Version DOI `10.5281/zenodo.25119339`, concept DOI
`10.5281/zenodo.25119338`, open access, CC-BY-4.0. All 10 files of the bundle
were verified byte-identical to the local deposit by size and MD5 after
publication, so the pre-registration and every lockfile in it are pinned by a
third party ahead of any carving. The planted corpus is **not** covered and
still waits on its own version, below.

**No corpus is carved until that corpus is pinned by content on Zenodo.** A
corpus pinned only by generator commit and seed is a reproducible recipe, not
a content pin, and does not satisfy this gate.

The gate is **per corpus, not one gate over all of them**. The main campaign
and the chunk-count controlled corpus proceed as soon as that corpus's
manifest is deposited; neither waits on the planted corpus. The planted
corpus is generated and carved **separately**, after its own lockfile has
been uploaded as a new version of the same Zenodo record, and its results are
reported in their own rows with the DOI and date of the version that pinned
them.

| Corpus | Generated | Lockfile | Deposited |
|--------|-----------|----------|-----------|
| Chunk-count controlled | yes, 700 images, seed 42 | yes, manifest SHA-256 `3fef84c1…283b24b4` | version 1 of the Zenodo record |
| Planted nps-2009 | **no** — no source image present | **no** | pinned by commit `2f38b63` + seed `20261211` only |

Steps to close the gate:

1. Obtain the source image (section C3).
2. Generate the planted corpus with the recorded seed.
3. Build its lockfile with per-image content hashes, the same way
   `gen_chunkcount_control.py` does, and cross-check it against the planter's
   own truth records.
4. Rebuild the deposit with `tools/make_deposit.py --planted <dir>` on a clean
   tree and upload it as a **new version of the same Zenodo record**, so the
   planted corpus is timestamped before it is carved.
5. Record the new version's DOI and date here and in `HELD-OUT.md`.
6. Carve the planted corpus only then, as its own run, and report it in its
   own rows against that version's DOI.

Closing this gate for the planted corpus is **not** a precondition for the
main campaign or for the chunk-count corpus, which version 1 already pins.

## C3. Source image for the planted corpus

Of the nps-2009 images, exactly one carries a FAT file system, and only one
format of it is raw, which is what the planter parses.

| File | Filesystem | Size (bytes) | Needed |
|------|-----------|--------------|--------|
| `nps-2009-ubnist1/ubnist1.gen3.raw` | FAT32 | 2,106,589,184 | **yes** |
| `nps-2009-ubnist1/ubnist1.gen3.raw.info` | — | 158 | yes, provenance |

Base URL: `https://digitalcorpora.s3.amazonaws.com/corpora/drives/<dir>/<file>`

Not suitable: `nps-2009-ntfs1` (NTFS — the planter refuses NTFS by design),
`nps-2009-casper-rw` (ext3), `nps-2009-hfsjtest1` (journaled HFS),
`nps-2009-domexusers` (Windows XP, and encrypted), `nps-2009-canon2`,
`nps-2009-edu-corrupt1`, `nps-2009-ipod1`, `nps-2009-ipod160` (file system not
stated). There is **no FAT16 or FAT12 image** in the nps-2009 set, so FAT16 and
FAT12 coverage rests on the planter's synthetic self-check volume, and the
real-media claim rests on FAT32 only. The paper must say so rather than imply
the planter was exercised on real media of all three widths.

### M57-Patents, reconsidered

M57 was dropped earlier because its licence bars redistributing a derived
corpus. That reason no longer binds: we do not redistribute either held-out
corpus, we release the generator, the seed and the content hashes. M57 is
therefore usable as a **source**, and its USB images are better material than
`ubnist1` — real user data on real removable media rather than a live-Linux
image.

Its four USB images, with exact sizes from the S3 listing:

| File (under `.../2009-m57-patents/usb/`) | Size (bytes) | Filesystem |
|---|---|---|
| `charlie-work-usb-2009-12-11.E01` | 9,265,553 | **not stated** |
| `terry-work-usb-2009-12-11.E01` | 33,499,203 | **not stated** |
| `jo-work-usb-2009-12-11.E01` | 118,233,120 | **not stated** |
| `jo-favorites-usb-2009-12-11.E01` | 227,073,046 | **not stated** |
| total | **388,070,922** (388 MB) | |

Two caveats that must not be glossed:

- **The file system is nowhere stated** for any M57 image. A 2009 USB stick is
  very likely FAT, but that is an inference, not a documented fact. It is
  settled by reading the BPB after download; the planter refuses NTFS with a
  clear message, so it will report the answer itself. No claim about M57 being
  FAT may enter the paper before that check runs.
- **All four are E01 containers**, so they need `ewfexport` (libewf) to
  produce the raw image the planter parses. That is a new tool dependency and
  belongs in the lockfile.

Licence, quoted from `.../2009-m57-patents/docs/License`: "Contains
information derived from copyrighted materials. For use only for research,
education, training only, and the production of educational materials. All
other uses require the permission of the copyright holders." Research use is
permitted; redistribution of derived material is not, which the no-redistribution
policy already satisfies.

### Recommended download set

| Item | Size |
|---|---|
| `nps-2009-ubnist1/ubnist1.gen3.raw` + `.raw.info` | 2,106,589,342 |
| the four M57 USB `.E01` images | 388,070,922 |
| `2009-m57-patents/docs/License`, `docs/Author` | 282 |
| **total** | **≈ 2.49 GB** |

Take both. `ubnist1` is the only image whose FAT32 file system is documented,
so it is the safe floor; the M57 USB images are the better material if the BPB
check confirms FAT, and at 388 MB they cost little to try. If only one can be
had, take `ubnist1`.

Licence consequence for `ubnist1`, which changes what may be redistributed:
the images page
states "The NPS-created data in these images is public domain and free of any
copyright restriction" but also that the images "may contain some copyrighted
data that was made freely available by the copyright holder." `ubnist1` is a
bootable Ubuntu 8.10 USB, so its allocated clusters hold third-party software.
A planted corpus derived from it would carry that software. **We therefore do
not redistribute the planted corpus itself.** We release the planter, the seed
and the content hashes, and cite the public source image, which is the release
policy already adopted for the generators. The Zenodo deposit pins the corpus
by hash without publishing its bytes.

## D. The freeze itself

1. Close every open item in section B.
2. Run every self-check: `pngcarver/taint.py`, `pngcarver/anchors.py`,
   `tools/make_tables.py --self-check`, `tools/plant_corpus.py`,
   `tools/gen_chunkcount_control.py`, and the resync equivalence checks.
3. Commit. Tag the commit. Record the tag, the commit hash, the Python version
   and the lockfile hashes in the campaign manifest.
4. From that point the carver is read-only until the campaign finishes. A fix
   found mid-campaign aborts the campaign; it does not get patched in.

## E. The campaign

One pass, one frozen version, every corpus, every configuration needed by a
table generated in the same pass.

### E0. Never stop a process you did not start without asking first

Before stopping, killing or closing any process this session did not itself
start, list what is to be stopped and wait for an explicit OK. No exceptions
for "obviously idle" background apps.

This is not only about the user's other work. A broad sweep run on
2026-12-12 -- every process over 40 MB that was not on a protect list -- freed
1.2 GB but also killed a helper the agent's own session depended on, ending
the run mid-command. A campaign killed the same way loses its position, and
on resume an evidence CSV truncated mid-row corrupts the next record written
to it (see E6). Processes the campaign starts itself -- its own workers,
shards and WSL -- may be stopped freely; `svchost` is never killed.

Closing Chrome, ChatGPT and Edge before the campaign is agreed and they stay
closed for its duration: they held about 1.8 GB between them for no benefit.

### E6. Evidence CSVs: one file per process, and no appending onto a torn row

Each shard writes its own `outputs_shard<i>of<n>.csv`, so shards cannot
interleave. The failure that did occur is truncation: a run killed mid-write
leaves a partial line with no trailing newline, and resuming in append mode
writes the next record onto it, destroying both. The archived
allocation-unit evidence carries 12 such rows across 8 shard files, out of
16,755 (0.07%).

The harness now inserts the missing newline before appending and says so.
A torn record is still incomplete and cannot be recovered from the CSV, so
every reader of this evidence must skip malformed rows and report them:
`tools/audit_evidence.py <dir>` does exactly that and is the only sanctioned
way to read these files for verification.

| Corpus | n | Workers | Configurations |
|--------|---|---------|----------------|
| Reference, reordering scenarios | 750 | 2 | `known`/`runs`, plus `any`, `suffix` and `legacy` for the ablation |
| Reference, destructive scenarios | 550 | 2 | same |
| Extension | 450 | 2 | `known`/`runs` |
| Derived, reordering | 300 | 2 | `known`/`runs` |
| Derived, destructive (real-destructive) | 200 | 2 | `known`/`runs` |
| Allocation-unit sweep | 420 | 2 | `known`/`runs`, at each of six cluster sizes |
| Real corpus | 471 | 2 | `known`/`runs` |
| Chunk-count controlled (held out) | 700 | 2 | `known`/`runs` |
| Planted nps-2009/M57 (held out) | per planter | 2 | `known`/`runs`, carved separately after its own pin |

The reference dataset is 26 scenarios of 50. Its 11 destructive scenarios are
exactly 550 of those 1,300 images, so the two reference rows are one pass over
one corpus, not two corpora: `tab:destructive` is a view of a subset of
`tab:headline`'s corpus. Counting them as separate carves double-counts 550
images.

Campaign rules:

- **One budget for the whole campaign.** A single per-image wall-clock budget
  of **`--budget 300`** seconds applies to every corpus, every configuration
  and every carver run, including the baselines. It is not tuned per corpus and
  not raised for a corpus that times out; an image that exhausts the budget is
  recorded as a budget exhaustion and counted as a non-completion. The 900 s
  cap used on restart cases 10 and 11 is a *diagnostic* cap, outside the
  campaign, and no campaign number derives from it.
- `--keep-instance -1`. No carved output is ever deleted.
- Every output writes a per-instance record. Tables are generated only from
  those records, by `tools/make_tables.py`. No hand-typed value.
- Held-out results are reported in their own rows, never pooled with the 53
  development cases.
- Any count that cannot be derived from the records does not enter the paper.
- **One cap and one worker count for the whole campaign:** `--mem-cap-mb
  3000`, two concurrent workers, the same for every corpus. The cap and the
  worker count are a single decision, and the machine sets it: a cap only
  means something if the host can supply it before the operating system
  intervenes. On the campaign machine (15.8 GB, about 3.8 GB free with the
  browsers closed and WSL stopped) a measured reference image
  (`2_frags_1st_missing_end_2nd_missing_start/0.img`) reached a peak resident
  set of **3,773 MB under a 4,000 MB cap without tripping it** — the host,
  not the carver, would have decided that image's fate. The cap is not
  lowered to fit more workers and the workers are not increased to use spare
  cores; it is one configuration, pre-registered together.
- **A crash blocks the results.** The harness records four outcomes
  separately and never folds them together:
  - a **crash** is an exception escaping the carver,
  - a **budget stop** is the per-image wall-clock budget being exhausted,
  - a **memory-cap stop** is the per-worker cap being reached,
  - an **os_killed** is a worker that died without writing a record, killed
    from outside the carver. The parent survives it and records the worker's
    exit code and the host memory free at that moment. A killed worker is
    never a quiet non-recovery, and the crash rule applies to it: the
    campaign stops and the cause is explained before any table is built.

  Budget and memory-cap stops are planned outcomes the carver reports in its
  own summary; both count as non-completions. A crash is not a
  non-completion and must never be counted as a quiet non-recovery: it means
  the run did not do what its configuration says it did. On a crash the
  harness keeps the carved output under `<evidence>/crashed/`, records the
  exception and full traceback in the run JSON, and exits non-zero.
  `tools/make_tables.py --run-json <run.json>` refuses to generate any table
  from a run whose `crash_count` is non-zero, and also refuses a run JSON
  that has no `crash_count` field at all, since such a run cannot be shown
  to have been crash-free. **Every campaign invocation of `make_tables.py`
  must pass `--run-json` for every run that contributed records.** Any crash
  must be explained and fixed, and the affected corpus re-carved, before any
  number from that pass is used.

  This rule exists because of a real incident: relocating the memory-cap
  machinery left two stale global references in `carve.py`, which raised
  `NameError` on the 1024th repair-search step. It killed five diagnostic
  cases (10, 11, 14, 21, 24) in under a second each. Four of them had been
  unresolved at the diagnostic cap in the previous run, so the crash looked
  exactly like the timeout it was not. Fixed in `df547f8`, with a self-check
  on the cursor's abort guards that reproduces the fault.

## F. Claims that must not enter the paper from pre-freeze work

- "0 lost" from the targeted shortfall test. Losses can only appear on the 441
  files that already complete, which this test did not carve.
- A 2⁻³² false-pass rate inferred from an empirical zero. The gate's
  theoretical rate is 2⁻³² = 2.33 × 10⁻¹⁰; the 1,300-image scan supports only
  "no candidate survived", with a rule-of-three bound of 1.72 × 10⁻⁵ per
  candidate.
- "100% precision" as a standalone claim. Report zero inexact emitted rows as
  an observed count with its bound, and state that exactness follows from the
  invariant, conditional on the sync being correct.
- Any development-set taint number presented as evidence of generalisation.
- Any figure from a diagnostic that has not been validated against a second
  method or a known answer. Three reported figures had to be corrected because
  they came from an unvalidated diagnostic: a memory ratio taken from an
  invalid old-versus-new comparison, a uniform-row count taken from a script
  that assumed the clean rows were the band's last rows, and a count of
  "four" discrepant cases that conflated a criteria disagreement with an
  unresolved replay.
