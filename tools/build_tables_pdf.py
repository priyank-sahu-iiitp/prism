r"""Assemble every generated table and data figure into one standalone PDF.

Reading material, not a draft: each entry gets its caption, the table itself,
and a source line naming the records it came from. main.tex is never opened
for writing and nothing here is \input by it.

Entries that depend on reference-destructive carry a visible PROVISIONAL
banner. The re-carve replaces those numbers; re-run this script afterwards
with --final to drop the banner.

Self-check: python tools/build_tables_pdf.py --self-check
"""
import argparse
import os
import re
import subprocess
import sys

PAPER = "../paper-journal"
GEN = PAPER + "/generated-campaign"
OUT = PAPER + "/tables.tex"

# file, kind, caption, colspec, header rows
# kind: body    -- a tabular body; wrap it
#       tabular -- a complete tabular; wrap in table only
#       full    -- a complete table/figure environment; emit as is
B = "body"
T = "tabular"
F = "full"

DEPENDS = {"tab-destructive.tex", "tab-pr.tex",
           "tab-refdestr-scenario.tex", "tab-fp-stop.tex",
           "fig-cascade"}

HDR_STRATA = (r"\textbf{Pieces} & \textbf{Files} & \shortstack{\textbf{Fully}\\\textbf{recovered}} & \textbf{95\% CI} & \shortstack{\textbf{Fully}\\\textbf{recovered}} & \textbf{95\% CI} \\"
              "\n" + r"\midrule")

