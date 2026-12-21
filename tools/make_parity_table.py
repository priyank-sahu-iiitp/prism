r"""Generate tab:parity -- every non-destructive result in one table.

Reassembly of intact fragmented files is not a contribution of this paper. It
is shown once, here, to establish that the carver is at least the equal of the
prior carver on the problem that carver was built for, so that the
destructive results stand on a comparable footing rather than on a weaker
implementation. The table therefore reports the places we lose as plainly as
the places we win: the few-chunk slice of the extension corpus, where we
recover 1 file in 81 against Hilgert's 16, is a row in the table rather than a
remark under it.

Every number comes from the same records the other tables use: the frozen
campaign where a pair was re-carved, the verified archive otherwise, split
exactly as tools/old_vs_new.py splits them.

Self-check: python tools/make_parity_table.py --self-check
"""
import argparse
import csv
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from numfmt import ci as cistr                       # noqa: E402
from make_tables import wilson                       # noqa: E402
from make_corpus_tables import cell                  # noqa: E402
from plainwords import corpus as plain_corpus        # noqa: E402
import make_chunkslice as CS                         # noqa: E402

REAL = "J:/synthpng/03-evaluation-evidence/real_sweep_5tool_full_table.csv"
OUT = ("../paper-journal/generated-campaign/"
       "tab-parity.tex")

TOOLS = ("synthpng", "hilgert", "scalpel3")
DASH = "--"          # the carver was not run on this corpus
ALLOC = [(512, r"512\,B"), (4096, r"4\,KiB"), (8192, r"8\,KiB"),
         (16384, r"16\,KiB"), (32768, r"32\,KiB"), (65536, r"64\,KiB")]


def reorder(s):
    """Non-destructive scenarios: every byte of the file is still on the disk.

    The reference dataset names its destructive scenarios with 'missing'; the
    derived and sweep corpora name their non-destructive ones with 'reorder'.
    """
    return "missing" not in s


def only_reorder(s):
    return "reorder" in s


def ci(k, n):
    return cistr(*wilson(k, n)) if n else DASH


def grp(n):
    return "{:,}".format(int(n)).replace(",", "{,}")


def bf(v, on):
    v = grp(v) if isinstance(v, int) else v
    return (r"\textbf{%s}" % v) if on else "%s" % v


def row(label, n, done, fps, indent=0, best=True):
    """One line. `done` and `fps` map tool -> count or None for 'not run'."""
    cells = [("\\quad " * indent) + label, grp(n) if n else DASH]
    live = [v for v in done.values() if v is not None]
    top = max(live) if (live and best) else None
    for t in TOOLS:
        k = done.get(t)
        if k is None:
            cells += [DASH, DASH]
        else:
            cells += [bf(k, k == top), ci(k, n)]      # bf() groups thousands
    for t in TOOLS:
        f = fps.get(t)
        cells.append(DASH if f is None else
                     bf(f, f == min(x for x in fps.values()
                                    if x is not None) and best))
    # str() on a plain int would drop the separator; bf() is the only path
    return " & ".join(cells) + r" \\"


def group(title, span=11):
    return r"\multicolumn{%d}{l}{\textit{%s}}\\" % (span, title)


