"""Audit per-output evidence CSVs: skip malformed rows, and report every one.

Why this exists. A run killed mid-write leaves a partial line with no trailing
newline. Opening the file in append mode on resume writes the next record onto
that line, so two records become one and both are lost. The archived
allocation-unit evidence carries 11 such rows across 8 shard files, e.g.

    3frag_missing_middle,1,hilger3frag_missing_middle,1,synthpng,0.png,...

Each shard already writes its own file, so this is truncation, not shards
interleaving. hilgert_dataset_eval.py now inserts the missing newline before
appending, which stops one bad row from taking the next one with it. The
truncated row itself is still a genuinely incomplete record, so any reader of
this evidence has to skip it rather than trust it -- and say that it did.

Usage:
  py tools/audit_evidence.py <dir-or-csv> [more...]
  py tools/audit_evidence.py --self-check

Exit status is 0 even when rows are skipped: a malformed row is a known
condition to be reported, not a reason to refuse. A caller that wants to
refuse should read the count.
"""
from __future__ import annotations

import csv
import glob
import os
import sys

TOOLS = ("synthpng", "hilgert", "scalpel3", "foremost", "scalpel", "photorec")
FIELDS = ("scenario", "instance", "tool", "output", "bytes", "sha256",
          "verdict", "duplicate", "matched", "row_fraction")
VERDICTS = ("COMPLETE", "PARTIAL", "FP", "NONE")


def row_problem(r: dict) -> str | None:
    """Why this row cannot be trusted, or None if it is well formed."""
    if any(r.get(f) is None for f in FIELDS):
        return "short row (%d of %d fields)" % (
            sum(r.get(f) is not None for f in FIELDS), len(FIELDS))
    tool = (r.get("tool") or "").strip()
    if tool not in TOOLS:
        return "tool field is %r" % tool[:40]
    h = (r.get("sha256") or "").strip()
    if len(h) != 64 or any(c not in "0123456789abcdef" for c in h):
        return "sha256 is %d chars" % len(h)
    if (r.get("verdict") or "").strip() not in VERDICTS:
        return "verdict is %r" % (r.get("verdict") or "")[:30]
    try:
        int(r["bytes"])
    except (TypeError, ValueError):
        return "bytes is %r" % str(r.get("bytes"))[:20]
    return None


def audit(paths) -> tuple[int, int, list]:
    """(good rows, skipped rows, [(file, line, why, excerpt)])."""
    good = skipped = 0
    bad = []
    for p in paths:
        with open(p, newline="", encoding="utf-8", errors="replace") as fh:
            for i, r in enumerate(csv.DictReader(fh), start=2):
                why = row_problem(r)
                if why is None:
                    good += 1
                else:
                    skipped += 1
                    excerpt = ",".join(
                        str(r.get(f) or "") for f in FIELDS[:3])[:60]
                    bad.append((p, i, why, excerpt))
    return good, skipped, bad


def expand(args) -> list:
    out = []
    for a in args:
        if os.path.isdir(a):
            out += sorted(glob.glob(os.path.join(a, "**", "outputs*.csv"),
                                    recursive=True))
        else:
            out.append(a)
    return out


def _self_check() -> None:
    import tempfile
    header = ",".join(FIELDS) + "\n"
    h = "a" * 64
    ok = "s1,0,synthpng,0.png,123,%s,COMPLETE,0,x.png,1.0\n" % h
    cases = [
        (ok, 1, 0, "a well formed row"),
        # the real archived shape: a truncated row glued to the next one
        ("s1,0,hilgers1,1,synthpng,0.png,123,%s,COMPLETE,0,x.png,1.0\n" % h,
         0, 1, "two records glued into one"),
        ("s1,0,synthpng,0.png,123,deadbeef,COMPLETE,0,x.png,1.0\n",
         0, 1, "short sha256"),
        ("s1,0,synthpng,0.png,notanint,%s,COMPLETE,0,x.png,1.0\n" % h,
         0, 1, "non-numeric bytes"),
        ("s1,0,synthpng,0.png,123,%s,WAT,0,x.png,1.0\n" % h,
         0, 1, "unknown verdict"),
        ("s1,0,synthpng\n", 0, 1, "short row"),
    ]
    for body, exp_good, exp_bad, label in cases:
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "outputs_shard0of1.csv")
            with open(p, "w", newline="", encoding="utf-8") as fh:
                fh.write(header + body)
            g, s, bad = audit([p])
            assert (g, s) == (exp_good, exp_bad), (label, g, s, bad)
    # a good row still counts when it follows a bad one
    with tempfile.TemporaryDirectory() as td:
        p = os.path.join(td, "outputs_shard0of1.csv")
        with open(p, "w", newline="", encoding="utf-8") as fh:
            fh.write(header + "s1,0,synthpng\n" + ok)
        g, s, _ = audit([p])
        assert (g, s) == (1, 1), (g, s)
    print("audit_evidence self-check OK (6 row shapes, and recovery after a "
          "bad row)")


def main() -> int:
    if "--self-check" in sys.argv:
        _self_check()
        return 0
    paths = expand(sys.argv[1:])
    if not paths:
        print(__doc__.strip().splitlines()[-4], file=sys.stderr)
        return 2
    good, skipped, bad = audit(paths)
    print("%d files, %d rows trusted, %d skipped" % (len(paths), good, skipped))
    for p, line, why, excerpt in bad:
        print("  SKIP %s:%d  %s  | %s" % (os.path.basename(p), line, why,
                                          excerpt))
    if skipped:
        print("\n%d malformed row(s) skipped and reported above. These are "
              "truncation damage from runs killed mid-write; the records are "
              "incomplete, not merely misformatted, so they cannot be "
              "recovered from the CSV." % skipped)
    return 0


if __name__ == "__main__":
    sys.exit(main())
