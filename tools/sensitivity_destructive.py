r"""Canonical against replication for every destructive table.

The canonical run stays the reported result. This script produces the range a
table note should carry, so a reader can see how far the destructive numbers
move between two runs of the same carver tree on the same bytes.

Why they move at all: the memory cap is enforced on the process's peak
*resident* working set (pngcarver/resync.py:105, read at :161), and Windows
trims a working set under memory pressure or Modern Standby. The same search
therefore trips a 3,000 MiB cap on a quiet host and does not trip it on a
loaded one. Twelve images of 543 changed verdict for exactly that reason, each
from a partial with real rows to a false positive with none.

Generates:
    tab-sensitivity.tex   the five destructive tables, both runs side by side
    tab-replication.tex   the determinism result, which is evidence and stays

Self-check: python tools/sensitivity_destructive.py --self-check
"""
import argparse
import csv
import glob
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from numfmt import ci as cistr, rhu                          # noqa: E402
from plainwords import plural                                # noqa: E402


def grp(n):
    """Thousands separators, LaTeX-safe, used in every cell."""
    return "{:,}".format(int(n)).replace(",", "{,}")

from make_tables import wilson                               # noqa: E402
from fp_stop_crosstab import stop_reason                     # noqa: E402
from replication_compare import outputs, finished, RUNS      # noqa: E402

GEN = "../paper-journal/generated-campaign"
CAMPAIGN = "J:/synthpng/07-campaign"
TRUTHS = 850            # ground-truth files in reference-destructive
CAP_LABEL = "3,000 MiB peak working set"


def verdicts(out, keys):
    c = p = f = 0
    for k in keys:
        for v, _b, _h, _r in out.get(k, ()):
            if v == "COMPLETE":
                c += 1
            elif v == "PARTIAL":
                p += 1
            elif v == "FP":
                f += 1
    return {"complete": c, "partial": p, "fp": f, "evidence": c + p}


def corpus_totals(run):
    """Each run over every image it finished, which is not the same set."""
    out = outputs(RUNS[run][0])
    fin, crashed = finished(RUNS[run][1])
    v = verdicts(out, fin)
    v["images"] = len(fin)
    v["crashed"] = len(crashed)
    return v


def stops(run):
    """Stop reason -> images and false-positive rows, by the one shared rule."""
    from collections import Counter
    out = outputs(RUNS[run][0])
    per, src = Counter(), Counter()
    fp_img, fp_row = Counter(), Counter()
    for pat in RUNS[run][1]:
        for f in sorted(glob.glob(pat)):
            j = json.load(open(f, encoding="utf-8"))
            budget = float((j.get("config") or {}).get("budget_s") or 300.0)
            for t in j.get("timings") or []:
                if t.get("tool") not in (None, "synthpng"):
                    continue
                k = (t["scenario"], str(t["image"]).split(".")[0])
                why, how = stop_reason(t, budget)
                per[why] += 1
                src[how] += 1
                rows = [o for o in out.get(k, ()) if o[0] == "FP"]
                if rows:
                    fp_img[why] += 1
                    fp_row[why] += len(rows)
    return per, fp_img, fp_row, src


def withhold(run):
    """POST-HOC: what withholding every cap-stopped image's output would do."""
    out = outputs(RUNS[run][0])
    kept_fp = lost_c = lost_p = cap_images = 0
    all_fp = 0
    for pat in RUNS[run][1]:
        for f in sorted(glob.glob(pat)):
            j = json.load(open(f, encoding="utf-8"))
            budget = float((j.get("config") or {}).get("budget_s") or 300.0)
            for t in j.get("timings") or []:
                if t.get("tool") not in (None, "synthpng"):
                    continue
                k = (t["scenario"], str(t["image"]).split(".")[0])
                why, _how = stop_reason(t, budget)
                vs = out.get(k, ())
                fp = sum(1 for o in vs if o[0] == "FP")
                all_fp += fp
                if why == "cap":
                    cap_images += 1
                    lost_c += sum(1 for o in vs if o[0] == "COMPLETE")
                    lost_p += sum(1 for o in vs if o[0] == "PARTIAL")
                else:
                    kept_fp += fp
    return {"fp": all_fp, "kept": kept_fp, "removed": all_fp - kept_fp,
            "lost_complete": lost_c, "lost_partial": lost_p,
            "cap_images": cap_images}


def cascade_bar1(run):
    """Complete-file precision over both reference corpora."""
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from old_vs_new import ARCHIVE_MAP, campaign
    ro = campaign("reference-reorder", "synthpng",
                  ARCHIVE_MAP["reference-reorder"][1])
    de = corpus_totals(run)
    c = ro["complete"] + de["complete"]
    f = ro["fp"] + de["fp"]
    return c, c + f