# A plain string is a section heading; a five-tuple is an entry. The order is
# the paper's research questions, not the order the tables were written: the
# contribution is recovery past overwritten data, and reassembly of intact
# fragments appears once, near the end, as parity.
ENTRIES = [
    "Setup",

    ("tab-datasets.tex", B,
     "The test disks and original files used in every experiment. Read a row "
     "as: this set contains this many disks, holding this many original "
     "files, built for this purpose.",
     "lrrl",
     r"\textbf{Test set} & \textbf{Test disks} & \textbf{Original files} & \textbf{What it is for} \\"
     "\n" + r"\midrule"),

    ("tab-carvers.tex", B,
     "The six carvers compared, and the limits every run was given. Nothing "
     "here is measured; it records what was set before the experiments ran. "
     "Version numbers and platform details are in the provenance appendix.",
     r"ll>{\raggedright\arraybackslash}p{0.17\textwidth}>{\raggedright\arraybackslash}p{0.36\textwidth}",
     r"\textbf{Carver} & \textbf{Provenance} & \textbf{Kind} & \textbf{Note} \\"
     "\n" + r"\midrule"),

    "RQ1\\quad Recovery past overwritten data",

    ("tab-destructive.tex", B,
     "How much of a damaged file each carver gets back. Each row is one "
     "carver over the same 650 damaged original files; the two row "
     "columns say what share of a file's rows returned, counted only over "
     "the files that gave rows.",
     "lrlrrr",
     r"\textbf{Carver} & \shortstack{\textbf{Files partly}\\\textbf{recovered}} & \textbf{95\% CI} & "
     r"\shortstack{\textbf{Avg. rows}\\\textbf{rec.\ (\%)}} & \shortstack{\textbf{Median rows}\\\textbf{rec.\ (\%)}} & \textbf{Wrong outputs} \\"
     "\n" + r"\midrule"),

    ("tab-refdestr-scenario.tex", B,
     "The same 650 damaged files split by how the disk was laid out and what "
     "was overwritten. A dagger means both files on this disk are damaged; "
     "a dash means no file in that row gave any rows, so there was nothing "
     "to average.",
     r">{\raggedright\arraybackslash}p{0.40\linewidth}rrrr",
     r"\textbf{Scenario} & \shortstack{\textbf{Damaged}\\\textbf{files}} & \shortstack{\textbf{Partly}\\\textbf{recovered}} & "
     r"\shortstack{\textbf{Avg. rows}\\\textbf{rec.\ (\%)}} & \textbf{Wrong outputs} \\"
     "\n" + r"\midrule"),

    ("tab-destreal.tex", B,
     "Recovery from files whose end or middle was overwritten, 100 damaged "
     "files each. Read down a column for one carver; a dash means that "
     "carver recovered no file at all, which is not nought per cent.",
     "lrrrl",
     r"\textbf{Measure} & \textbf{PRISM} & \textbf{Hilgert} & "
     r"\textbf{Scalpel3} & \textbf{95\% CI (PRISM)} \\"
     "\n" + r"\midrule"),

    "RQ2\\quad Are restarted rows correct?",

    ("tab-confusion-dev.tex", T,
     "Whether a restart landed at a real restart point, on the 49 cases the "
     "rule was built from. Rows are what really happened, columns are what "
     "the carver then did. Four of the 53 cases never finished and are "
     "excluded here and in every later development table.",
     None, None),

    ("tab-confusion-held.tex", T,
     "The same check on the 70 accepted restarts held back while the rule "
     "was built. Rows are what really happened, columns what the carver did; "
     "no restart here landed at a wrong point. 31 of the 70 wrote rows out "
     "and 39 had every row withheld.",
     None, None),

    ("tab-hypotheses.tex", B,
     "The three predictions registered before the held-out data was touched, "
     "and what it showed. Each row gives the prediction in plain words, the "
     "evidence, and whether it held.",
     "llll",
     r"& \textbf{Instances} & \textbf{Outcome} & \textbf{Detail} \\"
     "\n" + r"\midrule"),

    ("tab-emission-held.tex", B,
     "Three rules for deciding which recovered rows to write out, on the "
     "held-out cases. More rows output is only better if they are correct, "
     "so read the rows-output and correct-rows columns together.",
     "lrrrr",
     r"\textbf{Rule} & \textbf{Rows output} & \textbf{Correct rows} & "
     r"\textbf{Wrong rows} & \textbf{\% correct} \\"
     "\n" + r"\midrule"),

    ("tab-emission-dev.tex", B,
     "The same three rules on the 49 development cases. The last column "
     "counts how many of those 49 cases the rule produced any rows for at "
     "all.",
     "lrrrrl",
     r"\textbf{Rule} & \textbf{Rows output} & \textbf{Correct rows} & "
     r"\textbf{Wrong rows} & \textbf{\% correct} & "
     r"\shortstack{\textbf{Restarts that}\\\textbf{gave rows}} \\"
     "\n" + r"\midrule"),

    ("fig-cascade", "figure", None, None, None),

    ("tab-replication.tex", B,
     "The same carver run twice on the same disks, to show the result is "
     "repeatable. Read it as: this many disks compared, this many reached "
     "the same verdict, and the outputs matched byte for byte.",
     "lr",
     r"\textbf{Quantity} & \textbf{Value} \\"
     "\n" + r"\midrule"),

    "RQ3\\quad Are rows placed correctly?",

    ("tab-placement.tex", B,
     "Whether a row recovered after a restart is written at the right "
     "height in the image. $R$ is the uncompressed image size the header "
     "declares, height times bytes per row including each row's filter "
     "byte; $r$ is the uncompressed bytes the restart decoded, so the "
     "first recovered row is $(R-r)$ divided by bytes per row.",
     "lrrr",
     r"\textbf{Test set} & \shortstack{\textbf{Restarts that}\\\textbf{gave rows}} & "
     r"\textbf{Rows output} & \textbf{Correct rows} \\"
     "\n" + r"\midrule"),

    "RQ4\\quad What limits partial recovery?",

    ("tab-funnel.tex", B,
     "Where recovery stops on the 140 block-count test disks whose middle was "
     "overwritten. The indented rows are stages: each one counts the disks "
     "that got past the stage above it, and the right-hand column counts "
     "those that did not. The memory-limit row is listed apart because it is "
     "not a stage: the restart sweep is itself what reaches the limit, so the "
     "records do not say whether those disks had found an entry point.",
     ">{\\raggedright\\arraybackslash}p{0.56\\linewidth}rl",
     r"\textbf{Stage} & \textbf{Disks} & \textbf{Stopped here} \\"
     "\n" + r"\midrule"),
    ("tab-blockrestart.tex", B,
     "Restart behaviour on the 140 block-count test disks whose middle was "
     "overwritten, split by how many blocks of data the original holds. Read "
     "a row as: at this block count, this many of the 20 disks had a restart "
     "accepted, which wrote this many rows after the damage, while the rest "
     "returned only the top of the image.",
     "lrrrrrrr",
     r"\shortstack{\textbf{Blocks of}\\\textbf{data}} & \shortstack{\textbf{Test}\\\textbf{disks}} & "
     r"\shortstack{\textbf{Restart}\\\textbf{accepted}} & \shortstack{\textbf{Rows written}\\\textbf{after the damage}} & "
     r"\shortstack{\textbf{At distinct}\\\textbf{positions}} & \shortstack{\textbf{Only the top}\\\textbf{returned}} & "
     r"\shortstack{\textbf{A wrong output,}\\\textbf{nothing right}} & \shortstack{\textbf{Images with}\\\textbf{a restart}} \\"
     "\n" + r"\midrule"),

    ("tab-firing.tex", B,
     "Where the restart machinery got to, by the shape of the damage. Read "
     "across: files of this shape, how many reached the damage, how many "
     "found a restart, and how many ran out of time.",
     r">{\raggedright\arraybackslash}p{0.29\linewidth}rrrrrrr",
     r"\textbf{Scenario} & \textbf{Original files} & \shortstack{\textbf{Middle}\\\textbf{overwritten}} & \shortstack{\textbf{End}\\\textbf{overwritten}} & "
     r"\shortstack{\textbf{Start (header)}\\\textbf{overwritten}} & \shortstack{\textbf{Reached}\\\textbf{the damage}} & \shortstack{\textbf{Restart}\\\textbf{found}} & "
     r"\shortstack{\textbf{Ran out}\\\textbf{of time}} \\"
     "\n" + r"\midrule"),

    ("tab-chunkcount.tex", B,
     "Whole-file recovery of shuffled files rises with the number of data "
     "blocks; partial recovery of overwritten files stays high at every "
     "block count.",
     "lrrrlrrl",
     r"\shortstack{\textbf{Data blocks}\\\textbf{(IDAT)}} & \shortstack{\textbf{Shuffled}\\\textbf{into 2}} & \shortstack{\textbf{Shuffled}\\\textbf{into 3}} & "
     r"\shortstack{\textbf{Shuffled}\\\textbf{into 4}} & \textbf{95\% CI} & \shortstack{\textbf{End}\\\textbf{overwritten}} & "
     r"\shortstack{\textbf{Middle}\\\textbf{overwritten}} & \textbf{95\% CI} \\"
     "\n" + r"\midrule"),

    ("tab-sweep-destr.tex", B,
     "Whether the filesystem cluster size changes partial recovery. One row "
     "per cluster size over the same damage, so a flat column means cluster "
     "size does not matter.",
     "lrrlrrrrr",
     r"\textbf{Cluster size} & \textbf{Files} & \textbf{PRISM} & \textbf{95\% CI} & "
     r"\textbf{Hilgert} & \textbf{Scalpel3} & \shortstack{\textbf{Wrong out.:}\\\textbf{PRISM}} & "
     r"\shortstack{\textbf{Wrong out.:}\\\textbf{Hilgert}} & \shortstack{\textbf{Wrong out.:}\\\textbf{Scalpel3}} \\"
     "\n" + r"\midrule"),

    "RQ5\\quad What does PRISM output when it fails?",

    ("tab-fp-stop.tex", B,
     "What the campaign records prove about why carves on the 550 "
     "it to see whether a wrong output is a side effect of being cut off or "
     "happens in normal running.",
     "lr",
     r"\textbf{Quantity} & \textbf{Value} \\"
     "\n" + r"\midrule"),

    "Appendix A\\quad Complete reassembly, not claimed",

    ("tab-parity.tex", B,
     "\\textbf{Recovering a file whole when all its bytes survive is not a "
     "contribution of this paper.} It is the problem the prior carver was "
     "built for, and this table is here to show PRISM is its equal on that "
     "problem and not better, and to show where it is worse: on files whose "
     "encoder wrote four data blocks or fewer it recovers 1 of 81 whole "
     "against Hilgert's 16. Every row counts files recovered whole, on "
     "disks where no byte was overwritten. This and the data-block table "
     "are the only two places in the paper that count whole files.",
     r"p{0.19\linewidth}rrlrlrlrrr",
     r"\textbf{Test set} & \textbf{Files} & \textbf{PRISM} & \textbf{95\% CI} & "
     r"\textbf{Hilgert} & \textbf{95\% CI} & \textbf{Scalpel3} & "
     r"\textbf{95\% CI} & \shortstack{\textbf{Wrong out.:}\\\textbf{PRISM}} & \shortstack{\textbf{Wrong out.:}\\\textbf{Hilgert}} & \shortstack{\textbf{Wrong out.:}\\\textbf{Scalpel3}} \\"
     "\n" + r"\midrule"),

    "Supporting, not in the final table set",

    ("tab-sensitivity.tex", B,
     "Every result on overwritten files under both runs of the same "
     "carver. The first run is the reported figure; the second run line "
     "shows how far it moved when the same work was repeated.",
     r"p{0.26\linewidth}lp{0.46\linewidth}",
     r"\textbf{Quantity} & \textbf{Run} & \textbf{Value} \\"
     "\n" + r"\midrule"),

    ("tab-strata.tex", B,
     "The extension set split by how many pieces each file was broken "
     "into. The first pair of columns is PRISM, the second is Hilgert; "
     "each pair is files fully recovered and its confidence range.",
     "lrrlrl",
     HDR_STRATA),

    ("tab-realsource.tex", F,
     "The real-photograph set split by the software that wrote each PNG.",
     None, None),

]


