r"""The tables and data figures make_tables.py and make_corpus_tables.py do not cover.

  tab-datasets.tex     every corpus, its size and what it is for
  tab-carvers.tex      the six carvers and their versions, plus the host
  tab-hypotheses.tex   H1-H3, their pre-registered wording and their outcome
  tab-emission-held.tex  the emission ablation on held-out data
  tab-pr.tex           the precision and recall behind fig-pr, as numbers
  fig-pr-generated.tex the same points drawn, from records

Two things here are transcribed rather than measured, and both say so in their
own provenance comment: the carver versions, which come from the paper's
prose and the deposit lockfile, and the pre-registered wording of H1-H3, which
comes from deposit/PREREGISTRATION.md. Every count is from a record.

Self-check: python tools/make_aux_tables.py --self-check
"""
import argparse
import glob
import json
import os
import re
import sys
from scanline import cells as scan_cells  # noqa: E402
from plainwords import (scenario as plain_scenario,  # noqa: E402
                        rule as plain_rule,          # noqa: E402
                        corpus as plain_corpus,      # noqa: E402
                        purpose as plain_purpose,    # noqa: E402
                        term as plain_term)          # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from numfmt import ci as cistr, pct as pctstr, rhu  # noqa: E402
from make_tables import wilson, rule_of_three       # noqa: E402
from make_corpus_tables import cell                # noqa: E402

OUTDIR = "../paper-journal/generated-campaign"
PREREG = "J:/synthpng/01-tool/pngcarver/deposit/PREREGISTRATION.md"
HELD = "J:/synthpng/07-campaign/heldout/taint/records/*.json"
STRUCT_HELD = "J:/synthpng/07-campaign/heldout/struct/struct_*.json"
# The 39 accepted restarts whose rows were all withheld. The original record
# selector took rows_tail > 0, which counted only the restarts that emitted;
# these were produced on 15 December 2026 with the selector amended to
# bit_offset is not None. They live on I: because J: is read-only.
HELD_W = "I:/synthpng-outputs-550/struct39/taint-out/taint_*.json"
STRUCT_W = "I:/synthpng-outputs-550/struct39/out/struct_*.json"
CHUNK_GTD = "J:/synthpng/02-datasets/chunkcount-control/ground-truth/ground-truth"
CHUNK_IMG = "J:/synthpng/02-datasets/chunkcount-control/scenarios/scenarios"
STRUCT_DEV = "J:/synthpng/03-evaluation-evidence/struct_sync/struct_*.json"
DEV = "J:/synthpng/03-evaluation-evidence/taint_pixel_v2/taint_*.json"

# Transcribed, not measured. Sources: main.tex 1594-1600 (versions) and
# deposit/TOOLS.lock.json (the recording host's own toolchain).
SYNTACTICAL = "checks the PNG structure"
CONTIGUOUS = "copies data between start and end markers"

# Version numbers live in the provenance appendix, not in a reading column.
CARVERS = [
    ("PRISM", "this paper", SYNTACTICAL,
     "decompresses while rebuilding; 512 B blocks by default"),
    ("Hilgert et al.", r"published source \citep{ref4}", SYNTACTICAL,
     "fixed at 512 B blocks; ignores the block-size setting"),
    ("Scalpel3", r"GPLv3 release \citep{ref19}", SYNTACTICAL,
     "PNG checker switched on, block size given on the command line"),
    ("PhotoRec", r"\citep{ref14}", CONTIGUOUS,
     "everyday forensic tool; PNG only, corrupted files discarded "
     "(its default); recovered nothing on these disks in either run"),
    ("scalpel", r"\citep{ref15}", CONTIGUOUS,
     "finds a start marker and copies to the end marker"),
    ("foremost", r"\citep{ref16}", CONTIGUOUS,
     "everyday forensic tool; packaged configuration; recovered nothing "
     "on these disks in either run"),
]
VERSIONS = "PhotoRec 7.1, scalpel 1.60, foremost 1.5.7"

HOST = [
    ("Processor", "Intel Core Ultra 9 275HX, 24 logical cores"),
    ("Memory", "15.5\\,GB"),
    ("Operating system", "Windows 11 build 26200"),

    ("Python", "3.14.2"),
    ("zlib", "1.3.1-ng"),
    ("Memory limit, per disk", "about 3\\,GB of memory per disk"),
    ("Time limit, per disk",
     "300\\,s for every carver in the December runs; archived runs logged "
     "120\\,s per image and tool (300\\,s on the cluster-size set), and the "
     "July run on the in-order real PNGs records no limit"),
    ("Disks carved at once",
     "PRISM 2; baseline job A 3; baseline job B 2"),
]

# How the memory limit was actually enforced, and the toolchain the baselines
# ran under: for checking, not for reading, so it goes to the provenance
# appendix rather than into a column.
CAP_DETAIL = ("The memory limit is 3,000\\,MiB of peak resident working set, "
              "read from Windows \\texttt{PeakWorkingSetSize} once per 1024 "
              "search steps, which is the quantity the pre-registration "
              "names; there is no watchdog thread, so a search can peak "
              "between two tests. Each run's own metadata records how many "
              "disks it carved at once.")

# The names and the purposes both come from plainwords, so T1, A1 and every
# other table call the same corpus by the same name.
CORPORA = ["reference-reorder", "reference-destructive", "extension",
           "derived-reorder", "derived-destructive", "chunkcount"]
for _u in (512, 4096, 8192, 16384, 32768, 65536):
    CORPORA.append("alloc-%d" % _u)


def head(name, src):
    # The per-fragment PROVISIONAL line is gone: it named the
    # reference-destructive re-carve as its cause, and that question is
    # settled (no re-carve was run; see CONTENT-PACK.md PENDING 2).
    return ("%% GENERATED by tools/make_aux_tables.py -- do not edit.\n"
            "%% table   : %s\n"
            "%% sources : %s\n" % (name, src))


def load(pattern, keys):
    tot = dict.fromkeys(keys, 0)
    n = 0
    for f in sorted(glob.glob(pattern)):
        j = json.load(open(f, encoding="utf-8"))
        n += 1
        for k in keys:
            v = j.get(k)
            if isinstance(v, (int, float)):
                tot[k] += v
    tot["_n"] = n
    return tot


def n_struct(pattern):
    ok = bad = 0
    for f in sorted(glob.glob(pattern)):
        j = json.load(open(f, encoding="utf-8"))
        if j.get("structural_correct"):
            ok += 1
        else:
            bad += 1
    return ok, bad


