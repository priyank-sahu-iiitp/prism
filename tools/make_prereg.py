"""Write PREREGISTRATION.md for the held-out deposit.

Generated rather than hand-written, so the development-case list and the
configuration come from the same records and code the campaign will use. A
pre-registration that drifts from the thing it registers is worse than none.

What it fixes, before any held-out carving:

  the frozen evaluation configuration
  the metric definitions, including what counts as a correct sync
  the hypotheses to be tested, separated from what was merely observed
  the development cases, named, so they are visibly excluded

Usage:
    python make_prereg.py --taint <records-dir> --out <path>
"""
from __future__ import annotations

import argparse
import datetime
import glob
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, HERE)

from make_tables import wilson  # noqa: E402

# The configuration the campaign will run under. Stated here because a
# pre-registration must name it before the fact, not describe it afterwards.
CONFIG = {
    "anchor_mode": "any",
    "emission": "runs",
    "validator": "stream",
    "blocksize": 512,
    "max_runs": 4,
    "budget_s_per_image": 300,
    "mem_cap_mb_per_worker": 3000,
    "concurrent_workers": "floor((available_mb - 2000) / 3000), clamped to [2, 8]",
    "host_mem_floor_mb": 3500,
    "rounds": 3,
}


def git(*a: str) -> str | None:
    try:
        r = subprocess.run(["git"] + list(a), cwd=REPO, text=True,
                           capture_output=True, timeout=30)
        return r.stdout.strip() or None
    except Exception:                                        # noqa: BLE001
        return None