# scripts still run and the fragments still exist, so the mapping is checkable.
REDUNDANT = {
    "tab-headline.tex":
        "sums intact and destroyed recovery into one 'complete' count, which "
        "is the framing this reorganisation drops; its destructive half is "
        "tab:destructive and its intact half is tab:parity",
    "tab-sweep.tex":
        "split by research question: its reorder columns are in tab:parity "
        "and its destructive column is tab:sweepdestr",
    "tab-oracle.tex":
        "DROPPED from the paper, 15 December. No speed claim is made for the "
        "version this paper evaluates, so there is no table of search costs. "
        "The early-rejection pruning regression the benchmark exposed is "
        "recorded in CONTENT-PACK.md as future work; it was not investigated "
        "and no re-run was authorised. The generator still runs and the "
        "benchmark records are kept",
    "tab-pr.tex":
        "precision and recall over complete files; complete-file results now "
        "appear only in tab:chunkcount and Appendix A, so this leaves the "
        "main paper. The generator still runs",
    "tab-chunkslice.tex":
        "its two rows are now rows of tab:parity, where the few-chunk loss "
        "sits beside the result it qualifies; the script still runs, because "
        "tab:parity depends on its chunk-count verification",
}

HOWTO = r"""\FloatBarrier
\section*{How to read the tables}
\noindent\begin{minipage}{\linewidth}\small
Every table uses the same words for the same things.

\smallskip
\begin{tabular}{@{}p{0.26\textwidth}p{0.68\textwidth}@{}}
\textbf{Original file} & A PNG image as it was before anything happened to
  it. The tables count these, not bytes. \\
\textbf{Test disk} & A disk image we built, holding one or more original
  files, sometimes broken into pieces and sometimes with part of a file
  overwritten. \\
\textbf{Image row} & One horizontal line of pixels. A PNG stores an image as
  rows, so recovering half a file means recovering roughly half its rows. \\
\textbf{Recovered in part} & Some of the file's rows came back correctly and
  the rest could not, because those bytes are gone. The file cannot be opened
  whole, but an examiner can look at what returned. \\
\textbf{Wrong output} & A file the carver produced that does not match any
  original file. Also called a false positive. \\
\textbf{95\% CI} & The range that contains the true rate with 95 per cent
  confidence. A narrow range means the figure is well pinned down. \\
\textbf{Restart} & When bytes are missing, decompression stops. A restart is
  the carver picking the stream back up further on, so the rows after the
  damage can still be read. \\
\textbf{Memory limit} & The carver was stopped because it reached about
  3 GB (3,000 MiB). Whatever it found so far is kept. \\
\textbf{Time limit} & The carver was stopped after 300 seconds on one disk;
  whatever it found so far is kept. \\
\end{tabular}

\smallskip
Where a figure could not be measured the cell holds a dash. A dash is not a
nought: it means there was nothing to measure, usually because a carver
recovered no damaged file at all. Where each table's numbers come from is
listed once, in the provenance appendix at the end.
\end{minipage}
\FloatBarrier
"""

