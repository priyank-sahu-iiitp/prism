r"""Generate fig-cascade.tex from records.

Four bars, replacing the old three. The old middle bar was "26 of 53 restarts
reproduce the original", hand-typed in three places as 49.1 per cent; it is
superseded and does not appear here.

  1  complete-file precision          complete / (complete + false positive),
                                      synthpng on the reference dataset
  2  emitted-row precision, dev       runs_exact / runs_emitted over the 53
                                      development cases
  3  emitted-row precision, held out  the same over the 31 held-out cases of
                                      the chunk-count control corpus
  4  legacy-emission row precision    rows_exact / n_rows, held out: what the
                                      old rule placed before `runs` trimmed it

Bars 2 and 3 are the `runs` emission rule, which is the frozen rule. Bar 4 is
the rule it replaced, on the same held-out data, which is why they are
comparable at all.

Self-check: python tools/make_cascade.py --self-check
"""
import argparse
import glob
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from numfmt import ci as cistr, pct as pctstr, rhu  # noqa: E402
from make_tables import wilson                  # noqa: E402
from old_vs_new import ARCHIVE_MAP, campaign     # noqa: E402
from fp_withhold_posthoc import analyse          # noqa: E402

CAMPAIGN = "J:/synthpng/07-campaign"
REFS = ("reference-reorder", "reference-destructive")

DEV = "J:/synthpng/03-evaluation-evidence/taint_pixel_v2/taint_*.json"
HELD_W = "I:/synthpng-outputs-550/struct39/taint-out/taint_*.json"
HELD = "J:/synthpng/07-campaign/heldout/taint/records/*.json"

BAR_MM = 64.6          # width of a full 100 per cent bar
OUT = "../paper-journal/fig-cascade.tex"


def sum_taint(pattern, keys):
    tot = dict.fromkeys(keys, 0)
    n = 0
    for f in sorted(glob.glob(pattern)):
        j = json.load(open(f, encoding="utf-8"))
        n += 1
        for k in keys:
            v = j.get(k)
            if isinstance(v, (int, float)):
                tot[k] += v
    if not n:
        raise SystemExit("no taint records at %s" % pattern)
    tot["_n"] = n
    return tot


def bars():
    """The four (label, sublabel, k, n) in drawing order."""
    out = []

    # The complete-file precision bar is GONE. Complete-file results now appear
    # in exactly two places in the paper -- the chunk-count contrast table and
    # Appendix A -- and a precision bar over files emitted as complete is a
    # complete-file result in the middle of the row-correctness figure. The
    # computation is kept in complete_bar() so the note can still cite it.

    # 2, 3 -- the frozen emission rule, fitted cases then held-out cases.
    dev = sum_taint(DEV, ("runs_emitted", "runs_exact", "n_rows", "rows_exact"))
    hel = sum_taint(HELD, ("runs_emitted", "runs_exact", "n_rows", "rows_exact"))
    # The 39 accepted restarts whose rows were all withheld. The old rule had
    # no reason to withhold anything, so its bar is counted over all 70.
    helw = sum_taint(HELD_W, ("runs_emitted", "runs_exact", "n_rows",
                              "rows_exact"))
    assert helw["runs_emitted"] == 0 and helw["rows_exact"] == 0, helw
    out.append(("Rows output, development cases",
                "%s of %s are correct" % (fmt(dev["runs_exact"]),
                                              fmt(dev["runs_emitted"])),
                dev["runs_exact"], dev["runs_emitted"]))
    out.append(("Rows output, held-out corpus",
                "%s of %s are correct" % (fmt(hel["runs_exact"]),
                                              fmt(hel["runs_emitted"])),
                hel["runs_exact"], hel["runs_emitted"]))

    # 4 -- the rule `runs` replaced, on the same held-out data.
    out.append(("Rows output by the old rule, held out",
                "%s of %s are correct" % (fmt(hel["rows_exact"]),
                                              fmt(hel["n_rows"]
                                                  + helw["n_rows"])),
                hel["rows_exact"], hel["n_rows"] + helw["n_rows"]))
    return out


def complete_bar():
    """The retired complete-file precision bar, kept for the note only.

    Not drawn: see bars(). Returns (matched, emitted_as_complete).
    """
    c = f = 0
    for corpus in ("reference-reorder", "reference-destructive"):
        v = campaign(corpus, "synthpng", ARCHIVE_MAP[corpus][1])
        c += v["complete"]
        f += v["fp"]
    return c, c + f


def fmt(n):
    return "{:,}".format(int(n))


def draw(bs):
    """The tikzpicture body. One bar per 15 mm, blue part then orange part."""
    L = []
    for i, (label, sub, k, n) in enumerate(bs):
        top = -6 - 15 * i
        y = top - 7
        pct = 100.0 * k / n if n else 0.0
        w = BAR_MM * pct / 100.0
        L.append("%%%% bar %d" % (i + 1))
        L.append(r"\node[lbl,anchor=west] at (0,%.1f)   {%s};" % (top, label))
        L.append(r"\node[sub,anchor=west] at (0,%.1f) {%s};" % (top - 3.2, sub))
        L.append(r"\node[good,anchor=west,minimum width=%.1fmm,"
                 r"minimum height=4.6mm] at (0,%.1f) {};" % (w, y))
        if n - k:
            L.append(r"\node[bad,anchor=west,minimum width=%.1fmm,"
                     r"minimum height=4.6mm] at (%.1f,%.1f) {};"
                     % (BAR_MM - w, w, y))
        L.append(r"\node[pct,anchor=west] at (67.5,%.1f) {%s\%%};"
                 % (y, rhu(pct, 1)))
        # No interval is drawn. Every bar of this figure is a count of rows,
        # and the rows of one recovered file are not independent, so a Wilson
        # interval over them would read as stronger evidence than the data
        # carry. The counts and their denominators are on the figure instead.
        L.append("")
    bot = -6 - 15 * (len(bs) - 1) - 10.2
    L.append(r"%% shared baseline")
    L.append(r"\draw[black!35,line width=.3pt,densely dotted] (66,-10.4) -- "
             r"(66,%.1f);" % bot)
    L.append(r"\node[note,anchor=east] at (66,%.1f) "
             r"{each bar is 100 per cent of its own row};" % (bot - 2.8))
    return "\n".join(L)


