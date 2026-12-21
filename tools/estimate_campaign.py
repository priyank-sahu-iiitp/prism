"""Campaign cost under the agreed plan. Every figure in the plan comes from
here rather than being typed, so it can be re-run when a rate changes.

Agreed rules:
  synthpng   full carve on every corpus a paper table uses, or that is held
             out. It is the tool under test.
  foremost, scalpel, photorec
             full runs. Their archived per-output hashes cover almost
             nothing (73, 3,235 and 330 rows against hilgert's 6,449), so a
             hash comparison could not verify them; running them outright
             costs about 2.3 CPU-h and no extra wall-clock, because scalpel3
             dominates the baseline phase either way.
  hilgert, scalpel3
             stratified verification sample, fixed seed, output hashes
             compared to the archive. A full re-run only for a carver/corpus
             pair whose sample mismatches.

  Workers and cap: 2 workers at a 3,000 MB per-worker cap, the same for
  every corpus. The two are one pre-registered decision, set by what the
  machine can honour: a measured reference image reached a 3,773 MB peak
  under an earlier 4,000 MB cap without tripping it, so the host rather than
  the carver would have decided that image's outcome. Images whose search
  exceeds 3,000 MB become memory-cap stops, which makes these CPU figures a
  slight overestimate: a capped image stops earlier than the archived rate
  that assumed no cap. The overestimate is not quantified here because the
  campaign is what measures it.

  Dropped: blocksize-control (200) -- no paper claim uses it, the 420-image
  allocation-unit sweep supersedes it. battery-5seeds (100) -- a development
  battery, referenced by no .tex file.

Rate tags: M measured over a full corpus, A measured but sharded and summed
here, S sample measured this session, E estimated. Nothing is unlabelled.
Archived rates are single-process wall-clock from runs with nothing else
competing, which is why they stand in for CPU time; the campaign records real
CPU time and replaces them.
"""
import glob
import json
import os

J = "J:/synthpng"
SEED = 42                 # fixed, for the verification sample
START_S = 0.071           # measured process start + import, per image


def tot(path, tool):
    d = json.load(open(os.path.join(J, path), encoding="utf-8"))
    v = d["totals"][tool]
    return v.get("n") or 0, v.get("secs") or 0.0


def rate(path, tool, tag="M"):
    n, s = tot(path, tool)
    return (s / n if n else 0.0), tag


def sharded(pattern, tool, tag="A"):
    """Sum a tool's shards; the mean rate survives shard overlap."""
    n = s = 0.0
    for f in glob.glob(os.path.join(J, pattern)):
        v = json.load(open(f, encoding="utf-8"))["totals"].get(tool)
        if v:
            n += v.get("n") or 0
            s += v.get("secs") or 0.0
    return (s / n if n else 0.0), tag


REF = "01-tool/pngcarver/results/reference_dataset_5tool.json"
EXT = "01-tool/pngcarver/results/extension_corpus_5tool.json"
DES = "zenodo-package/results/destructive-scenarios-6tool.json"
S31 = "03-evaluation-evidence/scalpel3_1300_FULL.json"

FULL = ("synthpng", "foremost", "scalpel", "photorec")   # never sampled
TOOLS = ["synthpng", "hilgert", "scalpel3", "foremost", "scalpel", "photorec"]

# corpus -> (n, workers, stratified sample size, table, {tool: (s/img, tag)})
C = {}

# The reference dataset is 26 scenarios x 50 = 1,300 images, of which 11
# scenarios x 50 = 550 are exactly the destructive ones (verified: the two
# halves are disjoint and together are the whole corpus). tab:destructive is
# therefore a view of a subset of tab:headline's corpus, not a second corpus:
# one pass over the 1,300 serves both, and counting them separately
# double-counted 550 images.
#
# The two halves are costed separately because they differ by an order of
# magnitude and run at different worker counts. The destructive rate is
# measured on exactly those 11 scenarios. The non-destructive rate uses the
# whole-corpus average as a proxy, which is conservative here: that average
# was taken before the restart machinery existed, and it includes the
# destructive scenarios at their old, cheaper cost. Tagged E until the
# frozen-config sample over all 26 scenarios replaces it.
C["reference reorder"] = (750, 2, 75, "tab:headline", {
    "synthpng": (rate(REF, "synthpng")[0], "E"),
    "hilgert": rate(REF, "hilgert"), "scalpel3": rate(S31, "scalpel3"),
    "foremost": rate(REF, "foremost"), "scalpel": rate(REF, "scalpel"),
    "photorec": rate(REF, "photorec")})

C["reference destructive"] = (550, 2, 55,
                              "tab:headline, tab:destructive, tab:firing", {
    "synthpng": rate(DES, "synthpng"), "hilgert": rate(DES, "hilgert"),
    "scalpel3": rate(DES, "scalpel3"), "foremost": rate(DES, "foremost"),
    "scalpel": rate(DES, "scalpel"), "photorec": rate(DES, "photorec")})