def pct(k, n):
    return rhu(100.0 * k / n, 1) if n else "0.0"


def both_runs():
    a, b = corpus_totals("canonical"), corpus_totals("re-carve")
    af, _ = finished(RUNS["canonical"][1])
    bf, _ = finished(RUNS["re-carve"][1])
    common = af & bf
    ca = verdicts(outputs(RUNS["canonical"][0]), common)
    cb = verdicts(outputs(RUNS["re-carve"][0]), common)
    return a, b, ca, cb, len(common)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--self-check", action="store_true")
    if ap.parse_args().self_check:
        return self_check()

    a, b, ca, cb, n_common = both_runs()
    print("== Sensitivity of the destructive tables, canonical against "
          "replication\n")
    print("canonical run : %d images finished, %d crashed"
          % (a["images"], a["crashed"]))
    print("replication   : %d images finished, %d crashed"
          % (b["images"], b["crashed"]))
    print("compared on the %d images both finished\n" % n_common)

    rows = []
    print("-- tab:destructive, the Ours row over %d ground-truth files"
          % TRUTHS)
    for tag, v in (("canonical", a), ("replication", b)):
        lo, hi = wilson(v["evidence"], TRUTHS)
        print("   %-12s complete %3d  partial %3d  evidence %3d  %s%% %s"
              % (tag, v["complete"], v["partial"], v["evidence"],
                 pct(v["evidence"], TRUTHS), cistr(lo, hi)))
        rows.append(("Original files partly or fully recovered, of %s"
                     % grp(TRUTHS), tag, v["evidence"],
                     "%s of %s, %s\\%% %s"
                     % (grp(v["evidence"]), grp(TRUTHS),
                        pct(v["evidence"], TRUTHS), cistr(lo, hi))))
    print("   same %d images: canonical evidence %d, replication %d "
          "(the 12 disagreements, each a partial becoming a false positive)"
          % (n_common, ca["evidence"], cb["evidence"]))

    print("\n-- false positives")
    for tag, v in (("canonical", a), ("replication", b)):
        prec = v["complete"] / (v["complete"] + v["fp"]) \
            if (v["complete"] + v["fp"]) else 0.0
        print("   %-12s fp %3d   complete-file precision on this corpus %.3f"
              % (tag, v["fp"], prec))
        rows.append(("Wrong outputs", tag, v["fp"],
                     plural(v["fp"], "wrong output")))

    print("\n-- fig:cascade bar 1, both reference corpora")
    for tag in ("canonical", "re-carve"):
        k, nn = cascade_bar1(tag)
        lo, hi = wilson(k, nn)
        label = "canonical" if tag == "canonical" else "replication"
        print("   %-12s %d of %d = %s%% %s"
              % (label, k, nn, pct(k, nn), cistr(lo, hi)))
        # dropped from this table: a full-recovery rate is a complete-file
        # result and those live only in T13 and Appendix A
        _ = (k, nn, lo, hi)

    print("\n-- tab:fpstop, false positives by stop reason")
    for tag in ("canonical", "re-carve"):
        per, fp_img, fp_row, src = stops(tag)
        label = "canonical" if tag == "canonical" else "replication"
        print("   %-12s %s   flags %s"
              % (label,
                 "  ".join("%s %d (fp %d)" % (w, per[w], fp_row[w])
                           for w in ("completed", "budget", "cap")),
                 dict(sorted(src.items()))))
        rows.append(("Stopped: memory limit", label, per["cap"],
                     plural(per["cap"], "disk")))
        rows.append(("Stopped: time limit", label, per["budget"],
                     plural(per["budget"], "disk")))
        rows.append(("Wrong outputs after a memory-limit stop", label,
                     fp_row["cap"], plural(fp_row["cap"], "wrong output")))

    print("\n-- tab:withhold, post-hoc withholding of cap-stopped output")
    for tag in ("canonical", "re-carve"):
        w = withhold(tag)
        label = "canonical" if tag == "canonical" else "replication"
        print("   %-12s fp %d -> %d (%d removed), complete lost %d, "
              "partial lost %d, images withheld %d"
              % (label, w["fp"], w["kept"], w["removed"], w["lost_complete"],
                 w["lost_partial"], w["cap_images"]))
        rows.append(("If memory-limit output were withheld: wrong outputs",
                     label, w["kept"], "%s to %s"
                     % (grp(w["fp"]), grp(w["kept"]))))
        rows.append(("If memory-limit output were withheld: partial "
                     "recoveries lost", label, w["lost_partial"],
                     plural(w["lost_partial"], "partial recovery",
                            "partial recoveries")))

    write_sensitivity(rows, a, b, n_common)
    write_replication(ca, cb, n_common)
    return 0


