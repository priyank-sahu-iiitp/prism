r"""Re-run the tab:oracle microbenchmark and write per-repetition records.

Four configurations of one implementation over one identical search space, so
the only thing that varies is the oracle. The draft's numbers came from a run
whose records did not survive; this script keeps a decision log per repetition
so the table is generated from records like every other table.

The host must be quiet. Wall time is the measured quantity here and a loaded
host inflates it -- the 10 December re-run was taken with 1.2 GB free and its
times are roughly double. The script refuses to start below --min-free-mb and
records the free memory it saw at each repetition so the condition is in the
record rather than in a footnote.

Also checks the carver source is the frozen one before timing anything.

Usage:
    python tools/bench_oracle.py                  # 3 reps, default image
    python tools/bench_oracle.py --reps 3 --out J:/.../oracle-bench
    python tools/bench_oracle.py --self-check

Self-check: exercises the median rule and the configuration table without
carving anything.
"""
import argparse
import ctypes
import json
import os
import statistics
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
FROZEN_TREE = "93caee1dc77454252dbd4a524babd75708ea1ba0"
# The frozen campaign ran CPython 3.14.2. A timing table measured on a
# different interpreter is not comparable with the campaign's own numbers, so
# the carver is launched under 3.14 when it is installed and the version
# actually used is recorded in the output.
FROZEN_PY = "3.14.2"
# Outside bound on one carve, independent of the carver's own limiters.
WALL_LIMIT_S = 900
IMAGE = ("J:/synthpng/02-datasets/disk-images/frag-scaling/frag4_512.dd")
TRUTH_BYTES = 13652

# label, validator, max_runs, extra flags. The order is the table's order.
CONFIGS = [
    ("Checksum oracle, 3 fragments allowed", "crc", 3, []),
    ("Checksum oracle, 4 fragments allowed", "crc", 4, []),
    ("Stream oracle, acceptance screening only", "stream", 4,
     ["--min-reject-rate", "1.0"]),
    ("Stream oracle, with early rejection", "stream", 4, []),
]