C["extension"] = (450, 2, 45, "tab:strata, tab:chunkslice", {
    "synthpng": rate(EXT, "synthpng"), "hilgert": rate(EXT, "hilgert")})

# The derived corpus splits by what it does to the data. Its archived run
# recorded no per-scenario seconds, so these rates were measured this session
# over four images from each of its five scenarios: reorder ~0.04 s/img,
# 3frag_missing_end 0.24, 3frag_missing_middle 1.82.
C["derived reorder"] = (300, 2, 30, "tab:destreal", {
    "synthpng": (0.04, "S"), "hilgert": (0.50, "E"), "scalpel3": (1.50, "E")})

C["real-destructive"] = (200, 2, 20, "tab:destreal, tab:firing", {
    "synthpng": (1.03, "S"), "hilgert": (0.50, "E"), "scalpel3": (1.50, "E")})

C["allocation-unit"] = (420, 2, 60, "tab:sweep", {
    "synthpng": sharded("06-blocksize-sweep/results_*/synthpng_shard*.json",
                        "synthpng"),
    "hilgert": sharded("06-blocksize-sweep/results_*/hilgert_shard*.json",
                       "hilgert"),
    "scalpel3": sharded("06-blocksize-sweep/results_*/scalpel3_shard*.json",
                        "scalpel3")})

C["real corpus"] = (471, 2, 47, "tab:realsource", {
    "synthpng": (0.03, "S"), "hilgert": (0.50, "E")})

# Two distinct held-out corpora, per HELD-OUT.md; never merged. The
# chunk-count controlled corpus re-divides one identical zlib stream into
# 1, 2, 4, 8, 120, 160 and 200 IDAT chunks. The planted corpus plants known
# PNGs into genuinely free FAT clusters of a real nps-2009 or M57 image; it is
# not built yet, so it carries no cost here, and this plan must be re-run once
# it exists.
C["chunk-count controlled"] = (700, 2, 0, "held out", {
    "synthpng": (32.22, "S")})
PLANTED_N = 0
if PLANTED_N:
    C["planted nps-2009/M57"] = (PLANTED_N, 2, 0, "held out, not built", {
        "synthpng": (32.22, "E")})


def main():
    print("Images carved per tool, and the rate used (s/img)\n")
    hdr = "%-24s %5s %3s %-26s" % ("corpus", "n", "w", "table")
    hdr += "".join("%14s" % t for t in TOOLS)
    print(hdr)
    print("-" * len(hdr))
    cpu = dict.fromkeys(TOOLS, 0.0)
    imgs = dict.fromkeys(TOOLS, 0)
    p1 = 0.0                                   # synthpng phase, worker-aware
    for name, (n, w, samp, table, rates) in C.items():
        line = "%-24s %5d %3d %-26s" % (name, n, w, table)
        for t in TOOLS:
            if t not in rates:
                line += "%14s" % "-"
                continue
            s, tag = rates[t]
            k = n if t in FULL else samp
            cpu[t] += s * k / 3600.0
            imgs[t] += k
            if t == "synthpng":
                p1 += (s + START_S) * k / 3600.0 / w
            line += "%14s" % ("%.1f%s/%d" % (s, tag, k))
        print(line)
    print("-" * len(hdr))
    print("%-24s %5s %3s %-26s" % ("images", "", "", "") +
          "".join("%14d" % imgs[t] for t in TOOLS))
    print("%-24s %5s %3s %-26s" % ("CPU-hours", "", "", "") +
          "".join("%14.2f" % cpu[t] for t in TOOLS))

    sp = cpu["synthpng"]
    base = sum(v for k, v in cpu.items() if k != "synthpng")
    print("\nsynthpng  %6.2f CPU-h over %d images" % (sp, imgs["synthpng"]))
    print("baselines %6.2f CPU-h over %d images"
          % (base, sum(v for k, v in imgs.items() if k != "synthpng")))
    print("total     %6.2f CPU-h" % (sp + base))

    # Phase 2: scalpel3 is 1.59 GB and about 1.5 cores per process (19.11 s
    # CPU in 12.74 s wall, measured), so 4 workers fit a 13 GB VM. The rest
    # are under 81 MB and about one core, so 6.
    s3 = cpu["scalpel3"]
    light = base - s3
    p2 = max(s3 / 4, light / 6)
    print("\nWall-clock, phased [estimate]")
    print("  Phase 1  synthpng, WSL stopped, 2 workers        %6.2f h" % p1)
    print("  Phase 2  baselines, WSL at 13 GB                 %6.2f h" % p2)
    print("           scalpel3 %5.2f CPU-h / 4 workers = %5.2f h"
          % (s3, s3 / 4))
    print("           others   %5.2f CPU-h / 6 workers = %5.2f h"
          % (light, light / 6))
    print("  TOTAL                                           %6.2f h"
          % (p1 + p2))
    print("\nsample seed %d; planted corpus not built, excluded" % SEED)


if __name__ == "__main__":
    main()
