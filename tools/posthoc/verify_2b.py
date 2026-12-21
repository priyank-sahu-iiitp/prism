r"""Hash-verify the scalpel / scalpel3 copies on I: against the campaign CSVs.

Each CSV row names an output file and its sha256. Files live under
<root>/<scenario>/<instance>/<output>. Report match / mismatch / missing.
"""
import csv
import glob
import hashlib
import os
import sys

JOBS = [
    ("scalpel",
     "J:/synthpng/07-campaign/phase2/reference-destructive/evidence",
     "I:/synthpng-outputs-550/campaign-scalpel-carved"),
    ("scalpel3-0",
     "J:/synthpng/07-campaign/baselines/reference-scalpel3/evidence0",
     "I:/synthpng-outputs-550/campaign-scalpel3-carved-0"),
    ("scalpel3-1",
     "J:/synthpng/07-campaign/baselines/reference-scalpel3/evidence1",
     "I:/synthpng-outputs-550/campaign-scalpel3-carved-1"),
]


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def locate(root, scen, inst, tool, out):
    """Layout is <root>/<scenario>__<instance>__<tool>/<tool dirs>/<file>."""
    base = os.path.join(root, "%s__%s__%s" % (scen, inst, tool))
    for dp, _dn, fn in os.walk(base):
        if out in fn:
            return os.path.join(dp, out)
    return None


for name, evid, root in JOBS:
    rows = []
    for p in sorted(glob.glob(evid + "/outputs*.csv")):
        with open(p, newline="", encoding="utf-8") as fh:
            rows.extend(list(csv.DictReader(fh)))
    match = mismatch = missing = 0
    bad = []
    for i, r in enumerate(rows):
        f = locate(root, r["scenario"], r["instance"], r["tool"], r["output"])
        if f is None:
            missing += 1
            if len(bad) < 5:
                bad.append("MISSING %s/%s/%s" % (r["scenario"], r["instance"],
                                                 r["output"][:60]))
            continue
        if sha256(f) == r["sha256"]:
            match += 1
        else:
            mismatch += 1
            if len(bad) < 5:
                bad.append("MISMATCH " + f)
        if i % 500 == 0:
            sys.stderr.write("  %s %d/%d\n" % (name, i, len(rows)))
            sys.stderr.flush()
    print("%-12s rows=%-6d match=%-6d mismatch=%-4d missing=%-4d"
          % (name, len(rows), match, mismatch, missing))
    for b in bad:
        print("    " + b)
    sys.stdout.flush()
