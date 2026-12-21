r"""Generate tab-oracle.tex from the benchmark's own records.

Reads oracle-bench.json written by tools/bench_oracle.py and emits the
tabular body. Until that file exists the old verbatim extract from main.tex
stays where it is, untouched, so the reading copy never loses the table --
it just carries a line saying it was transcribed rather than generated.

Self-check: python tools/make_oracle_table.py --self-check
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from plainwords import oracle as plain_oracle  # noqa: E402


def grp(n):
    """Thousands separator the way the rest of the tables write it."""
    return "{:,}".format(int(n)).replace(",", "{,}")


# oracle-freeze/ holds the stopped 14 Dec partial run (see its
# PARTIAL-RUN-FAILED.md) and must not be read as a result; oracle-freeze-2 is
# the run that excludes the screening-only configuration.
BENCH = ("J:/synthpng/03-evaluation-evidence/timing-evidence/"
         "oracle-freeze-2/oracle-bench.json")
OUT = ("../paper-journal/generated-campaign/"
       "tab-oracle.tex")


def rows_from(b):
    """One LaTeX row per configuration.

    Bolding rules, deliberately narrow: the fastest time is bolded only among
    configurations that actually recovered the file, because a configuration
    that loses the file is not fast; a count is bolded only when it is the
    lowest of at least two measured values, so a column with a single value
    has nothing to compare and nothing to bold. A configuration that did not
    recover the file is starred.
    """
    cfg = b["configurations"]
    cands = [c["candidates"] for c in cfg if c["candidates"] is not None]
    screens = [c["screens"] for c in cfg if c["screens"] is not None]
    times = [c["median_ms"] for c in cfg if c["recovers_file"]]
    lo_c = min(cands) if len(cands) > 1 else None
    lo_s = min(screens) if len(screens) > 1 else None
    lo_t = min(times) if times else None
    rows = []
    for c in cfg:
        label = plain_oracle(c["label"]) + ("$^{*}$"
                                           if not c["recovers_file"] else "")
        cell_c = grp(c["candidates"])
        if lo_c is not None and c["candidates"] == lo_c:
            cell_c = r"\textbf{%s}" % cell_c
        if c["screens"] is None:
            cell_s = "n/a"
        else:
            cell_s = grp(c["screens"])
            if lo_s is not None and c["screens"] == lo_s:
                cell_s = r"\textbf{%s}" % cell_s
        cell_t = grp(c["median_ms"])
        if lo_t is not None and c["recovers_file"] and c["median_ms"] == lo_t:
            cell_t = r"\textbf{%s}" % cell_t
        rows.append("%s & %s & %s & %s\\,ms \\\\"
                    % (label, cell_c, cell_s, cell_t))
    return rows


def determinism(b):
    """Determinism is only meaningful for a configuration that finishes.

    A configuration stopped by the wall-clock budget has tested however many
    orderings the host let it test in 300 s, so its candidate count is a
    throughput measure and varies with host state; that is expected and is
    reported as a range, not as non-determinism. A configuration that
    terminates on its own must give the same counts every repetition, and if
    it does not, that is a defect and is said so.
    """
    stopped = [c for c in b["configurations"] if not c["recovers_file"]]
    own = [c for c in b["configurations"] if c["recovers_file"]]
    out = []
    if stopped:
        out.append("the starred configuration%s stopped by the %d\\,s budget "
                   "on every repetition, so %s candidate count is what the "
                   "host allowed in that time (%s) rather than a property of "
                   "the configuration, and the column reports the lowest"
                   % ("s are" if len(stopped) > 1 else " is",
                      round(b["budget_s"]),
                      "their" if len(stopped) > 1 else "its",
                      "; ".join("%s, %s over %d repetitions"
                                % (plain_oracle(c["label"]),
                                   grp_range(b, c["label"]),
                                   b["reps"]) for c in stopped)))
    firm = [c for c in own if c["candidates_deterministic"]
            and c["screens_deterministic"]]
    loose = [c for c in own if c not in firm]
    if firm:
        out.append("%s terminates on its own with identical candidate and "
                   "screen counts in all %d repetitions"
                   % (", ".join(plain_oracle(c["label"]) for c in firm),
                      b["reps"]))
    if loose:
        out.append("%s VARIES in candidate or screen count across "
                   "repetitions, which for a configuration that terminates "
                   "on its own is a defect and not host noise"
                   % ", ".join(plain_oracle(c["label"]) for c in loose))
    return ". ".join(out)


def grp_range(b, label):
    """The spread of a budget-truncated row's candidate counts."""
    v = [r["candidates"] for r in b.get("repetitions") or []
         if r["label"] == label] or [0]
    return "%s to %s" % (grp(min(v)), grp(max(v)))