PREAMBLE = r"""% GENERATED by tools/build_tables_pdf.py -- do not edit.
% Reading copy: every generated table and data figure, each with its caption
% and the records it came from. Nothing here is part of main.tex.
\documentclass[a4paper,fleqn]{cas-dc}
\usepackage{placeins}
\usepackage{tabularx}
\usepackage{array}
\usepackage{booktabs}
\usepackage[numbers]{natbib}
\usepackage{tikz}
\usetikzlibrary{arrows.meta,positioning,shapes.geometric,patterns,patterns.meta}
\definecolor{cData}{HTML}{0072B2}
\definecolor{cGone}{HTML}{D55E00}
\definecolor{cOut}{HTML}{009E73}
\definecolor{cLoad}{HTML}{E69F00}
\definecolor{cNote}{HTML}{4C5A66}
\AtBeginDocument{\renewcommand{\printorcid}{}}
% the firing census caption still expands the restart macros; the
% placeholder file defines them so this reading copy can build
\input{generated/restart-facts}
\usepackage{cleveref}
\crefname{figure}{Fig.}{Figs.}
\crefname{table}{Table}{Tables}
\newcommand{\srcline}[1]{\par\vspace{2pt}{\scriptsize\textit{Source.} #1\par}}
\newcommand{\provisional}{\par\vspace{2pt}%
  {\scriptsize\textbf{DRAFT BUILD.} This table reads
   reference-destructive. Built without \texttt{-{}-final}.\par}}
\begin{document}
% two extracted captions \cref sections that are not in this reading
% copy, so they print as ?? -- expected, not a defect
\shorttitle{PRISM: partial recovery of overwritten PNG images}
\shortauthors{Sahu et al.}
\title{PRISM: generated tables and data figures}
\author[1]{P. K. Sahu}
\maketitle
\begin{sloppypar}\noindent This is a reading copy built on @DATE@ from the
frozen campaign records. Every table states the records it came from. PRISM
(PNG Recovery In Spite of Missing data) is the method; it is implemented in
the \texttt{synthpng} tool, which is the name the run records, the
generators' record keys and the deposit carry. Paper-facing text says
\emph{provenance} where the code says \texttt{taint}.
\end{sloppypar}
\par\vspace{6pt}
"""