# ------------------------------------------------------------------ tables

def tab_datasets():
    rows = []
    tot_n = tot_t = 0
    for corpus in CORPORA:
        v = cell(corpus, "synthpng")
        if not v["n"]:
            continue
        tot_n += v["n"]
        tot_t += v["truths"]
        rows.append("%s & %s & %s & %s %s"
                    % (plain_corpus(corpus), grp(v["n"]), grp(v["truths"]),
                       plain_purpose(corpus), r"\\"))
    # the real corpus is carved by the campaign too, from its own runner,
    # so it has no entry in CORPORA; without it the total is short by 471
    rc = json.load(open("J:/synthpng/07-campaign/phase1/real-corpus/"
                        "real_corpus.json", encoding="utf-8"))
    rn = ((rc.get("totals") or {})["synthpng"])["n"]
    tot_n += rn
    tot_t += rn
    rows.append("%s & %s & %s & %s %s"
                % (plain_corpus("real"), grp(rn), grp(rn),
                   plain_purpose("real"), r"\\"))
    rows.append(r"\midrule")
    rows.append("All corpora & %s & %s & %s"
                % (grp(tot_n), grp(tot_t), r"\\"))
    return head("tab:datasets", "campaign run records, synthpng totals") + \
        "\n".join(rows) + "\n", {"images": tot_n, "truths": tot_t}


PHASE2 = ("J:/synthpng/07-campaign/phase2/reference-destructive/"
          "evidence/carved")


def _phase2_contiguous():
    """foremost and PhotoRec on the 550 overwritten reference disks as the
    frozen campaign ran them on 13 December 2026: how many disks each was
    run on, and on how many it produced no PNG at all."""
    import glob as _g
    import os as _os
    fm = sorted(_g.glob(PHASE2 + "/*__foremost/fm/audit.txt"))
    nothing_fm = sum(
        1 for p in fm
        if "0 FILES EXTRACTED" in open(p, encoding="utf-8",
                                       errors="replace").read())
    pr = sorted(_g.glob(PHASE2 + "/*__photorec"))
    nothing_pr = sum(
        1 for d in pr
        if not [f for _r, _d, fs in _os.walk(d) for f in fs
                if f.lower().endswith(".png")])
    out = {"foremost_disks": len(fm), "foremost_nothing": nothing_fm,
           "photorec_disks": len(pr), "photorec_nothing": nothing_pr}
    assert out["foremost_disks"] == out["foremost_nothing"] == 550, out
    assert out["photorec_disks"] == out["photorec_nothing"] == 550, out
    return out


def tab_carvers():
    rows = [r"\multicolumn{4}{l}{\textit{Carvers}}\\"]
    for name, ver, kind, note in CARVERS:
        rows.append("%s & %s & %s & %s %s" % (name, ver, kind, note, r"\\"))
    rows.append(r"\midrule")
    rows.append(r"\multicolumn{4}{l}{\textit{Host and run policy}}\\")
    for k, v in HOST:
        rows.append(r"%s & \multicolumn{3}{>{\raggedright\arraybackslash}p{0.62\linewidth}}{%s} \\" % (k, v))
    return head("tab:carvers",
                "Baseline versions: " + VERSIONS + ". Baselines ran under "
                "WSL2 6.6.87.2, ext4 on a native volume. The foremost and "
                "PhotoRec figures the result tables report are counted from "
                "the archived run of 5-6 August 2026 over the same images, "
                "which is confirmed by image path and byte length on 548 of "
                "the 550 disks (the saved artefact is missing on the other "
                "two) and by the dataset carrying its original 2019 file "
                "timestamps. The frozen December campaign ran both tools "
                "again on all 550 of these disks, on 13 December 2026, from "
                "07-campaign/phase2/reference-destructive, and reproduced "
                "the same outcome. This script reads those records and "
                "asserts it: every one of the 550 foremost audits reports "
                "no file extracted, and not one of the 550 PhotoRec runs "
                "wrote a PNG, each leaving only its report. The December "
                "scalpel run of the same corpus wrote 450 outputs on 350 "
                "disks, every one a false positive, against the archive's "
                "449, a difference of one output file that this paper's "
                "figures do not depend on. "
                "PhotoRec was invoked as fileopt,everything,disable,png,"
                "enable,search, so keep-corrupted-files was at its default "
                "of off. " + CAP_DETAIL +
                " TRANSCRIBED from main.tex 1594-1600 and the campaign run "
                "configs; no value here is measured by this script. PRISM "
                "(PNG Recovery In Spite of Missing data) is the method this "
                "paper contributes; it is implemented in the synthpng tool, "
                "which is the name the run records, the generators' record "
                "keys and the deposit carry.") + \
        "\n".join(rows) + "\n", dict({"carvers": len(CARVERS)},
                                        **_phase2_contiguous())


def prereg_text():
    """The pre-registered wording, read from the deposit, not retyped."""
    txt = open(PREREG, encoding="utf-8").read()
    out = {}
    for h in ("H1", "H2", "H3"):
        m = re.search(r"\*\*%s[.,][^*]*\*\*\s*([^\n]*)" % h, txt)
        if not m:
            raise SystemExit("cannot find %s in %s" % (h, PREREG))
        bold = re.search(r"\*\*(%s[.,][^*]*)\*\*" % h, txt).group(1)
        # strip the "H3, secondary." label so the statement reads on its own
        stmt = re.sub(r"^%s[.,]\s*(secondary[.,]\s*)?" % h, "", bold).strip()
        rest = m.group(1).strip()
        out[h] = (stmt, (stmt + " " + rest).strip())
    return out


CHUNK_REC_DIR = "J:/synthpng/07-campaign/heldout/chunkcount-records"
CHUNK_GT = ("J:/synthpng/02-datasets/chunkcount-control"
            "/ground-truth/ground-truth")


def _emitted_runs(scen, inst):
    """The row ranges the carver recorded writing, ends inclusive."""
    p = os.path.join(CHUNK_REC_DIR, "%s__%s.json" % (scen, inst))
    d = json.load(open(p, encoding="utf-8"))
    for f in d.get("files") or []:
        if f.get("miss_recovery"):
            return f["miss_recovery"].get("emitted_runs") or []
    return []