def provenance(b):
    return ("microbenchmark re-run of %s under the frozen carver tree %s on "
            "one %s-byte image carved from %s; medians of %d repetitions, "
            "%d MB free at the start and never below %d MB. %s. Candidates "
            "counts orderings reaching the acceptance test, the only test the "
            "checksum configurations apply; screens counts constant-time "
            "completion checks, which exist only in the stream "
            "configurations, so the two columns measure different work. A "
            "starred configuration did not recover the file within the "
            "budget, so its time is a timeout and not a search cost."
            % (b["generated"][:10], b["frozen_tree"][:12],
               grp(b["truth_bytes"]), os.path.basename(b["image"]),
               b["reps"], b["free_mb_at_start"], b["free_mb_min_seen"],
               determinism(b)))


def main():
    if not os.path.exists(BENCH):
        print("no benchmark records at %s -- tab-oracle.tex left as the "
              "verbatim extract" % BENCH)
        return 1
    b = json.load(open(BENCH, encoding="utf-8"))
    # The header is concatenated, not %-formatted: the LaTeX comment markers
    # are literal per cent signs and "% G" is a float conversion.
    body = ("% GENERATED by tools/make_oracle_table.py -- do not edit.\n"
            "% table   : tab:oracle\n"
            "% sources : " + provenance(b) + "\n"
            + "\n".join(rows_from(b)) + "\n")
    with open(OUT, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(body)
    print("tab-oracle.tex  %s" % {c["label"]: c["median_ms"]
                                  for c in b["configurations"]})
    return 0


def self_check():
    b = {"generated": "2026-12-14T12:00:00", "frozen_tree": "9" * 40,
         "image": "x/frag4_512.dd", "truth_bytes": 13652, "reps": 3,
         "free_mb_at_start": 6000, "free_mb_min_seen": 5800,
         "budget_s": 300.0,
         # A is budget-stopped, so its candidate count varies by design; the
         # others terminate on their own and must not vary.
         "repetitions": [{"label": "A", "candidates": c} for c in
                         (48124, 51200, 60000)]
         + [{"label": lb, "candidates": n} for lb, n in
            (("B", 2975439), ("C", 1), ("D", 1))] * 3,
         "configurations": [
             {"label": "A", "candidates": 48124, "screens": None,
              "median_ms": 365.0, "recovers_file": False,
              "candidates_deterministic": True,
              "screens_deterministic": True},
             {"label": "B", "candidates": 2975439, "screens": None,
              "median_ms": 22786.0, "recovers_file": True,
              "candidates_deterministic": True,
              "screens_deterministic": True},
             {"label": "C", "candidates": 1, "screens": 2958638,
              "median_ms": 15488.0, "recovers_file": True,
              "candidates_deterministic": True,
              "screens_deterministic": True},
             {"label": "D", "candidates": 1, "screens": 61,
              "median_ms": 24.0, "recovers_file": True,
              "candidates_deterministic": True,
              "screens_deterministic": True}]}
    r = rows_from(b)
    assert r[0].startswith(r"A$^{*}$ & 48{,}124 & n/a & 365\,ms"), r[0]
    assert r[2] == r"C & \textbf{1} & 2{,}958{,}638 & 15{,}488\,ms \\", r[2]
    assert r[3] == r"D & \textbf{1} & \textbf{61} & \textbf{24}\,ms \\", r[3]
    # the unrecovered configuration is never the fastest, even at 365 ms
    assert r"\textbf{365}" not in r[0]
    # A is budget-stopped: its spread is reported as a range, not a defect
    prov = provenance(b)
    assert "48{,}124 to 60{,}000" in prov, prov
    assert "VARIES" not in prov, prov
    assert "timeout and not a search cost" in prov
    # a configuration that terminates on its own and still varies IS a defect
    b["configurations"][2]["candidates_deterministic"] = False
    assert "VARIES" in provenance(b)
    # and a budget-stopped one that varies is still not called a defect
    b["configurations"][2]["candidates_deterministic"] = True
    b["configurations"][0]["candidates_deterministic"] = False
    assert "VARIES" not in provenance(b)
    print("self-check OK: a configuration that loses the file is never bolded "
          "as fastest, a budget-stopped row's candidate spread is reported as "
          "a range, and variation in a row that terminates on its own is "
          "called a defect")
    return 0


if __name__ == "__main__":
    sys.exit(self_check() if "--self-check" in sys.argv else main())