def label_of(text):
    """The fragment's own table id, so a \\ref in a caption resolves here too."""
    for line in text.splitlines():
        if not line.startswith("%"):
            break
        s = line.lstrip("%").strip()
        if s.lower().startswith("table") and ":" in s:
            return s.split(":", 1)[1].strip()
    return None


def provenance(text):
    """The % comment header of a fragment, as a readable sentence."""
    out = []
    for line in text.splitlines():
        if not line.startswith("%"):
            break
        s = line.lstrip("%").strip()
        if s and not s.lower().startswith("generated by"):
            out.append(s)
    return " ".join(out)


def body(text):
    return "\n".join(l for l in text.splitlines() if not l.startswith("%"))


# Source lines collected while rendering, emitted once as an appendix. A
# caption is for reading; a record path, a sha256 and a script name are for
# checking, and the two jobs do not belong in the same paragraph.
PROV = []


def render(entry, final):
    name, kind, caption, colspec, header = entry
    if kind == "figure":
        # brings its own float and lives in the paper root, not GEN
        if not os.path.exists(os.path.join(PAPER, name + ".tex")):
            return "", "missing"
        return r"\input{%s}" % name + "\n", "figure"
    path = os.path.join(GEN, name)
    if not os.path.exists(path):
        return "", "missing"
    raw = open(path, encoding="utf-8").read()
    src = provenance(raw)
    mark = "" if final or name not in DEPENDS else r"\provisional"
    # A fragment that brings its own float is emitted as is whatever the
    # manifest says, so an entry can be declared as a body before the script
    # that generates it has been run and the extract is still in place.
    if r"\begin{table" in raw:
        kind = "full"
    if kind == "full":
        PROV.append((name, src))
        return raw.replace(r"\end{table}",
                           r"%s\end{table}" % mark) + "\n", "full"
    inner = body(raw).strip()
    if kind == "tabular":
        tab = inner
    else:
        tab = ("\\begin{tabular}{%s}\n\\toprule\n%s\n%s\n\\bottomrule\n"
               "\\end{tabular}" % (colspec, header, inner))
    # table*, not table: several of these are wider than the class's single
    # column, and a reading copy must not shrink numbers to fit.
    lab = label_of(raw)
    PROV.append((name, src))
    return ("\\begin{table*}[t]\n\\caption{%s}\n%s\\scriptsize\n"
            "\\setlength{\\tabcolsep}{3pt}\n\\centering\n%s\n"
            "%s\n"
            "\\end{table*}\n" % (caption,
                                 ("\\label{%s}\n" % lab) if lab else "",
                                 tab, mark)), kind


