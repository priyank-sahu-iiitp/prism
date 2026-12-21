r"""Generate tab:chunkslice -- the extension corpus sliced by IDAT chunk count.

The slice needs a per-image data-chunk count. The dataset manifest already
carries one (`idat_chunks` in Hilgert_Extended/manifest.csv), so nothing has to
be recounted to build the table -- but a manifest column is a claim, not a
measurement, so this script re-counts the chunks in each source PNG by walking
its chunk headers and refuses to emit a table if any count disagrees.

Per-image verdicts come from the per-output evidence CSVs, not from scenario
totals: synthpng from the frozen campaign unioned with the crash re-run, and
hilgert from the verified archive, the same split every other table uses.

Self-check: python tools/make_chunkslice.py --self-check
"""
import argparse
import csv
import glob
import os
import struct
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from numfmt import ci as cistr, pct as pctstr, rhu  # noqa: E402
from make_tables import wilson                  # noqa: E402

DATASET = "J:/synthpng/02-datasets/Hilgert_Extended"
SRC = DATASET + "/png-source-files/png-source-files"
OURS = ["J:/synthpng/07-campaign/phase1/extension/evidence/outputs_*.csv",
        "J:/synthpng/07-campaign/phase1/crash-rerun2/extension/evidence/"
        "outputs_*.csv"]
THEIRS = ["J:/synthpng/03-evaluation-evidence/hilgert_ext_evidence/"
          "outputs_*.csv"]
OUT = ("../paper-journal/generated-campaign/"
       "tab-chunkslice.tex")

PNG_SIG = b"\x89PNG\r\n\x1a\n"


def count_idat(path):
    """Walk the chunk headers and count IDATs. Reads lengths, not payloads."""
    with open(path, "rb") as f:
        if f.read(8) != PNG_SIG:
            raise ValueError("not a PNG: %s" % path)
        n = 0
        while True:
            head = f.read(8)
            if len(head) < 8:
                break
            length, typ = struct.unpack(">I4s", head)
            if typ == b"IDAT":
                n += 1
            if typ == b"IEND":
                break
            f.seek(length + 4, os.SEEK_CUR)     # payload + CRC
    return n