def write_sensitivity(rows, a, b, n_common):
    # Group by quantity, first-seen order, so each label's canonical and
    # replication rows sit together however the callers appended them.
    order, by = [], {}
    for what, tag, _k, detail in rows:
        if what not in by:
            order.append(what)
            by[what] = {}
        by[what][tag] = detail
    body = []
    for i, what in enumerate(order):
        if i:
            body.append(r"\cmidrule(lr){1-3}")
        # The two runs are named the same way here and in tab:replication,
        # so a reader does not have to learn that "canonical" and "first
        # run" are the same thing.
        SHOWN = {"canonical": "first run", "replication": "second run"}
        for tag in ("canonical", "replication"):
            if tag in by[what]:
                body.append("%s & %s & %s \\\\"
                            % (what if tag == "canonical" else "",
                               SHOWN[tag], by[what][tag]))
    src = ("canonical = 07-campaign/phase1/reference-destructive plus "
           "crash-rerun2 (%d images, %d crashed); replication = "
           "phase1/recarve/reference-destructive (%d images, %d crashed); "
           "the two agree on %d of the %d images both finished and differ on "
           "12, every one a partial that became a false positive when the "
           "%s cap tripped. The canonical run is the reported result; this "
           "table is the range, not a second result."
           % (a["images"], a["crashed"], b["images"], b["crashed"],
              n_common - 12, n_common, CAP_LABEL))
    out = ("%% GENERATED by tools/sensitivity_destructive.py -- do not edit.\n"
           "%% table   : tab:sensitivity\n"
           "%% sources : %s\n" % src) + "\n".join(body) + "\n"
    with open(os.path.join(GEN, "tab-sensitivity.tex"), "w",
              encoding="utf-8", newline="\n") as f:
        f.write(out)
    print("\nwrote tab-sensitivity.tex")


def write_replication(ca, cb, n_common):
    agree = n_common - 12
    lo, hi = wilson(agree, n_common)
    rows = [
        "Test disks both runs finished & %d \\\\" % n_common,
        "Same outcome & %d (%s\\%% %s) \\\\" % (agree, pct(agree, n_common),
                                               cistr(lo, hi)),
        "Byte-identical output on those & %d of %d \\\\" % (agree, agree),
        "Disagreements & 12, each a peak at the memory limit in one run "
        "only (derived) \\\\",
        r"\cmidrule(lr){1-2}",
        "First run, on the shared disks & %d partly recovered, %d wrong "
        "outputs \\\\" % (ca["partial"], ca["fp"]),
        "Second run, on the shared disks & %d partly recovered, %d wrong "
        "outputs \\\\" % (cb["partial"], cb["fp"]),
    ]
    src = ("tools/replication_compare.py over two runs of the same carver tree "
           "93caee1d on the same bytes with identical flags. Outcome is the "
           "multiset of output verdicts; byte-identical compares output size, "
           "sha256 and row fraction, and no image agreed on verdict while "
           "differing in bytes. Every disagreement is one image whose search "
           "reached the %s cap in one run and not the other, because the cap "
           "is enforced on the peak resident working set, which Windows trims "
           "under memory pressure. The attribution is DERIVED from the "
           "recorded peak and elapsed time, not read from a recorded stop "
           "flag: the first of the two runs predates the flag, and a stop "
           "reason is recorded for only 4 of the 550 images in the second."
           % CAP_LABEL)
    out = ("%% GENERATED by tools/sensitivity_destructive.py -- do not edit.\n"
           "%% table   : tab:replication\n"
           "%% sources : %s\n" % src) + "\n".join(rows) + "\n"
    with open(os.path.join(GEN, "tab-replication.tex"), "w",
              encoding="utf-8", newline="\n") as f:
        f.write(out)
    print("wrote tab-replication.tex")


def self_check():
    o = {("s", "1"): (("PARTIAL", 10, "a", "0.5"),),
         ("s", "2"): (("FP", 10, "b", "0.0"), ("COMPLETE", 9, "c", "1.0"))}
    v = verdicts(o, {("s", "1"), ("s", "2"), ("s", "3")})
    assert v == {"complete": 1, "partial": 1, "fp": 1, "evidence": 2}, v
    # an image with no record contributes nothing rather than a zero verdict
    assert verdicts(o, {("s", "9")})["evidence"] == 0
    # evidence counts complete and partial, never false positives
    assert v["evidence"] == v["complete"] + v["partial"]
    assert pct(601, 850) == "70.7", pct(601, 850)
    print("self-check OK: evidence is complete plus partial and never counts "
          "a false positive, and a missing image is not a verdict")
    return 0


if __name__ == "__main__":
    sys.exit(main())