def tree_dirty(exclude_dir: str | None = None) -> list[str]:
    """Paths with uncommitted changes, ignoring one output directory.

    The deposit bundle is itself tracked, so writing it dirties the tree. The
    question this answers is whether the *code being described* is clean, and
    the artefact being generated is not part of that.
    """
    out = git("status", "--porcelain") or ""
    rel = None
    if exclude_dir:
        try:
            rel = os.path.relpath(os.path.abspath(exclude_dir),
                                  REPO).replace(os.sep, "/")
        except ValueError:
            rel = None
    paths = []
    for line in out.splitlines():
        # porcelain is "XY <path>", but the caller strips stdout, so the
        # first line can arrive without its leading status space. Splitting
        # on whitespace is therefore safer than a fixed offset.
        bits = line.strip().split(None, 1)
        if len(bits) < 2:
            continue
        q = bits[1].strip()
        if " -> " in q:                       # rename: take the new path
            q = q.split(" -> ", 1)[1]
        q = q.strip('"')
        if not q:
            continue
        if rel and (q == rel or q.startswith(rel + "/")):
            continue
        paths.append(q)
    return paths


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--taint", required=True)
    ap.add_argument("--struct", required=True,
                    help="directory of structural sync labels; the sync "
                         "label must not be derived from the output")
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)

    rs = [json.load(open(f, encoding="utf-8"))
          for f in sorted(glob.glob(os.path.join(a.taint, "taint_*.json")))]
    ok = [r for r in rs if r.get("status") == "ok"]
    unresolved = [r for r in rs if r.get("status") != "ok"]

    def emits(r):
        return r.get("runs_emitted", 0) > 0

    st = {}
    for f in sorted(glob.glob(os.path.join(a.struct, "struct_*.json"))):
        d = json.load(open(f, encoding="utf-8"))
        st[d["case"]] = d
    miss = [r["case"] for r in ok if r["case"] not in st]
    if miss:
        raise SystemExit("no structural label for resolved cases %s" % miss)

    def slabel(r):
        d = st.get(r["case"], {})
        if d.get("status") != "ok" or d.get("structural_correct") is None:
            return None
        return "correct" if d["structural_correct"] else "false"

    def relock_clean(r):
        """A restart that re-locks with no spurious output at all: its decode
        coincides with the true parse from the first byte."""
        rl = st.get(r["case"], {}).get("relock")
        return bool(rl) and rl.get("out_before") == 0

    s_correct = [r for r in ok if slabel(r) == "correct"]
    s_false = [r for r in ok if slabel(r) == "false"]
    s_unlab = [r for r in ok if slabel(r) is None]
    sf_emit = [r for r in s_false if emits(r)]
    sf_rows = sum(r.get("runs_emitted", 0) for r in sf_emit)
    sf_inexact = sum(r.get("runs_emitted", 0) - r.get("runs_exact", 0)
                     for r in sf_emit)

    # agreement ranges under the structural truth, which is what shows the
    # rejected threshold cannot work
    _ca = sorted(r["tail_agreement"] for r in s_correct
                 if r.get("tail_agreement") is not None)
    _fa = sorted(r["tail_agreement"] for r in s_false
                 if r.get("tail_agreement") is not None)
    _ca_min = "%.1f" % (100 * _ca[0]) if _ca else "n/a"
    _fa_max = "%.1f" % (100 * _fa[-1]) if _fa else "n/a"

    emitting = [r for r in ok if emits(r)]
    correct_emitting = [r for r in emitting
                        if r.get("correct_emitted_runs")]
    rows_emitted = sum(r.get("runs_emitted", 0) for r in ok)
    rows_exact = sum(r.get("runs_exact", 0) for r in ok)
    ylo, yhi = wilson(len(emitting), len(ok))

    # --dirty would fire on the bundle this file is generated into
    desc = git("describe", "--tags", "--always")
    head = git("rev-parse", "HEAD")
    _unclean = tree_dirty(os.path.dirname(a.out))
    dirty = bool(_unclean)
    if dirty:
        desc = "%s-dirty" % desc
    now = datetime.datetime.now(datetime.timezone.utc)

    L = []
    w = L.append
    w("# Pre-registration: held-out evaluation\n\n")
    w("Written %s (UTC), before any held-out corpus is carved.\n\n"
      % now.strftime("%Y-%m-%d %H:%M:%S"))
    if dirty:
        w("> **WARNING: the working tree was dirty when this was generated.** "
          "The commit named below may not be the code it describes. Commit "
          "first, then regenerate.\n\n")
    w("Repository state: `%s` (`%s`)\n\n" % (head, desc))
    w("This file fixes the configuration, the metrics and the hypotheses "
      "before the held-out results exist, so that none of the three can be "
      "chosen afterwards to suit them. The development cases are listed at "
      "the end and are excluded from every held-out claim.\n\n")

    w("## 1. Frozen evaluation configuration\n\n")
    w("| Parameter | Value |\n|---|---|\n")
    for k, v in CONFIG.items():
        w("| `%s` | `%s` |\n" % (k, v))
    w("\nThe per-image budget is one value for every corpus, configuration "
      "and carver, including the baselines. An image that exhausts it is "
      "recorded as a budget exhaustion and counted as a non-completion; the "
      "budget is never raised for a corpus that times out.\n\n")
    w("The memory cap is enforced, not merely documented: a search that "
      "exceeds it raises `MemoryCapExceeded`, which abandons that image and "
      "records `memory_cap_exceeded` with the observed peak. Time alone does "
      "not bound the restart path, because the replay short-circuit can miss "
      "and fall back to a sweep; one development case reached 2.5 GB.\n\n")
    w("**The cap and the worker count are one decision, and the machine "
      "sets it.** A cap is only meaningful if the host can supply it before "
      "the operating system intervenes. The campaign machine has 15.8 GB, of "
      "which about 3.8 GB is free once the browsers are closed and the WSL "
      "virtual machine is stopped. Under an earlier 4,000 MB cap a measured "
      "image of the reference corpus "
      "(`2_frags_1st_missing_end_2nd_missing_start/0.img`) reached a peak "
      "resident set of 3,773 MB without tripping the cap, which is the "
      "failure the cap exists to prevent: the host, not the carver, would "
      "have decided the outcome. The cap is therefore 3,000 MB with two "
      "workers, the same for every corpus, and the carver reaches its own "
      "limit first. Images whose search exceeds 3,000 MB are memory-cap "
      "stops and are counted as non-completions, exactly like budget "
      "exhaustions. Every memory figure in this document and in the "
      "per-image records is a binary megabyte, 1024 * 1024 bytes, so the "
      "enforced ceiling is 3,000 * 1024 * 1024 bytes and a record's "
      "`peak_rss_kb / 1024` is directly comparable with it. The cap was "
      "first enforced as 3,000 * 10^6 bytes, a real ceiling of 2,861 MB, "
      "which stopped an image peaking at 2,921 MB that its own record "
      "showed as under the cap; the units are stated here because that "
      "ambiguity is what produced the defect.\n\n")
    w("**Two workers must not hold the cap at once, and a host floor enforces "
      "it.** Each worker may grow to 3,000 MB, so a worker admitted while a "
      "sibling can still grow into its own cap puts 6,000 MB of demand on a "
      "host with about 6,500 MB free. The floor is therefore one full cap "
      "plus slack, 3,500 MB of free host memory, and a worker that would be "
      "admitted below it waits, polling every five seconds, until the "
      "headroom returns. Every wait is recorded with the free memory at the "
      "pause, at the resume, and the seconds waited. The floor was first "
      "set at 1,024 MB, which guards against an operating-system kill rather "
      "than against contention, and it never fired: host headroom across "
      "568 admissions bottomed out at 3,101 MB, while 55 images were "
      "admitted with less than one cap of headroom. Two heavy shards then "
      "overlapped and spent 71 per cent of their wall time paging -- one "
      "scenario took 9,226 s against 605 s measured alone, and two images "
      "overran the parent timeout and were recorded as crashes. Serialising "
      "the heavy images is not the slower choice but the faster one, by an "
      "order of magnitude, and it is what makes the per-image cost figures "
      "measure work done rather than contention.\n\n")
    w("**The worker count is sized from free memory, and the memory profile "
      "says why.** Of 1,809 image records, 1,801 peak under 250 MiB and "
      "account for a quarter of all carve time; the handful above that need "
      "the full 3,000 MB cap and account for three quarters of it. The "
      "campaign's runtime is therefore decided by how many 3,000 MB carves "
      "the host can hold at once, not by how many cores it has. Threads "
      "cannot divide one of those carves: the search is pure Python and "
      "CPU-bound, 168 s of processor time in 171 s of wall clock on the "
      "worst image measured, so only whole processes help. The driver "
      "reserves 2,000 MB for the operating system and runs one worker per "
      "remaining cap, with a floor of two and a ceiling of eight, fixed once "
      "at launch and identical for every corpus. The figure used is recorded "
      "with the run. The host floor then throttles admission during the run "
      "if the machine becomes tighter than it was at launch, so the count is "
      "an upper bound rather than a promise.\n\n")
    w("**A worker killed from outside is its own outcome.** If a carve "
      "worker dies without writing its record -- killed by the operating "
      "system under memory pressure, or by a user -- the parent survives it "
      "and records `os_killed` with the worker's exit code and the host "
      "memory free at that moment. It is never counted as a quiet "
      "non-recovery. The crash rule applies: the campaign stops and the "
      "cause is explained before any table is built from the run.\n\n")
    w("`emission=legacy` and `emission=suffix` are run only to populate the "
      "ablation table. No headline number comes from them.\n\n")

    w("**Content-pinning gate, per corpus.** Each held-out corpus must be "
      "pinned by content on Zenodo before its own carving begins, and a "
      "corpus pinned only by generator commit and seed is a reproducible "
      "recipe rather than a content pin. The gate is per corpus, not a "
      "single gate over all of them: the main campaign and the chunk-count "
      "controlled corpus proceed as soon as that corpus's manifest is "
      "deposited, and they do not wait on the planted corpus. The planted "
      "corpus is generated and carved separately, after its own lockfile "
      "has been uploaded as a new version of the same Zenodo record. Its "
      "results are reported in their own rows, with the DOI and date of the "
      "version that pinned them, so no reader has to take on trust that it "
      "was pinned before it was carved.\n\n")

    w("## 2. Metric definitions\n\n")
    w("**Correct sync.** Structural, and fixed here before any held-out "
      "carving. Each original source file's zlib stream is decoded and the "
      "bit offset of every true DEFLATE block header recorded. A restart's "
      "bit offset in the carver's post-gap payload is mapped into that "
      "stream, and:\n\n")
    w("- **correct sync**: the restart begins exactly at a true block "
      "header;\n")
    w("- **false sync**: anything else;\n")
    w("- **unlabelled**: the payload position cannot be mapped "
      "unambiguously. Reported as unlabelled and never guessed.\n\n")
    w("The mapping uses the fact that the payload is made of verbatim stream "
      "bytes, because the carver strips each IDAT's length, type and CRC "
      "before concatenating; the restart's position is located by unique "
      "substring match, and where the bytes are absent from the target "
      "stream the corpus's other source files are searched, since a restart "
      "reading another file's data is a false sync on content. For false "
      "syncs the evaluation also records whether and where the decoder "
      "re-locks onto a true block boundary, and how much output it produced "
      "before doing so.\n\n")
    w("This label reads no decompressed output, no row, no byte agreement "
      "and no taint, so scoring taint against it is not circular. Two "
      "earlier definitions were tried and rejected, and both are retained "
      "only as secondary diagnostics:\n\n")
    w("- *at least one exact row*: circular. A false sync that emits an "
      "exact row is relabelled a correct sync by construction, so the "
      "hypothesis about emission cannot be tested. It also mislabels correct "
      "syncs whose every row was contaminated.\n")
    w("- *whole-tail byte agreement above a threshold*: confounded by dark "
      "image regions, where contamination coincides with the truth. Under "
      "the structural label the two populations overlap completely on the "
      "development cases, a false sync reaching %s per cent agreement and a "
      "correct one falling to %s per cent, so no threshold separates "
      "them.\n\n" % (_fa_max, _ca_min))
    w("**Yield.** The proportion of resolved accepted restarts from which the "
      "rule emits at least one row. A restart that emits nothing has "
      "abstained, not erred, and is never counted as an error.\n\n")
    w("**Emitting-restart precision.** Of the restarts that emit, the "
      "proportion whose entire emitted region is exact against the source. "
      "A single inexact row anywhere in the region makes the restart "
      "incorrect.\n\n")
    w("**Emitted-row precision.** Of the rows emitted, the proportion exact "
      "against the source, in the pixel domain after unfiltering. Filtered-"
      "byte equality is not used: a row can carry byte-exact filtered data "
      "and still decode to wrong pixels.\n\n")
    w("**Unresolved.** A case whose replay does not finish within its "
      "diagnostic cap is unresolved and appears in every denominator. It is "
      "never silently dropped and never counted as either outcome.\n\n")
    w("Zero-event results are reported as an observed count with a bound: "
      "rule of three per row, Wilson per restart. No zero is reported as "
      "\"100 per cent\" on its own.\n\n")

    w("## 3. Hypotheses to be tested on the held-out corpora\n\n")
    w("**H1. No emitted row is inexact.** For every row the rule emits on a "
      "held-out corpus, the row equals the source row in the pixel domain. "
      "This is the invariant the method claims; a single counterexample "
      "refutes it and must be reported as such.\n\n")
    w("**H2. No row emitted from a false sync is inexact.** For every "
      "restart that is not a correct sync under the structural definition "
      "above, every row the rule emits equals the source row in the pixel "
      "domain. Equivalently: a false sync may emit, but it may not emit "
      "anything wrong.\n\n")
    w("H2 is worded this way because the stronger form, *no false sync "
      "produces any emission*, is already refuted on the development cases "
      "and registering it would be registering a known falsehood. The "
      "refutation is recorded here so that the weaker wording cannot be "
      "mistaken for one chosen after seeing held-out results:\n\n")
    if sf_emit:
        for r in sorted(sf_emit, key=lambda r: r["case"]):
            d = st[r["case"]]
            rl = d.get("relock") or {}
            nb = d.get("bits_from_nearest_header", 0)
            w("- development case %d enters %+d %s from the nearest true "
              "block header and emits %s rows, all of them exact. It "
              "re-locks onto the true block grid after %s bytes of output.\n"
              % (r["case"], nb, "bit" if abs(nb) == 1 else "bits",
                 "{:,}".format(r.get("runs_emitted", 0)),
                 "{:,}".format(rl.get("out_before", 0))))
        w("\n")
    w("DEFLATE is only weakly self-synchronising: an entry a few bits from a "
      "true header can decode a short spurious block and then rejoin the "
      "true block structure, after which its output is the real data. Such a "
      "restart is a false sync by position and yet emits correct rows. H2 "
      "therefore tests what matters forensically -- that nothing wrong is "
      "put in front of an examiner -- rather than a positional property the "
      "method never claimed.\n\n")
    w("Both H1 and H2 are empirical and neither is guaranteed: the rule is "
      "not an acceptance test, and a false sync whose output came mostly "
      "from literals would survive it. They are registered precisely because "
      "they could fail. A single counterexample to either refutes it and "
      "must be reported as such.\n\n")
    w("**H3, secondary. A false sync that never re-locks emits nothing.** "
      "Recorded separately because it is the mechanism H2 relies on. Every "
      "false sync in the development cases that emitted had re-locked; the "
      "%d that did not re-lock emitted nothing.\n\n"
      % len([r for r in s_false if not (st[r["case"]].get("relock"))]))
    w("### Observed on the development cases, for reference only\n\n")
    w("These are observations, not targets, and not predictions for the "
      "held-out corpora. They are recorded so that a held-out result cannot "
      "be presented as confirming a figure that was never stated in "
      "advance.\n\n")
    w("| Quantity | Development observation |\n|---|---|\n")
    w("| Resolved cases | %d of %d |\n" % (len(ok), len(rs)))
    w("| Unresolved | %d |\n" % len(unresolved))
    w("| Yield | %d of %d, %.1f per cent [%.1f, %.1f] |\n"
      % (len(emitting), len(ok), 100.0 * len(emitting) / len(ok) if ok else 0,
         ylo, yhi))
    w("| Emitting-restart precision | %d of %d |\n"
      % (len(correct_emitting), len(emitting)))
    w("| Emitted-row precision | %s of %s |\n"
      % ("{:,}".format(rows_exact), "{:,}".format(rows_emitted)))
    w("| Correct syncs (structural) | %d, of which %d emit |\n"
      % (len(s_correct), sum(1 for r in s_correct if emits(r))))
    w("| False syncs (structural) | %d, of which %d emit |\n"
      % (len(s_false), len(sf_emit)))
    w("| Unlabelled | %d |\n" % len(s_unlab))
    w("| Rows emitted from false syncs | %s, inexact %s |\n"
      % ("{:,}".format(sf_rows), "{:,}".format(sf_inexact)))
    w("\nNo threshold is set on yield. A lower held-out yield is a finding "
      "about the data, not a failure of the method, and will be reported as "
      "such.\n\n")

    w("## 4. Development cases, excluded from held-out claims\n\n")
    w("The rule, its two taint domains and the restart census were all "
      "developed while examining these %d cases. Every number measured on "
      "them is a development number. They are listed so that their exclusion "
      "is checkable rather than asserted.\n\n" % len(rs))
    w("| Case | Corpus | Image | Status | Sync | Emits |\n")
    w("|---|---|---|---|---|---|\n")
    for r in rs:
        img = r.get("image") or ""
        img = "/".join(img.replace("\\", "/").split("/")[-3:])
        if r.get("status") == "ok":
            sync = slabel(r) or "unlabelled"
            if sync == "false" and relock_clean(r):
                sync = "false (re-locks, 0 B spurious)"
            em = "yes" if emits(r) else "no"
        else:
            sync = em = "--"
        w("| %d | %s | `%s` | %s | %s | %s |\n"
          % (r.get("case", -1), r.get("corpus", "?"), img,
             r.get("status", "?"), sync, em))
    w("\nCases marked unresolved did not finish their replay within the "
      "diagnostic cap. They are development cases regardless.\n")

    with open(a.out, "w", encoding="utf-8") as f:
        f.writelines(L)
    print("wrote %s (%d bytes)" % (a.out, os.path.getsize(a.out)))
    print("  resolved %d, unresolved %d, emitting %d, rows %d/%d"
          % (len(ok), len(unresolved), len(emitting), rows_exact,
             rows_emitted))
    print("  structural: correct %d, false %d (%d emit, %d inexact rows), "
          "unlabelled %d"
          % (len(s_correct), len(s_false), len(sf_emit), sf_inexact,
             len(s_unlab)))
    if dirty:
        print("  WARNING: dirty tree; commit and regenerate before depositing")
    return 0


if __name__ == "__main__":
    sys.exit(main())