def held_provenance():
    """Distinct source images and distinct (source, row) in the held-out rows.

    The held-out intervals and the rule-of-three bound were withdrawn because
    both treat rows as independent, and these rows are not: 31 cases cover 9
    source images and many rows are covered more than once. These counts
    replace the bound.
    """
    pairs, srcs, rows, cases = set(), set(), 0, 0
    for f in sorted(glob.glob(HELD)):
        d = json.load(open(f, encoding="utf-8"))
        scen, img = d["image"].replace("\\", "/").split("/")[-2:]
        g = json.load(open(os.path.join(CHUNK_GT, scen, img + ".json"),
                           encoding="utf-8"))
        src = os.path.basename(g["files"][0]["name"])
        srcs.add(src)
        cases += 1
        n = d["runs_emitted"]
        rows += n
        # The emitted rows are NOT a consecutive block from the first row
        # after the gap: the clean-row rule keeps runs and drops the rest.
        # Take the row numbers from the carver's own emitted_runs, whose
        # ends are inclusive, rather than deriving them from the stride.
        for a, b in _emitted_runs(scen, img[:-4]):
            for i in range(a, b + 1):
                pairs.add((src, i))
    return {"cases": cases, "sources": len(srcs), "rows": rows,
            "distinct_rows": len(pairs)}


def tab_hypotheses():
    pre = prereg_text()
    held = load(HELD, ("runs_emitted", "runs_exact", "runs_violations"))
    ok, bad = n_struct(STRUCT_HELD)
    ok_w, bad_w = n_struct(STRUCT_W)
    accepted = ok + bad + ok_w + bad_w          # every restart that entered
    at_wrong = bad + bad_w
    assert accepted == 70, accepted
    assert at_wrong == 0, at_wrong
    rows = []
    n = held["runs_emitted"]
    prov = held_provenance()
    # One plain line per hypothesis, under its label. The pre-registered
    # wording is not paraphrased: it moves to the provenance appendix whole.
    PLAIN = {
        "H1": "every row PRISM outputs is correct",
        "H2": "a restart at a wrong point never outputs a wrong row",
        "H3": "a restart at a wrong point that never recovers outputs nothing",
    }
    # No interval and no rule of three: both assume the rows are independent,
    # and 31 cases over 9 source images re-cover many rows. The counts carry
    # their own denominators instead.
    rows.append(r"H1 & %s rows output, %d wrong & \textbf{holds} & "
                r"%d cases, %d source images, %s rows at distinct "
                r"(image, row) positions \\"
                % (grp(n), n - held["runs_exact"], prov["cases"],
                   prov["sources"], grp(prov["distinct_rows"])))
    rows.append(r"\multicolumn{4}{l}{\quad\footnotesize\itshape %s}\\"
                % PLAIN["H1"])
    rows.append(r"H2 & %d of %d accepted restarts at a wrong point & "
                r"\textbf{untested} & no instance arose; not confirmed \\"
                % (at_wrong, accepted))
    rows.append(r"\multicolumn{4}{l}{\quad\footnotesize\itshape %s}\\"
                % PLAIN["H2"])
    rows.append(r"H3 & %d of %d at a wrong point, so none that never "
                r"recovers & \textbf{untested} & no instance arose; not "
                r"confirmed \\" % (at_wrong, accepted))
    rows.append(r"\multicolumn{4}{l}{\quad\footnotesize\itshape %s}\\"
                % PLAIN["H3"])
    wording = " ".join("%s as registered: %s" % (h, pre[h][1]) for h in
                       ("H1", "H2", "H3"))
    return head("tab:hypotheses",
                wording + (" H1 is reported as counts, not as a rate or an "
                           "interval: the %s rows come from %d cases on %d "
                           "source images and %s of them are at distinct "
                           "(image, row) positions, so any bound that assumed "
                           "independent rows would overstate the evidence. "
                           % (grp(n), prov["cases"], prov["sources"],
                              grp(prov["distinct_rows"]))) +
                "Records 07-campaign/heldout/{taint,struct}; "
                "wording from deposit/PREREGISTRATION.md") \
        + "\n".join(rows) + "\n", \
        {"held_rows": n, "false_syncs": bad, "correct_syncs": accepted,
         "sources": prov["sources"], "distinct_rows": prov["distinct_rows"]}


def tab_emission_held():
    """The ablation on held-out data: what each rule would have emitted."""
    k = ("n_rows", "rows_exact", "runs_emitted", "runs_exact",
         "suffix_exact", "suffix_violations", "runs_violations")
    h = load(HELD, k)
    w = load(HELD_W, k)
    # The old rule had no reason to withhold anything, so its denominator is
    # every accepted restart, not only the ones the current rule emitted from.
    h = dict(h, **{key: h[key] + w[key] for key in k})
    h["_n"] = h["_n"] + w["_n"]
    assert h["_n"] == 70, h["_n"]
    assert w["rows_exact"] == 0, w["rows_exact"]
    assert w["runs_emitted"] == 0, w["runs_emitted"]
    rows = []
    for name, emitted, exact in (
            (plain_rule("legacy"), h["n_rows"], h["rows_exact"]),
            (plain_rule("runs"), h["runs_emitted"], h["runs_exact"]),
            (plain_rule("suffix"), h["suffix_exact"], h["suffix_exact"])):
        rows.append("%s & %s & %s & %s & %s %s"
                    % (name, grp(emitted), grp(exact), grp(emitted - exact),
                       pctstr(exact, emitted), r"\\"))
    prov = held_provenance()
    return head("tab:emissionheld",
                "07-campaign/heldout/taint/records together with the 39 "
                "withheld-restart records of struct39/taint-out, %d accepted "
                "restarts in all. The old rule's row is counted over every "
                "accepted restart, because it had no reason to withhold "
                "anything; the current rule emitted from %d of them and "
                "nothing from the other 39, every one of whose %s rows the "
                "old rule would have written is wrong. No interval is given "
                "because the rows are not independent -- the %d emitting "
                "cases cover %d source images and all 70 cover 18"
                % (h["_n"], prov["cases"], grp(w["n_rows"]), prov["cases"],
                   prov["sources"])) + \
        "\n".join(rows) + "\n", {"legacy": h["n_rows"], "runs": h["runs_emitted"]}


def grp(n):
    return "{:,}".format(int(n)).replace(",", "{,}")