HEAD = r"""%% GENERATED by tools/make_cascade.py from per-output and per-case
%% records -- do not edit by hand. The superseded "26 of 53 / 49.1 per cent"
%% restart bar is gone; bars 2 and 3 are the frozen `runs` emission rule on
%% fitted then held-out cases, and bar 4 is the rule it replaced on the same
%% held-out data. Blue with diagonal hatching matches the source, orange with
%% cross-hatching does not. Single column, 80 mm.
\begin{figure}[pos=t]
\centering
\begin{tikzpicture}[x=1mm,y=1mm,
  font=\scriptsize,
  good/.style ={draw=cData,line width=.5pt,fill=cData!12,
                postaction={pattern=north east lines,pattern color=cData!45}},
  bad/.style  ={draw=cGone,line width=.5pt,fill=cGone!14,
                postaction={pattern=crosshatch,pattern color=cGone!55}},
  lbl/.style  ={font=\scriptsize,inner sep=0pt},
  sub/.style  ={font=\tiny,color=cNote,inner sep=0pt},
  pct/.style  ={font=\scriptsize\bfseries,inner sep=0pt},
  ci/.style   ={draw=black!60,line width=.45pt},
  note/.style ={font=\tiny,color=cNote}]

"""

TAIL = r"""
\end{tikzpicture}
\caption{%s}
\label{fig:cascade}
\end{figure}
"""

def posthoc_note(c, f):
    """Why bar 1 is not the draft's 97.9 per cent, with the counterfactual.

    POST-HOC: the carver wrote this output; nothing here was withheld. The
    figure is what the records say would have been counted had output from a
    memory-cap-stopped carve been withheld.
    """
    rep = analyse(CAMPAIGN, list(REFS))
    kept_fp = sum(b["if_cap_stops_withheld"]["fp"] for b in rep["corpora"])
    lost_c = sum(b["withheld"]["complete"] for b in rep["corpora"])
    cap = sum(b["cap_stopped_images"] for b in rep["corpora"])
    k2, n2 = c - lost_c, c - lost_c + kept_fp
    lo, hi = wilson(k2, n2)
    return (r" \textit{Note.} Complete-file precision, which earlier drafts "
            r"drew as a fourth bar here and which is no longer shown, is "
            r"%s per cent, not the "
            r"%s per cent of those drafts, because the frozen campaign "
            r"records %s non-matching complete outputs against the %s of the "
            r"archive run. %s of them come from the %s images whose carve "
            r"stopped at the memory cap. Post-hoc, had that output been "
            r"withheld, it would read %s per cent %s, "
            r"%s of %s; the carver did not do this and the method does not "
            r"claim it."
            % (pctstr(c, f), "97.9", fmt(f - c), fmt(28),
               fmt(f - c - kept_fp), fmt(cap), pctstr(k2, n2), cistr(lo, hi),
               fmt(k2), fmt(n2)))


CAPTION = (r"\textbf{F2.}~How many of the rows PRISM writes out are "
           r"correct, and how many the rule it replaced got right on the "
           r"same data. Blue is correct, orange is wrong. The old-rule bar "
           r"covers all 70 accepted restarts on the held-out corpus, "
           r"including the 39 the current rule wrote nothing from, because "
           r"the old rule withheld nothing. No interval is drawn: the rows "
           r"of one recovered file are not independent of one another.")


def self_check():
    lo, hi = wilson(1315, 1343)
    assert "%.1f" % (100.0 * 1315 / 1343) == "97.9"
    assert "%.1f" % lo == "97.0" and "%.1f" % hi == "98.6", (lo, hi)
    assert fmt(18181) == "18,181"
    # a bar at 100 per cent draws no orange part at all
    body = draw([("x", "y", 10, 10)])
    assert "bad,anchor" not in body, body
    body = draw([("x", "y", 9, 10)])
    assert "bad,anchor" in body
    print("self-check OK: Wilson reproduces the published top bar, "
          "a 100 per cent bar draws no wrong part")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=OUT)
    ap.add_argument("--self-check", action="store_true")
    a = ap.parse_args()
    if a.self_check:
        return self_check()
    bs = bars()
    tex = HEAD + draw(bs) + TAIL % CAPTION
    with open(a.out, "w", encoding="utf-8", newline="\n") as f:
        f.write(tex)
    for label, sub, k, n in bs:
        # an interval is printed only where the unit is a file or a disk.
        # Rows inside one recovered file are not independent, so no interval
        # is quoted over a row count anywhere, not even on the console.
        rowbar = "row" in label.lower()
        ci = "" if rowbar else cistr(*wilson(k, n))
        print("  %-46s %7s/%-7s %6s%% %s"
              % (label, fmt(k), fmt(n), pctstr(k, n), ci))
    print("written to %s" % a.out)


if __name__ == "__main__":
    main()