class _MEMSTAT(ctypes.Structure):
    _fields_ = [("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]


def free_mb():
    m = _MEMSTAT()
    m.dwLength = ctypes.sizeof(_MEMSTAT)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
    return int(m.ullAvailPhys // (1024 * 1024))


def carver_python():
    """The interpreter the carver runs under, preferring the campaign's.

    sys.executable is whatever launched this script, which on this host is
    3.13; the campaign ran 3.14.2. Returns (path, version-string).
    """
    cands = []
    try:
        out = subprocess.run(["py", "-0p"], capture_output=True, text=True)
        for line in out.stdout.splitlines():
            if line.strip().startswith("-V:3.14"):
                cands.append(line.split(None, 1)[1].lstrip("* ").strip())
    except Exception:                            # noqa: BLE001
        pass
    cands.append(sys.executable)
    for exe in cands:
        try:
            v = subprocess.run([exe, "-c", "import sys;print('.'.join("
                               "map(str, sys.version_info[:3])))"],
                               capture_output=True, text=True, check=True)
            return exe, v.stdout.strip()
        except Exception:                        # noqa: BLE001
            continue
    return sys.executable, "unknown"


CARVER_PY, CARVER_PY_VERSION = carver_python()


def frozen_tree_ok():
    """True when pngcarver/ in HEAD is byte-identical to the frozen carver."""
    try:
        got = subprocess.run(["git", "rev-parse", "HEAD:pngcarver"],
                             cwd=REPO, capture_output=True, text=True,
                             check=True).stdout.strip()
    except Exception as e:                       # noqa: BLE001
        return False, str(e)
    return got == FROZEN_TREE, got


def median_of(values):
    """Median by the low convention on an even count, so every reported
    number is a repetition that actually happened rather than a mean of two."""
    v = sorted(values)
    return v[(len(v) - 1) // 2]


def _screens(log):
    """Completion screens over the whole carve. Only the stream validator
    keeps this counter; the checksum configurations never complete anything,
    so for them the cell is n/a rather than zero."""
    n = 0
    seen = False
    for f in log.get("files") or []:
        for r in f.get("repairs") or []:
            ss = r.get("stream_stats") or {}
            if "complete_checks" in ss:
                seen = True
                n += ss["complete_checks"]
    return n if seen else None


def _candidates(log):
    return (log.get("totals") or {}).get("candidates_tested", 0)


def run_once(label, validator, max_runs, extra, outdir, rep):
    tag = "%s_r%d" % (validator + str(max_runs) + ("_screen" if extra else ""),
                      rep)
    logp = outdir / ("log_%s.json" % tag)
    work = outdir / ("out_%s" % tag)
    cmd = [CARVER_PY, "-m", "pngcarver", IMAGE,
           "--validator", validator, "--max-runs", str(max_runs),
           "--blocksize", "512", "--anchor-mode", "known",
           "--emission", "runs", "--quiet",
           "-o", str(work), "--log", str(logp)] + extra
    before = free_mb()
    t0 = time.perf_counter()
    try:
        p = subprocess.run(cmd, cwd=REPO, capture_output=True, text=True,
                           timeout=WALL_LIMIT_S)
    except subprocess.TimeoutExpired:
        raise SystemExit(
            "carve exceeded the %d s outside wall limit (%s rep %d). The "
            "carver's own budget and memory cap are both tested once per "
            "1024 search steps, so a configuration that screens without "
            "testing candidates escapes both; see PARTIAL-RUN-FAILED.md. "
            "Stopped and recorded rather than retried."
            % (WALL_LIMIT_S, label, rep))
    wall = time.perf_counter() - t0
    if p.returncode != 0 or not logp.exists():
        raise SystemExit("carve failed (%s rep %d): %s"
                         % (label, rep, (p.stderr or p.stdout)[-800:]))
    log = json.loads(logp.read_text(encoding="utf-8"))
    complete = (log.get("totals") or {}).get("files_complete", 0)
    return {"label": label, "rep": rep, "validator": validator,
            "max_runs": max_runs, "extra": extra,
            # carver-internal elapsed, not the subprocess wall: interpreter
            # start-up is not part of the search
            "elapsed_ms": round(log["elapsed_s"] * 1000.0, 1),
            "subprocess_wall_ms": round(wall * 1000.0, 1),
            "candidates": _candidates(log),
            "screens": _screens(log),
            "files_complete": complete,
            "free_mb_before": before,
            "log": logp.name}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--reps", type=int, default=3)
    ap.add_argument("--out",
                    default="J:/synthpng/03-evaluation-evidence/"
                            "timing-evidence/oracle-freeze")
    ap.add_argument("--min-free-mb", type=int, default=4000,
                    help="refuse to start on a loaded host")
    ap.add_argument("--skip", action="append", default=[],
                    help="substring of a configuration label to exclude; "
                         "recorded in the output as skipped")
    ap.add_argument("--allow-unfrozen", action="store_true")
    ap.add_argument("--self-check", action="store_true")
    a = ap.parse_args()
    if a.self_check:
        return self_check()

    ok, tree = frozen_tree_ok()
    if not ok and not a.allow_unfrozen:
        raise SystemExit("pngcarver/ is not the frozen tree (%s != %s); "
                         "pass --allow-unfrozen to override" % (tree,
                                                                FROZEN_TREE))
    f0 = free_mb()
    if f0 < a.min_free_mb:
        raise SystemExit("only %d MB free, need %d; wall time would not be "
                         "measurable on this host" % (f0, a.min_free_mb))
    if not Path(IMAGE).exists():
        raise SystemExit("image not found: %s" % IMAGE)
    print("carver interpreter %s (%s), campaign ran %s"
          % (CARVER_PY_VERSION, CARVER_PY, FROZEN_PY))

    outdir = Path(a.out)
    outdir.mkdir(parents=True, exist_ok=True)
    configs = [c for c in CONFIGS
               if not any(k.lower() in c[0].lower() for k in a.skip)]
    skipped = [c[0] for c in CONFIGS if c not in configs]
    if skipped:
        print("skipped: %s" % "; ".join(skipped))
    if not configs:
        raise SystemExit("every configuration was skipped")
    reps = []
    # Repetition-major, so a drift in host load spreads over all four
    # configurations instead of landing on one of them.
    for rep in range(1, a.reps + 1):
        for label, val, mr, extra in configs:
            r = run_once(label, val, mr, extra, outdir, rep)
            reps.append(r)
            print("  rep %d  %-44s %9.1f ms  cand=%-10d screens=%s"
                  % (rep, label, r["elapsed_ms"], r["candidates"],
                     r["screens"] if r["screens"] is not None else "n/a"))

    rows = []
    for label, val, mr, extra in configs:
        mine = [r for r in reps if r["label"] == label]
        cands = {r["candidates"] for r in mine}
        screens = {r["screens"] for r in mine}
        rows.append({
            "label": label, "validator": val, "max_runs": mr,
            "early_rejection": not extra and val == "stream",
            "candidates": sorted(cands)[0],
            "candidates_deterministic": len(cands) == 1,
            "screens": sorted(screens)[0] if screens != {None} else None,
            "screens_deterministic": len(screens) == 1,
            "median_ms": median_of([r["elapsed_ms"] for r in mine]),
            "ms_per_rep": [r["elapsed_ms"] for r in mine],
            "files_complete": sorted({r["files_complete"] for r in mine})[0],
            "recovers_file": all(r["files_complete"] >= 1 for r in mine),
        })
    summary = {
        "generated": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "frozen_tree": tree, "frozen_tree_expected": FROZEN_TREE,
        "frozen_tree_ok": ok,
        "image": IMAGE, "image_bytes": Path(IMAGE).stat().st_size,
        "truth_bytes": TRUTH_BYTES,
        "reps": a.reps, "blocksize": 512, "anchor_mode": "known",
        "emission": "runs", "budget_s": 300.0,
        "python": CARVER_PY_VERSION,
        "python_expected": FROZEN_PY,
        "python_matches_campaign": CARVER_PY_VERSION == FROZEN_PY,
        "free_mb_at_start": f0,
        "free_mb_min_seen": min(r["free_mb_before"] for r in reps),
        "host": "Windows 11, Intel Core Ultra 9 275HX, 15.5 GB",
        "command": ("python -m pngcarver <img> --validator {crc|stream} "
                    "--max-runs {3|4} [--min-reject-rate 1.0]"),
        "configurations": rows,
        "skipped_configurations": skipped,
        "wall_limit_s": WALL_LIMIT_S,
        "repetitions": reps,
    }
    (outdir / "oracle-bench.json").write_text(
        json.dumps(summary, indent=2), encoding="utf-8")
    print("\nwrote %s" % (outdir / "oracle-bench.json"))
    for r in rows:
        print("  %-44s %9s ms  %s" % (r["label"], r["median_ms"],
                                      "" if r["recovers_file"]
                                      else "(does not recover the file)"))
    return 0


def self_check():
    assert median_of([340, 365, 366]) == 365
    assert median_of([24, 24, 22]) == 24
    assert median_of([5]) == 5
    assert median_of([1, 2, 3, 4]) == 2, "low convention on an even count"
    # every configuration is distinct in the pair the table claims isolates
    # the oracle: same image, same max_runs for the three that recover it
    keys = {(v, m, tuple(e)) for _, v, m, e in CONFIGS}
    assert len(keys) == len(CONFIGS)
    assert [m for _, v, m, _ in CONFIGS if v == "stream"] == [4, 4]
    log = {"files": [{"repairs": [{"stream_stats": {"complete_checks": 40}},
                                  {"stream_stats": {"complete_checks": 21}}]}],
           "totals": {"candidates_tested": 1}}
    assert _screens(log) == 61 and _candidates(log) == 1
    assert _screens({"files": [{"repairs": [{}]}]}) is None, \
        "a checksum carve reports no screens, not zero screens"
    print("self-check OK: median rule is a real repetition, screens are "
          "summed over rounds and absent for the checksum oracle")
    return 0


if __name__ == "__main__":
    sys.exit(main())