def write_floats():
    r"""One complete float per table, for main.tex to \input.

    The reading copy and the paper must not drift, so a caption, a column
    spec and a header row are written once, in ENTRIES, and rendered twice:
    into tables.tex by build(), and into generated-campaign/float-*.tex here.
    main.tex numbers its own tables, so the T-tag is not applied, and the
    source line stays out: in the paper, provenance belongs in the data
    availability statement, not under every float.

    Returns the names written, so main.tex's \input lines can be checked
    against them.
    """
    written = []
    for e in ENTRIES:
        if isinstance(e, str):
            continue
        name = e[0]
        if e[1] == "figure" or name.startswith("fig-"):
            continue
        before = len(PROV)
        tex, kind = render(e, final=True)
        del PROV[before:]          # the paper carries no per-float source line
        if kind == "missing":
            continue
        out = os.path.join(GEN, "float-" + name)
        with open(out, "w", encoding="utf-8", newline="\n") as f:
            f.write("%% GENERATED by tools/build_tables_pdf.py --floats -- "
                    "do not edit.\n"
                    "%% Complete float for main.tex. Caption, columns and "
                    "header come from ENTRIES,\n"
                    "%% the same source the reading copy uses.\n")
            f.write(tex)
        written.append("float-" + name)
    print("wrote %d floats for main.tex into %s" % (len(written), GEN))
    return written


def breakable(s):
    """Let long unbreakable tokens wrap: paths at slashes, hashes anywhere.

    A sha256 is 64 characters with no break point, so in a narrow column it
    sticks out of the margin whatever the paragraph settings say.
    """
    import re as _re
    s = s.replace("/", "/\\allowbreak ")
    return _re.sub(r"[0-9a-f]{16,}",
                   lambda m: "\\allowbreak ".join(
                       m.group(0)[i:i + 8]
                       for i in range(0, len(m.group(0)), 8)), s)


def tex_escape(s):
    for a, b in (("_", r"\_"), ("%", r"\%"), ("&", r"\&"), ("#", r"\#")):
        s = s.replace(a, b)
    return s


# Section heading -> the prefix its entries are numbered with, and whether
# figures take their own series. A heading absent here numbers nothing.
SERIES = {"Appendix A": "A", "Appendix B": "B",
          "Supporting, not in the final table set": None}

# The final table set numbers the emission ablation once. It is two fragments
# because held-out and development have different denominators (31 cases
# against 49) and one body cannot carry both without mixing them, so they
# share a number and take a letter. The second does not advance the count.
SHARED = {"tab-emission-held.tex": "a", "tab-emission-dev.tex": "b"}


def series_for(heading):
    for key, pre in SERIES.items():
        if heading.startswith(key):
            return pre
    return "T"