def manifest():
    """(scenario, instance) -> (source, idat_chunks declared)."""
    rows = {}
    with open(DATASET + "/manifest.csv", newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            rows[(r["scenario"], str(int(r["instance"])))] = (
                r["source"], int(r["idat_chunks"]))
    return rows


def verify(rows):
    """Re-count every distinct source and compare with the manifest."""
    want = {}
    for src, declared in rows.values():
        want.setdefault(src, declared)
    bad = []
    t0 = time.time()
    for src, declared in sorted(want.items()):
        got = count_idat(os.path.join(SRC, src))
        if got != declared:
            bad.append((src, declared, got))
    return len(want), time.time() - t0, bad


def completed(patterns, tool):
    """(scenario, instance) for every image with a COMPLETE output by `tool`.

    The archive's evidence CSVs hold every tool's rows in one file, so without
    this filter a tool inherits the other tools' completions: hilgert scored
    381 of 450 that way against its own aggregate of 380.
    """
    done = set()
    seen = set()
    for pat in patterns:
        for f in sorted(glob.glob(pat)):
            with open(f, newline="", encoding="utf-8") as fh:
                for r in csv.DictReader(fh):
                    if (r.get("tool") or "") != tool:
                        continue
                    key = (r["scenario"], str(r["instance"]))
                    seen.add(key)
                    if (r.get("verdict") or "").upper() == "COMPLETE":
                        done.add(key)
    if not done:
        raise SystemExit("no COMPLETE rows for %s in %s" % (tool, patterns))
    return done, seen


def groups(rows):
    """Split on the gap in the chunk-count distribution, do not assume one."""
    # Largest RATIO between neighbouring counts, not largest difference.
    # Chunk counts span one to several hundred, so a difference rule finds the
    # widest gap among the big counts (118 -> 300) instead of the break that
    # separates the low cluster from the rest (4 -> 117). A ratio is
    # scale-invariant and finds the break.
    counts = sorted({c for _s, c in rows.values()})
    gap_at = max(range(1, len(counts)),
                 key=lambda i: counts[i] / counts[i - 1])
    low_max, high_min = counts[gap_at - 1], counts[gap_at]
    return low_max, high_min, counts


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=OUT)
    ap.add_argument("--self-check", action="store_true")
    a = ap.parse_args()
    if a.self_check:
        return self_check()

    t_all = time.time()
    rows = manifest()
    n_src, t_count, bad = verify(rows)
    if bad:
        raise SystemExit("manifest idat_chunks disagree with the files: %s"
                         % bad[:5])
    print("verified %d source PNGs in %.2f s: every idat_chunks column matches"
          % (n_src, t_count))

    ours, seen_o = completed(OURS, "synthpng")
    theirs, seen_t = completed(THEIRS, "hilgert")
    print("complete images: ours %d, hilgert %d"
          % (len(ours), len(theirs)))
    low_max, high_min, counts = groups(rows)
    print("chunk counts present: %s ... %s (%d distinct); "
          "widest gap %d -> %d" % (counts[:4], counts[-2:], len(counts),
                                   low_max, high_min))

    hi = [k for k, (_s, c) in rows.items() if c >= high_min]
    lo = [k for k, (_s, c) in rows.items() if c <= low_max]
    assert len(hi) + len(lo) == len(rows) == 450, (len(hi), len(lo), len(rows))

    body = []
    for label, keys in (("%d or more" % high_min, hi),
                        ("%d or fewer" % low_max, lo)):
        n = len(keys)
        ko = sum(1 for k in keys if k in ours)
        kt = sum(1 for k in keys if k in theirs)
        ci_o, ci_t = cistr(*wilson(ko, n)), cistr(*wilson(kt, n))
        best_o = ko >= kt
        body.append("%s & %d & %s & %s & %s & %s %s" % (
            label, n,
            (r"\textbf{%d}" % ko) if best_o else str(ko), ci_o,
            str(kt) if best_o else (r"\textbf{%d}" % kt), ci_t,
            r"\\"))
        print("  %-14s n=%-4d ours=%-4d %s   hilgert=%-4d %s"
              % (label, n, ko, ci_o, kt, ci_t))

    head = ("%% GENERATED by tools/make_chunkslice.py -- do not edit.\n"
            "%% table   : tab:chunkslice\n"
            "%% sources : Hilgert_Extended/manifest.csv idat_chunks, re-counted\n"
            "%%           against all %d source PNGs; per-image verdicts from\n"
            "%%           the campaign evidence (ours) and the archive (hilgert)\n"
            "%% split   : widest gap in the distribution, %d -> %d\n"
            % (n_src, low_max, high_min))
    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    with open(a.out, "w", encoding="utf-8", newline="\n") as f:
        f.write(head + "\n".join(body) + "\n")
    print("written to %s\ntotal %.2f s" % (a.out, time.time() - t_all))


def self_check():
    import io
    import zlib
    # a two-IDAT PNG built by hand: the counter must see both and stop at IEND
    def chunk(typ, payload=b""):
        return (struct.pack(">I", len(payload)) + typ + payload
                + struct.pack(">I", zlib.crc32(typ + payload) & 0xFFFFFFFF))
    buf = io.BytesIO()
    buf.write(PNG_SIG)
    buf.write(chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 0, 0, 0, 0)))
    buf.write(chunk(b"IDAT", b"\x00" * 7))
    buf.write(chunk(b"IDAT", b"\x01" * 3))
    buf.write(chunk(b"IEND"))
    buf.write(b"TRAILING GARBAGE AFTER IEND")
    p = os.path.join(os.environ.get("TEMP", "."), "_chunkslice_selfcheck.png")
    open(p, "wb").write(buf.getvalue())
    try:
        assert count_idat(p) == 2, count_idat(p)
    finally:
        os.remove(p)
    # the split is found from the data, not hard-coded
    fake = {("s", str(i)): ("x.png", c) for i, c in
            enumerate([1, 2, 3, 4, 117, 118, 300])}
    assert groups(fake)[:2] == (4, 117), groups(fake)[:2]
    print("self-check OK: IDAT counter stops at IEND and ignores trailing "
          "bytes, the split is derived from the distribution")


if __name__ == "__main__":
    main()