def real_corpus():
    """Per-tool verdict counts for the 471 fragmented real PNGs."""
    done = {t: 0 for t in ("synthpng", "hilgert")}
    fp = {t: 0 for t in ("synthpng", "hilgert")}
    n = 0
    with open(REAL, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            n += 1
            for t in done:
                v = (r.get(t) or "").upper()
                if v == "COMPLETE":
                    done[t] += 1
                elif v == "FP":
                    fp[t] += 1
    # scalpel3 was never run on this corpus; it is not a zero
    done["scalpel3"] = None
    fp["scalpel3"] = None
    return n, done, fp


def chunk_slices():
    """The extension corpus split at the break in its chunk-count distribution.

    Only ours and hilgert have per-image evidence for this corpus; the archive
    run that gives scalpel3 its corpus total kept no per-image rows, so its
    cells are 'not run' rather than zero.
    """
    rows = CS.manifest()
    _n, _secs, bad = CS.verify(rows)
    if bad:
        raise SystemExit("manifest chunk counts disagree with the sources: %s"
                         % bad[:3])
    low_max, high_min, _counts = CS.groups(rows)
    ours, _ = CS.completed(CS.OURS, "synthpng")
    theirs, _ = CS.completed(CS.THEIRS, "hilgert")
    out = []
    for lab, pick in ((r"%d data blocks or more" % high_min,
                       lambda c: c >= high_min),
                      (r"%d data blocks or fewer" % low_max,
                       lambda c: c <= low_max)):
        keys = {k for k, (_s, c) in rows.items() if pick(c)}
        out.append((lab, len(keys),
                    {"synthpng": len(keys & ours),
                     "hilgert": len(keys & theirs),
                     "scalpel3": None}))
    return out


def build():
    rows, srcs = [], set()
    tot = {t: 0 for t in TOOLS}
    tot_fp = {t: 0 for t in TOOLS}
    tot_n = 0

    def three(corpus, keep):
        vs = {t: cell(corpus, t, keep) for t in TOOLS}
        for v in vs.values():
            srcs.add(v["src"])
        return vs

    # --- reference dataset, the fifteen scenarios that destroy nothing
    vs = three("reference-reorder", reorder)
    n = vs["synthpng"]["truths"]
    rows.append(group(plain_corpus("reference-reorder")
                      + ": every byte is still on the disk "
                        "(15 layouts, 750 test disks)"))
    rows.append(row("Reordered, interleaved and filler-separated", n,
                    {t: vs[t]["complete"] for t in TOOLS},
                    {t: vs[t]["fp"] for t in TOOLS}))
    for t in TOOLS:
        tot[t] += vs[t]["complete"]
        tot_fp[t] += vs[t]["fp"]
    tot_n += n

    # --- extension corpus, whole and sliced by data-chunk count
    vs = three("extension", None)
    n = vs["synthpng"]["truths"]
    rows.append(r"\midrule")
    rows.append(group(plain_corpus("extension")
                      + ": 450 test disks"))
    rows.append(row("All of this set", n,
                    {t: vs[t]["complete"] for t in TOOLS},
                    {t: vs[t]["fp"] for t in TOOLS}))
    for lab, sn, done in chunk_slices():
        rows.append(row(lab, sn, done, {t: None for t in TOOLS}, indent=1))
    for t in TOOLS:
        tot[t] += vs[t]["complete"]
        tot_fp[t] += vs[t]["fp"]
    tot_n += n

    # --- the real corpus: fragmented in order, not damaged and not permuted
    rn, done, fp = real_corpus()
    rows.append(r"\midrule")
    rows.append(group(plain_corpus("real")
                      + ": 471 PNGs cut into three pieces in order, "
                        "separated by random filler"))
    rows.append(row("All five sources", rn, done, fp))
    srcs.add("real_sweep_5tool_full_table.csv")

    # --- derived corpus, reordered only
    vs = three("derived-reorder", only_reorder)
    n = vs["synthpng"]["truths"]
    rows.append(r"\midrule")
    rows.append(group(plain_corpus("derived-reorder")
                      + ": 300 test disks, two to four pieces"))
    rows.append(row("Two to four pieces", n,
                    {t: vs[t]["complete"] for t in TOOLS},
                    {t: vs[t]["fp"] for t in TOOLS}))
    for t in TOOLS:
        tot[t] += vs[t]["complete"]
        tot_fp[t] += vs[t]["fp"]
    tot_n += n

    # --- the sweep's reorder columns; its destructive column is an RQ4 result
    rows.append(r"\midrule")
    rows.append(group("Cluster-size test, shuffled layouts only"))
    for unit, label in ALLOC:
        vs = three("alloc-%d" % unit, only_reorder)
        n = vs["synthpng"]["truths"]
        rows.append(row(label, n,
                        {t: vs[t]["complete"] for t in TOOLS},
                        {t: vs[t]["fp"] for t in TOOLS}, indent=1))
        for t in TOOLS:
            tot[t] += vs[t]["complete"]
            tot_fp[t] += vs[t]["fp"]
        tot_n += n

    rows.append(r"\midrule")
    rows.append(row(r"\textbf{All of the above except the real PNGs}",
                    tot_n, tot, tot_fp))
    return rows, srcs, tot_n, tot, tot_fp


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=OUT)
    ap.add_argument("--self-check", action="store_true")
    a = ap.parse_args()
    if a.self_check:
        return self_check()
    rows, srcs, tot_n, tot, tot_fp = build()
    src = ("%s; reassembly is reported as parity, not as a contribution. "
           "Completion counts pixel-exact recoveries; the false-positive "
           "columns count distinct non-matching outputs over the whole "
           "corpus, so they are not sliced. '%s' means the carver was not run "
           "on that corpus, which is not a zero: Scalpel3 never ran on the "
           "real PNGs, and the archive run behind its extension total kept "
           "no per-image rows, so it cannot be sliced by chunk count. The "
           "total excludes the real PNGs for that reason."
           % (" ".join(sorted(srcs)), DASH))
    body = ("%% GENERATED by tools/make_parity_table.py -- do not edit.\n"
            "%% table   : tab:parity\n"
            "%% sources : %s\n" % src) + "\n".join(rows) + "\n"
    with open(a.out, "w", encoding="utf-8", newline="\n") as f:
        f.write(body)
    print("tab-parity.tex  n=%d  ours=%d hilgert=%d scalpel3=%d  "
          "fp %d/%d/%d" % (tot_n, tot["synthpng"], tot["hilgert"],
                           tot["scalpel3"], tot_fp["synthpng"],
                           tot_fp["hilgert"], tot_fp["scalpel3"]))
    return 0


def self_check():
    # a carver that was not run prints a dash, and never wins the bolding
    r = row("x", 10, {"synthpng": 9, "hilgert": 10, "scalpel3": None},
            {"synthpng": 1, "hilgert": 2, "scalpel3": None})
    assert r.count(DASH) == 3, r   # complete, CI and false positives
    assert r"\textbf{10}" in r and r"\textbf{9}" not in r, r
    assert r"\textbf{1}" in r, "fewest false positives is the win"
    # a slice row carries no false-positive cells
    s = row("y", 81, {"synthpng": 1, "hilgert": 16, "scalpel3": None},
            {t: None for t in TOOLS}, indent=1)
    assert s.startswith(r"\quad y"), s
    assert s.count(DASH) == 5, s   # scalpel3's pair plus three FP cells
    # losing is shown, not hidden: the few-chunk row must not bold ours
    assert r"\textbf{16}" in s and r"\textbf{1}" not in s, s
    assert ci(0, 0) == DASH
    print("self-check OK: a carver that was not run is a dash and not a zero, "
          "and the slice where we lose bolds the other carver")
    return 0


if __name__ == "__main__":
    sys.exit(main())