def pr_points():
    """(corpus label, carver, recall, precision, complete, truths, fp)."""
    out = []
    for label, corpora, tools in (
            ("reference", ("reference-reorder", "reference-destructive"),
             ("synthpng", "hilgert", "scalpel3", "photorec", "scalpel",
              "foremost")),):
        # "no denominator differs by tool" (main.tex 1727). The archive's
        # hilgert run sums to 1,998 ground-truth files against synthpng's
        # 2,000; recall is taken on the corpus count, not on each tool's own.
        t = sum(cell(c2, "synthpng")["truths"] for c2 in corpora)
        for tool in tools:
            c = f = 0
            for corpus in corpora:
                v = cell(corpus, tool)
                c += v["complete"]
                f += v["fp"]
            rec = c / t if t else 0.0
            pre = c / (c + f) if (c + f) else 0.0
            out.append((label, tool, rec, pre, c, t, f))
    # the real corpus comes from the campaign's own run record
    rc = json.load(open("J:/synthpng/07-campaign/phase1/real-corpus/"
                        "real_corpus.json", encoding="utf-8"))
    v = (rc.get("totals") or {})["synthpng"]
    n = v["n"]
    out.append(("real", "synthpng", v["complete"] / n,
                v["complete"] / (v["complete"] + v["fp"]),
                v["complete"], n, v["fp"]))
    # the campaign carved only synthpng on the real corpus; hilgert's column
    # is the verified archive table, counted here rather than taken as a total
    import csv as _csv
    path = ("J:/synthpng/03-evaluation-evidence/"
            "real_sweep_5tool_full_table.csv")
    rows = list(_csv.DictReader(open(path, newline="", encoding="utf-8")))
    c = sum(1 for r in rows if (r.get("hilgert") or "").upper() == "COMPLETE")
    f = sum(1 for r in rows if (r.get("hilgert") or "").upper() == "FP")
    out.append(("real", "hilgert", c / len(rows),
                c / (c + f) if (c + f) else 0.0, c, len(rows), f))
    return out


NAME = {"synthpng": r"\textbf{PRISM}", "hilgert": "Hilgert et al.",
        "scalpel3": "Scalpel3", "photorec": "photorec", "scalpel": "scalpel",
        "foremost": "foremost"}


def tab_pr():
    rows = []
    last = None
    for label, tool, rec, pre, c, t, f in pr_points():
        if label != last:
            rows.append(r"\midrule" if last else "")
            rows.append(r"\multicolumn{6}{l}{\textit{%s}}\\"
                        % ("Reference" if label == "reference" else "Real"))
            last = label
        rows.append("%s & %s & %s & %s & %.3f & %.3f %s"
                    % (NAME.get(tool, tool), grp(t), grp(c), grp(f),
                       rec, pre, r"\\"))
    return head("tab:pr", "campaign run records; precision is "
                          "complete/(complete+false positive)") + \
        "\n".join(x for x in rows if x) + "\n", {"points": len(pr_points())}


# --------------------------------------------------------------- fig-pr

PANEL_A = dict(x0=16.0, xs=96.0, y0=-58.0, ys=48.0)     # recall 0..1, prec 0..1
PANEL_B = dict(x0=108.0, xs=386.67, y0=-58.0, ys=480.0,
               xoff=0.85, yoff=0.90)