def build(final=False):
    import datetime
    parts = [PREAMBLE.replace("@DATE@", datetime.date.today().isoformat())]
    counted = []
    prefix, n_tab, n_fig = "T", 0, 0
    for e in ENTRIES:
        if isinstance(e, str):
            # a barrier on BOTH sides: the one before stops an earlier
            # float dropping below the heading, the one after stops a later
            # float rising above it, which is what put tables before their
            # own section heading
            parts.append(r"\clearpage")
            parts.append(r"\section*{%s}" % e)
            # a table* is allowed only at the top of a page or on a page of
            # its own, so without this it takes the top of the very page the
            # heading starts and prints above it
            parts.append(r"\suppressfloats[t]")
            if e == "Setup":
                parts.append(HOWTO)
            new_prefix = series_for(e)
            if new_prefix != prefix:
                prefix, n_tab, n_fig = new_prefix, 0, 0
            continue
        tex, kind = render(e, final)
        if kind == "missing":
            print("  MISSING %s" % e[0])
            continue
        if prefix:
            if kind == "figure" or e[0].startswith("fig-"):
                n_fig += 1
                tag = "F%d" % n_fig if prefix == "T" else "%s%d" % (prefix,
                                                                    n_fig)
            elif e[0] in SHARED:
                if SHARED[e[0]] == "a":
                    n_tab += 1
                tag = "%s%d%s" % (prefix, n_tab, SHARED[e[0]])
            else:
                n_tab += 1
                tag = "%s%d" % (prefix, n_tab)
            tex = tex.replace(r"\caption{", r"\caption{\textbf{%s.}~" % tag, 1)
        parts.append(tex)
        parts.append(r"\FloatBarrier")
        counted.append(e[0])
    parts.append(r"\FloatBarrier")
    parts.append(r"\section*{Provenance}")
    parts.append(r"\begingroup\scriptsize\sloppy\raggedright")
    parts.append(r"Where each table's numbers come from, one line per table. "
                 r"Record paths are relative to \texttt{J:/synthpng}.\par"
                 r"\smallskip")
    parts.append(r"\begin{description}[leftmargin=0pt]"
                 if False else r"\begin{itemize}\itemsep1pt")
    for nm, sr in PROV:
        parts.append(r"\item \textbf{%s}: %s"
                     % (tex_escape(nm.replace(".tex", "")),
                        breakable(tex_escape(sr))))
    parts.append(r"\end{itemize}\endgroup")
    for name, why in sorted(REDUNDANT.items()):
        print("  redundant, not shown: %-24s %s" % (name, why))
    parts.append(r"\bibliographystyle{model1-num-names}")
    parts.append(r"\bibliography{refs}")
    parts.append(r"\end{document}")
    with open(OUT, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(parts))
    print("wrote %s with %d entries" % (OUT, len(counted)))
    return counted


def compile_pdf():
    for _ in range(2):
        r = subprocess.run(["latexmk", "-pdf", "-interaction=nonstopmode",
                            "-halt-on-error", "tables.tex"],
                           cwd=PAPER, capture_output=True, text=True)
        if r.returncode:
            tail = (r.stdout or "")[-2500:]
            print(tail)
            raise SystemExit("latexmk failed")
    print("tables.pdf built")


def self_check():
    assert tex_escape("a_b%c") == r"a\_b\%c"
    t = "% GENERATED by x\n% table : y\n% sources : z\nBODY \\\\\n"
    assert provenance(t) == "table : y sources : z", provenance(t)
    assert body(t).strip() == "BODY \\\\"
    assert label_of(t) == "y", label_of(t)
    assert label_of("% sources : no table line\nBODY\n") is None
    # every entry that a caption cross-references must carry a label
    names = {e[0] for e in ENTRIES if not isinstance(e, str)}
    for e in ENTRIES:
        if isinstance(e, str) or e[1] == "figure" or not e[2]:
            continue
        for ref in re.findall(r"\\ref\{([^}]+)\}", e[2]):
            hit = [n for n in names
                   if os.path.exists(os.path.join(GEN, n))
                   and label_of(open(os.path.join(GEN, n),
                                     encoding="utf-8").read()) == ref]
            assert hit, "caption of %s references %s, which no shown " \
                        "fragment defines" % (e[0], ref)
    print("self-check OK: provenance is read from the comment header and the "
          "body keeps every non-comment line")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--final", action="store_true",
                    help="drop the PROVISIONAL banners")
    ap.add_argument("--no-compile", action="store_true")
    ap.add_argument("--floats", action="store_true",
                    help="also write one complete float per table for "
                         "main.tex to \\input")
    ap.add_argument("--self-check", action="store_true")
    a = ap.parse_args()
    if a.self_check:
        return self_check()
    build(a.final)
    if a.floats:
        write_floats()
    if not a.no_compile:
        compile_pdf()


if __name__ == "__main__":
    main()