def fig_pr():
    """Redraw the scatter from records, keeping the published axes."""
    pts = pr_points()
    L = []
    for label, tool, rec, pre, c, t, f in pts:
        if label == "reference":
            x = PANEL_A["x0"] + PANEL_A["xs"] * rec
            y = PANEL_A["y0"] + PANEL_A["ys"] * pre
        else:
            if tool not in ("synthpng", "hilgert"):
                continue
            x = PANEL_B["x0"] + PANEL_B["xs"] * (rec - PANEL_B["xoff"])
            y = PANEL_B["y0"] + PANEL_B["ys"] * (pre - PANEL_B["yoff"])
        style = "mine" if tool == "synthpng" else "them"
        L.append(r"\node[%s] at (%.1f,%.1f) {};" % (style, x, y))
        anch = "east" if rec > 0.5 else "west"
        dx = -1.8 if anch == "east" else 1.8
        bold = r",font=\scriptsize\bfseries" if tool == "synthpng" else ""
        L.append(r"\node[lbl,anchor=%s%s] at (%.1f,%.1f) {%s};"
                 % (anch, bold, x + dx, y,
                    NAME.get(tool, tool).replace(r"\textbf{", "").rstrip("}")
                    if tool == "synthpng" else NAME.get(tool, tool)))
    return head("fig:pr", "campaign run records, same axes as the published "
                          "figure") + "\n".join(L) + "\n", \
        {"markers": len(L) // 2}


# ------------------------------------------- stop reasons and withholding

from fp_stop_crosstab import load as load_stops, DESTRUCTIVE  # noqa: E402
from fp_withhold_posthoc import analyse as withhold_analyse   # noqa: E402
from fp_withhold_posthoc import ALL_CORPORA as WITHHOLD_CORPORA  # noqa: E402

CAMPAIGN = "J:/synthpng/07-campaign"

# Scenarios of reference-destructive in which BOTH files on the image are
# damaged. Named rather than inferred, and checked against the records: these
# two should be the two worst for memory-cap stops.
BOTH_DAMAGED = ("2_frags_1st_missing_end_2nd_missing_start",
                "2_frags_1st_missing_end_2nd_missing_start_with_filler")


def _per_scenario_stops(corpus):
    """scenario -> Counter of stop reasons, and FP rows, from the records."""
    from collections import Counter
    reasons, fps = load_stops(CAMPAIGN, corpus)
    stops, fprows = {}, Counter()
    for (scen, inst), (why, _src) in reasons.items():
        stops.setdefault(scen, Counter())[why] += 1
    for (scen, inst), rows in fps.items():
        if scen in stops:
            fprows[scen] += len(rows)
    return stops, fprows


def tab_refdestr_scenario():
    """Per scenario for reference-destructive, with its stop reasons."""
    from collections import Counter
    stops, fprows = _per_scenario_stops("reference-destructive")
    # complete and partial per scenario come from the run records
    import glob as _g
    per = {}
    for f in sorted(_g.glob(CAMPAIGN + "/phase1/reference-destructive/*.json")) \
            + sorted(_g.glob(CAMPAIGN + "/phase1/crash-rerun2/"
                             "reference-destructive/*.json")):
        j = json.load(open(f, encoding="utf-8"))
        for scen, b in (j.get("per_scenario") or {}).items():
            v = b.get("synthpng")
            if not v:
                continue
            d = per.setdefault(scen, Counter())
            for k in ("n", "truths", "complete", "partial", "fp"):
                d[k] += v.get(k) or 0
    rows = []
    worst = sorted(stops, key=lambda s: -stops[s]["cap"])[:2]
    tot = Counter()
    for scen in sorted(per):
        v, st = per[scen], stops.get(scen, Counter())
        for k in ("truths", "complete", "partial", "fp"):
            tot[k] += v[k]
        for k in ("cap", "budget", "completed"):
            tot[k] += st[k]
        mark = r"$\dagger$" if scen in BOTH_DAMAGED else ""
        mean, _med = scan_cells("reference-destructive", "synthpng",
                                keep=lambda x, _s=scen: x == _s)
        rows.append("%s%s & %d & %d & %s & %d %s"
                    % (plain_scenario(scen), mark,
                       v["truths"] - v["complete"], v["partial"], mean,
                       v["fp"], r"\\"))
    rows.append(r"\midrule")
    allmean, _ = scan_cells("reference-destructive", "synthpng")
    rows.append("All eleven & %d & %d & %s & %d %s"
                % (tot["truths"] - tot["complete"], tot["partial"], allmean,
                   tot["fp"], r"\\"))
    agree = set(worst) == set(BOTH_DAMAGED)
    note = ("a dagger means both files on this disk are damaged"
            if agree else
            "WARNING: the two named both-files-damaged scenarios are NOT the "
            "two worst for memory-cap stops; worst are %s" % (worst,))
    return head("tab:refdestrscen",
                "campaign run records, per-image stop reasons and per-output "
                "scanline fractions; " + note + ". The per-scenario stop "
                "columns are GONE: the campaign records carry stop counters "
                "per shard, not per scenario, so a per-scenario split can "
                "only be derived from peak memory and wall time, not proved. "
                "The recorded totals for the 550 disks are in the text. "
                "The file count is DAMAGED "
                "ground-truth files, the scenario's total less the companion "
                "files the damage spared; scanline recovery is the mean over "
                "the damaged files with recovered rows. Replication range in "
                "tab:sensitivity") + "\n".join(rows) + "\n", \
        {"scenarios": len(per), "cap": tot["cap"], "budget": tot["budget"],
         "dagger_matches_worst": agree}


def tab_fp_stop():
    """Wrong outputs and stop reasons -- RECORDED TOTALS ONLY.

    The per-disk cross-tabulation this table used to carry rested on a stop
    reason derived from peak memory and wall time: only 4 of the 550
    reference-destructive records carry stop_reason_source="recorded". The
    table is reduced to the counters the carver itself wrote, which are per
    shard and have no per-disk or per-scenario resolution.
    """
    from collections import Counter
    import glob as _g
    rows, t, rr = [], Counter(), Counter()
    KEYS = ("n", "crash", "budget_stop", "memcap_stop", "os_killed", "fp")
    for pat, acc in (
            (CAMPAIGN + "/phase1/reference-destructive/"
             "hilgert_full_shard*.json", t),
            (CAMPAIGN + "/phase1/crash-rerun2/reference-destructive/*.json",
             rr)):
        for f in sorted(_g.glob(pat)):
            j = json.load(open(f, encoding="utf-8"))
            v = (j.get("totals") or {}).get("synthpng") or {}
            for k in KEYS:
                acc[k] += v.get(k) or 0
    # The re-carve covers the SAME disks the first pass recorded as crashes,
    # so its images are not added to the disk count; its outcomes are.
    assert rr["n"] == t["crash"], (rr["n"], t["crash"])
    disks = t["n"] + t["crash"]
    for k in ("budget_stop", "memcap_stop", "os_killed", "fp"):
        t[k] += rr[k]
    mem = t["memcap_stop"]
    for label, val in (
            ("Test disks", disks),
            ("Wrong outputs", t["fp"]),
            (r"\cmidrule(lr){1-2}", None),
            ("Recorded: stopped at the memory limit", mem),
            ("Recorded: stopped at the time limit", t["budget_stop"]),
            ("Recorded: killed from outside", t["os_killed"]),
            ("Recorded: crashed, then carved again", t["crash"]),
            ("Finished within both limits", disks - mem - t["budget_stop"])):
        if val is None:
            rows.append(label)
        else:
            rows.append("%s & %d %s" % (label, val, r"\\"))
    return head("tab:fpstop",
                "campaign run records, totals block. REDUCED to the counters "
                "the carver recorded: a stop reason is recorded for only 4 of "
                "the 550 reference-destructive images, so this table no "
                "longer splits the wrong outputs by stop reason. Each of the "
                "4 crashes was carved again and the second carve recorded a "
                "memory-limit stop, so those 4 are inside the memory-limit "
                "count as well as listed on their own line") + \
        "\n".join(rows) + "\n", \
        {"disks": disks, "fp": t["fp"], "memcap": mem,
         "budget": t["budget_stop"]}


def tab_withhold():
    """POST-HOC: false positives if cap-stopped output had been withheld."""
    rep = withhold_analyse(CAMPAIGN, list(WITHHOLD_CORPORA))
    rows = []
    t = {"fp": 0, "kept": 0, "c": 0, "p": 0, "cap": 0}
    for b in rep["corpora"]:
        a, k, w = b["as_recorded"], b["if_cap_stops_withheld"], b["withheld"]
        t["fp"] += a["fp"]
        t["kept"] += k["fp"]
        t["c"] += w["complete"]
        t["p"] += w["partial"]
        t["cap"] += b["cap_stopped_images"]
        rows.append("%s & %d & %d & %d & %d & %d & %d %s"
                    % (plain_corpus(b["corpus"]), a["fp"], k["fp"],
                       w["fp"], w["complete"], w["partial"],
                       b["cap_stopped_images"], r"\\"))
    rows.append(r"\midrule")
    rows.append("all corpora & %d & %d & %d & %d & %d & %d %s"
                % (t["fp"], t["kept"], t["fp"] - t["kept"], t["c"], t["p"],
                   t["cap"], r"\\"))
    return head("tab:withhold",
                "POST-HOC counterfactual computed from the recorded outputs. "
                "The carver did not withhold anything; " + rep["rule"]) + "\n".join(rows) + "\n", \
        {"fp_before": t["fp"], "fp_after": t["kept"], "complete_lost": t["c"]}


def tab_emission_dev():
    """The ablation on the development cases, with an honest last column.

    The column make_tables.py called "Restarts correct" counted cases with at
    least one exact row, which is the superseded output-derived criterion.
    Correctness is the structural label and nothing else, so the column here
    counts what it can honestly count: how many restarts each rule emits from.
    """
    import glob as _g
    all_recs = [json.load(open(f, encoding="utf-8"))
                for f in sorted(_g.glob(DEV))]
    # Four of the 53 cases hit the 900 s per-case replay cap and carry no
    # measured quantity at all, so they cannot be a denominator for anything.
    # Excluding them leaves exactly the 49 cases the structural labels cover.
    recs = [r for r in all_recs if r.get("status") == "ok"]
    dropped = len(all_recs) - len(recs)
    rows = []
    for name, ekey, xkey in ((plain_rule("legacy"), "n_rows", "rows_exact"),
                             (plain_rule("runs"), "runs_emitted", "runs_exact"),
                             (plain_rule("suffix"), "suffix_exact",
                              "suffix_exact")):
        emitted = sum(r.get(ekey) or 0 for r in recs)
        exact = sum(r.get(xkey) or 0 for r in recs)
        emits = sum(1 for r in recs if (r.get(ekey) or 0) > 0)
        rows.append("%s & %s & %s & %s & %s & %d of %d %s"
                    % (name, grp(emitted), grp(exact), grp(emitted - exact),
                       pctstr(exact, emitted), emits,
                       len(recs), r"\\"))
    ok, bad = n_struct(STRUCT_DEV)
    assert ok + bad == len(recs), (ok, bad, len(recs))
    return head("tab:emissiondev",
                "03-evaluation-evidence/taint_pixel_v2, the %d measurable "
                "development cases; the last column counts restarts the rule "
                "emits from, NOT restarts that are correct -- correctness is "
                "the structural label, which is %d correct syncs and %d false "
                "of the same %d cases"
                % (len(recs), ok, bad, ok + bad)) \
        + "\n".join(rows) + "\n", \
        {"cases": len(recs), "dropped": dropped}


# ------------------------------------------------------- the firing census

FIRING = "J:/synthpng/08-session-evidence/firing"
GT = {"ref": ("J:/synthpng/02-datasets/Hilgert_Dataset/ground-truth/"
              "ground-truth",
              "J:/synthpng/02-datasets/Hilgert_Dataset/png-source-files/"
              "png-source-files"),
      "real": ("J:/synthpng/05-real-destructive/ground-truth/ground-truth",
               "J:/synthpng/05-real-destructive/png-source-files/"
               "png-source-files")}

# T12 uses exactly the same plain scenario names as T4, from one table, so
# the two cannot word the same scenario differently. The old abbreviations
# ("2 frags, 1st missing end, 2nd non-sequential") wrapped badly in a narrow
# column and ran into the next one.
from plainwords import SCENARIOS as _SCEN                    # noqa: E402

ROWNAME = dict(_SCEN)


def _shape(gt_dir, src_dir, scen):
    """Damage shape per ground-truth file, from the positions on the disk.

    A position absent from the ground truth is a piece of the file that is
    not on the medium anywhere. Position 0 absent means the header is gone;
    a gap in the middle means a hole with a tail after it; contiguous from
    zero but short of the source size means the end is gone.
    """
    from collections import Counter
    sizes = {os.path.basename(p): os.path.getsize(p)
             for p in glob.glob(os.path.join(src_dir, "*"))}
    out = Counter()
    for f in sorted(glob.glob(os.path.join(gt_dir, scen, "*.json"))):
        j = json.load(open(f, encoding="utf-8"))
        for fl in j["files"]:
            pos = sorted(int(x["position"]) for x in fl["fragments"])
            nb = sum(x["end_byte"] - x["start_byte"] for x in fl["fragments"])
            full = sizes.get(os.path.basename(fl["name"]))
            if 0 not in pos:
                out["header"] += 1
            elif pos != list(range(len(pos))):
                out["hole"] += 1
            elif full is not None and nb < full:
                out["end"] += 1
            else:
                out["intact"] += 1
            out["files"] += 1
    return out


def _firing(corpus, scen):
    """Reached the path, restart accepted, budget spent -- from the logs.

    "Budget spent" counts images that reached the recovery path with the
    search budget already exhausted, so no restart was attempted; that is
    the definition that reproduces the published row, and it is narrower
    than the count of budget-exhausted images.
    """
    reached = accepted = budget = 0
    for f in sorted(glob.glob(os.path.join(FIRING, corpus,
                                           "%s__*.json" % scen))):
        j = json.load(open(f, encoding="utf-8"))
        ms = [fl.get("miss_recovery") for fl in (j.get("files") or [])]
        ms = [m for m in ms if isinstance(m, dict)]
        reached += len(ms)
        accepted += sum(1 for m in ms if (m.get("rows_tail") or 0) > 0)
        if j.get("budget_exhausted") and ms:
            budget += 1
    return reached, accepted, budget


CHUNK_REC = "J:/synthpng/07-campaign/heldout/chunkcount-records"
CHUNK_EVID = "J:/synthpng/07-campaign/phase1/chunkcount/evidence"
MIDDLE = "3frag_missing_middle__c"


def _chunk_source(scen, inst):
    g = json.load(open(os.path.join(CHUNK_GT, scen, "%s.img.json" % inst),
                       encoding="utf-8"))
    return os.path.basename(g["files"][0]["name"])


def _funnel140():
    """(disks, signature after the gap, entry accepted, emitted, no-signature,
    signature-but-no-entry, withheld, memory-limit) for the 140."""
    import glob as _g
    rows = []
    for p in sorted(_g.glob(CHUNK_REC + "/*.json")):
        b = os.path.basename(p)[:-5]
        scen, inst = b.rsplit("__", 1)
        if not scen.startswith(MIDDLE):
            continue
        d = json.load(open(p, encoding="utf-8"))
        mr = None
        for f in d.get("files") or []:
            if f.get("miss_recovery"):
                mr = f["miss_recovery"]
                break
        gt = os.path.join(CHUNK_GTD, scen, inst + ".img.json")
        frs = sorted((int(f2["position"]), int(f2["start_byte"]))
                     for f1 in json.load(open(gt, encoding="utf-8"))["files"]
                     for f2 in f1["fragments"])
        img = os.path.join(CHUNK_IMG, scen, inst + ".img")
        with open(img, "rb") as fh:                 # bytes after the hole
            fh.seek(frs[1][1])
            tail = fh.read()
        sig, i = 0, 0
        while True:
            i = tail.find(b"IDAT", i)
            if i < 0:
                break
            sig += 1
            i += 4
        rows.append({"blocks": int(scen.split("__c")[1]), "sig": sig,
                     "has_mr": mr is not None,
                     "entry": (mr or {}).get("bit_offset") is not None,
                     "emit": ((mr or {}).get("rows_tail") or 0) > 0})
    n = len(rows)
    withsig = [r for r in rows if r["sig"]]
    entry = [r for r in rows if r["entry"]]
    emit = [r for r in rows if r["emit"]]
    memcap = [r for r in rows if not r["has_mr"]]
    held = [r for r in rows if r["entry"] and not r["emit"]]
    nosig = [r for r in rows if not r["sig"]]
    noentry = [r for r in withsig if r["has_mr"] and not r["entry"]]
    # the nesting the table asserts
    assert not [r for r in entry if not r["sig"]], "entry without a signature"
    assert all(r["sig"] for r in memcap), "memory stop without a signature"
    assert len(nosig) + len(noentry) + len(held) + len(emit) + len(memcap) == n
    return {"disks": n, "withsig": len(withsig), "entry": len(entry),
            "emit": len(emit), "nosig": len(nosig), "noentry": len(noentry),
            "held": len(held), "memcap": len(memcap)}


def tab_funnel():
    f = _funnel140()
    rows = [
        r"\multicolumn{3}{l}{\textit{Where recovery stops}}\\",
        "Test disks & %d & \\\\" % f["disks"],
        r"\quad a data-chunk header survives after the destroyed part & %d & "
        r"%d have none \\" % (f["withsig"], f["nosig"]),
        r"\quad\quad the carver accepted an entry point & %d & %d found no "
        r"entry \\" % (f["entry"], f["noentry"]),
        r"\quad\quad\quad the rule wrote at least one row & %d & %d had "
        r"every row withheld \\" % (f["emit"], f["held"]),
        r"\midrule",
        r"\multicolumn{3}{l}{\textit{Counted separately, not a later "
        r"stage}}\\",
        r"Abandoned at the memory limit & %d & no record of how far it got "
        r"\\" % f["memcap"],
    ]
    return head("tab:funnel",
                "07-campaign/heldout/chunkcount-records joined to the "
                "chunk-count ground truth and disk images. The signature "
                "count is read from the disk at and after the start of the "
                "surviving fragment that follows the destroyed one. The first "
                "three steps nest and the generator asserts it: no disk "
                "accepted an entry point without a surviving header. The "
                "memory-limit disks are not a fourth stage -- "
                "attempt_miss_recovery() is itself what raises the cap "
                "(carve.py:807-816, 'the restart sweep is where the cap "
                "actually bites') and no miss_recovery block is written, so "
                "the records cannot say whether they had found an entry. All "
                "five did have a surviving header, which the generator also "
                "asserts. The right-hand column and the indented left column "
                "sum to the disk count") + "\n".join(rows) + "\n", f


def tab_blockrestart():
    """Restart behaviour on the 140 middle-overwritten block-count disks.

    Every figure comes from the frozen campaign's own per-image records, which
    carry a miss_recovery block per written file: the bit offset the restart
    entered at, the rows the validated head gave, the first row after the gap
    and the rows written after it. This is the table tab:firing could not be:
    tab:firing is a development census from 6 December under the superseded
    emission rule, and the campaign kept no per-image restart record for the
    reference corpus. It did keep one here.
    """
    from collections import Counter
    import csv as _csv
    import glob as _g
    verdict = {}
    for p in _g.glob(CHUNK_EVID + "/outputs*.csv"):
        for r in _csv.DictReader(open(p, newline="", encoding="utf-8")):
            if r["scenario"].startswith(MIDDLE):
                verdict[(r["scenario"], r["instance"])] = r["verdict"]
    per = {}
    for p in sorted(_g.glob(CHUNK_REC + "/*.json")):
        b = os.path.basename(p)[:-5]
        scen, inst = b.rsplit("__", 1)
        if not scen.startswith(MIDDLE):
            continue
        d = json.load(open(p, encoding="utf-8"))
        mr = None
        for f in d.get("files") or []:
            if f.get("miss_recovery"):
                mr = f["miss_recovery"]
                break
        c = int(scen.split("__c")[1])
        s = per.setdefault(c, {"disks": 0, "acc": 0, "tail": 0, "top": 0,
                               "fp": 0, "pairs": set(), "accsrcs": set()})
        src = _chunk_source(scen, inst)
        s["disks"] += 1
        if mr and (mr.get("rows_tail") or 0) > 0:
            s["acc"] += 1
            s["tail"] += mr["rows_tail"]
            s["accsrcs"].add(src)
            # emitted_runs ends are INCLUSIVE
            for a, b2 in mr.get("emitted_runs") or []:
                for i in range(a, b2 + 1):
                    s["pairs"].add((src, i))
            assert verdict.get((scen, inst)) == "PARTIAL", (scen, inst)
        elif verdict.get((scen, inst)) == "PARTIAL":
            s["top"] += 1
        else:
            # no row anywhere matched an original: the carve wrote only a
            # wrong output. Every one of these is a memory-limit stop.
            s["fp"] += 1
            assert d.get("memory_cap_exceeded"), (scen, inst)
    rows, t = [], Counter()
    tpairs, tacc = set(), set()
    for c in sorted(per):
        s = per[c]
        for k in ("disks", "acc", "tail", "top", "fp"):
            t[k] += s[k]
        tpairs |= s["pairs"]
        tacc |= s["accsrcs"]
        rows.append("%s & %d & %d & %s & %s & %d & %d & %d %s"
                    % (grp(c), s["disks"], s["acc"], grp(s["tail"]),
                       grp(len(s["pairs"])), s["top"], s["fp"],
                       len(s["accsrcs"]), r"\\"))
    assert t["acc"] + t["top"] + t["fp"] == t["disks"], t
    rows.append(r"\midrule")
    rows.append("all seven & %d & %d & %s & %s & %d & %d & %d %s"
                % (t["disks"], t["acc"], grp(t["tail"]), grp(len(tpairs)),
                   t["top"], t["fp"], len(tacc), r"\\"))
    return head("tab:blockrestart",
                "07-campaign/heldout/chunkcount-records, the miss_recovery "
                "block of each per-image record, joined by scenario and "
                "instance to the verdicts in 07-campaign/phase1/chunkcount/"
                "evidence. FROZEN CAMPAIGN data, unlike tab:firing. A disk "
                "counts as having an accepted restart when rows_tail exceeds "
                "nought. The distinct-position column counts (image, row) "
                "pairs over the inclusive emitted_runs. Each image is carved "
                "once at each block count, so within one line of the table "
                "no image recurs and the two columns agree; they part only "
                "in the total, where a restart accepted at several block "
                "counts returns many of the same rows again. The three outcome columns are disjoint and sum to the "
                "disk count: a restart accepted, only the head returned, and "
                "no row matching the original anywhere; the generator "
                "asserts both the sum and that every disk in the last of the "
                "three is a memory-limit stop. The first two added together "
                "are the partial recoveries of tab:chunkcount. The last "
                "column counts source images, and every block count draws "
                "on all 20, so 20 minus it is the number of images no "
                "restart succeeded on at that "
                "granularity") + "\n".join(rows) + "\n", \
        {"disks": t["disks"], "accepted": t["acc"], "rows_after": t["tail"],
         "distinct_rows": len(tpairs), "top_only": t["top"],
         "wrong_only": t["fp"], "sources_with_a_restart": len(tacc)}


def tab_firing():
    from collections import Counter
    first = json.load(open(sorted(glob.glob(os.path.join(
        FIRING, "ref", "*.json")))[0], encoding="utf-8"))
    rows, grand = [], Counter()
    # The census covers both destructive corpora. Their plain names come from
    # plainwords so T12 and T1 cannot call the same set two different things.
    for corpus, title in (("ref", plain_corpus("reference-destructive")),
                          ("real", plain_corpus("derived-destructive"))):
        gt_dir, src_dir = GT[corpus]
        scens = sorted(d for d in os.listdir(gt_dir) if "missing" in d)
        sub = Counter()
        rows.append(r"\multicolumn{8}{l}{\textit{%s}}\\" % title)
        for scen in scens:
            sh = _shape(gt_dir, src_dir, scen)
            re_, acc, bud = _firing(corpus, scen)
            for k, v in sh.items():
                sub[k] += v
            sub["reached"] += re_
            sub["accepted"] += acc
            sub["budget"] += bud
            rows.append("%s & %d & %d & %d & %d & %d & %s & %d %s"
                        % (ROWNAME.get(scen, scen.replace("_", r"\_")),
                           sh["files"], sh["hole"], sh["end"], sh["header"],
                           re_, (r"\textbf{%d}" % acc) if acc else "0", bud,
                           r"\\"))
        rows.append(r"\cmidrule(lr){1-8}")
        rows.append("Subtotal & %d & %d & %d & %d & %d & %d & %d %s"
                    % (sub["files"], sub["hole"], sub["end"], sub["header"],
                       sub["reached"], sub["accepted"], sub["budget"], r"\\"))
        for k, v in sub.items():
            grand[k] += v
    rows.append(r"\midrule")
    rows.append(r"\textbf{Total} & %s & %d & %d & %d & %d & %d & %d \\"
                % (grp(grand["files"]), grand["hole"], grand["end"],
                   grand["header"], grand["reached"], grand["accepted"],
                   grand["budget"]))
    ok, bad = n_struct(STRUCT_DEV)
    dev = load(DEV, ("runs_emitted",))
    cfg = ("run of %s, validator %s, block size %d B, max runs %d, "
           "anchor mode known, legacy emission, no per-image time budget"
           % (first.get("started", "?")[:10], first.get("validator"),
              first.get("blocksize") or 0, first.get("max_runs") or 0))
    return head("tab:firing",
                "DEVELOPMENT-CASE CENSUS, not the frozen campaign. "
                "Decision logs from 08-session-evidence/firing (%s). "
                "Damage shape derived from each corpus's ground truth; "
                "reached/accepted/budget from the logs. Of the %d accepted "
                "restarts, %d of the %d measurable ones are correct syncs "
                "under the structural label."
                % (cfg, grand["accepted"], ok, ok + bad)) \
        + "\n".join(rows) + "\n", \
        {"files": grand["files"], "accepted": grand["accepted"],
         "reached": grand["reached"], "budget": grand["budget"]}


TABLES = {
    "tab-datasets.tex": tab_datasets,
    "tab-carvers.tex": tab_carvers,
    "tab-hypotheses.tex": tab_hypotheses,
    "tab-emission-held.tex": tab_emission_held,
    "tab-emission-dev.tex": tab_emission_dev,
    "tab-refdestr-scenario.tex": tab_refdestr_scenario,
    "tab-fp-stop.tex": tab_fp_stop,
    "tab-withhold.tex": tab_withhold,
    "tab-firing.tex": tab_firing,
    "tab-funnel.tex": tab_funnel,
    "tab-blockrestart.tex": tab_blockrestart,
    "tab-pr.tex": tab_pr,
    "fig-pr-points.tex": fig_pr,
}


def self_check():
    assert grp(18181) == "18{,}181", grp(18181)
    pre = prereg_text()
    assert "inexact" in pre["H1"][0].lower() or "inexact" in pre["H1"][1], pre["H1"]
    assert "false sync" in pre["H2"][0].lower() + pre["H2"][1].lower()
    ok, bad = n_struct(STRUCT_DEV)
    assert (ok, bad) == (43, 6), (ok, bad)
    ok, bad = n_struct(STRUCT_HELD)
    assert (ok, bad) == (31, 0), (ok, bad)
    # The held-out rows are counted from the carver's own emitted_runs, whose
    # ends are INCLUSIVE. An earlier version derived the row numbers from the
    # stride and assumed one consecutive block per case, which overstated the
    # distinct positions as 11,556.
    pv = held_provenance()
    assert (pv["cases"], pv["sources"], pv["rows"], pv["distinct_rows"]) \
        == (31, 9, 18181, 7521), pv
    # the published Ours marker sits at x=79.1 for recall 1315/2000
    x = PANEL_A["x0"] + PANEL_A["xs"] * (1315 / 2000)
    assert abs(x - 79.1) < 0.05, x
    print("self-check OK: pre-registered wording found in the deposit, "
          "structural label counts are 43/6 and 31/0, the axis transform "
          "reproduces the published marker position")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--outdir", default=OUTDIR)
    ap.add_argument("--self-check", action="store_true")
    a = ap.parse_args()
    if a.self_check:
        return self_check()
    os.makedirs(a.outdir, exist_ok=True)
    for name, fn in TABLES.items():
        body, info = fn()
        with open(os.path.join(a.outdir, name), "w", encoding="utf-8",
                  newline="\n") as f:
            f.write(body)
        print("%-24s %s" % (name, info))
    print("written to %s" % a.outdir)


if __name__ == "__main__":
    main()
