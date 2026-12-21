r"""Run taint_eval over all 53 accepted restarts, one child process per case.

ALLOW_SWEEP is on: the replay short-circuit misses on a handful of cases, and
the sweep that the fallback needs is now affordable (lean mode shifts only the
window each attempt feeds, so its peak no longer scales with the payload).
That is what lets the previously capped cases finish in the same pass.

Every case must leave a record, so a case that exceeds the cap gets an
explicit 'unresolved' record naming the reason.

Run:  python taint_driver.py <outdir>
Env:  CAP_S (default 900), WORKERS (default 2)
"""
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

SCRATCH = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(SCRATCH, "taint_eval.py")
CAP_S = int(os.environ.get("CAP_S", "900"))
WORKERS = int(os.environ.get("WORKERS", "2"))
# AMENDED 15 Dec 2026: driven off the record selector rather than a constant,
# so that restarts whose rows were all withheld are not silently dropped.
N = len(__import__("suffix_check").load_records())


def path_for(out, idx):
    return os.path.join(out, "taint_%03d.json" % idx)


def pending(out):
    return [i for i in range(N) if not os.path.exists(path_for(out, i))]


def run_case(args):
    out, idx = args
    # The child runs with cwd set to the repo, so a relative out dir would
    # make it write there while the parent looks for the record here.
    out = os.path.abspath(out)
    path = path_for(out, idx)
    env = dict(os.environ, PYTHONIOENCODING="utf-8", ALLOW_SWEEP="1")
    t0 = time.time()
    try:
        p = subprocess.run([sys.executable, SCRIPT, str(idx), out],
                           cwd="J:/synthpng/01-tool/pngcarver",
                           capture_output=True, text=True, timeout=CAP_S,
                           env=env)
        el = time.time() - t0
        if os.path.exists(path):
            r = json.load(open(path))
            return (idx, r.get("status", "?"), el,
                    r.get("clean_suffix_rows"), r.get("peak_rss_mb"))
        json.dump({"case": idx, "status": "unresolved",
                   "reason": "worker exited %d without writing a record"
                             % p.returncode,
                   "stderr_tail": (p.stderr or "")[-600:],
                   "seconds": round(el, 1)},
                  open(path, "w"), indent=1)
        return (idx, "no-record rc=%d" % p.returncode, el, None, None)
    except subprocess.TimeoutExpired:
        el = time.time() - t0
        json.dump({"case": idx, "status": "unresolved",
                   "reason": "exceeded the %ds per-case cap even with the "
                             "lean sweep" % CAP_S,
                   "seconds": round(el, 1)},
                  open(path, "w"), indent=1)
        return (idx, "UNRESOLVED (cap)", el, None, None)


def main():
    out = sys.argv[1]
    os.makedirs(out, exist_ok=True)
    todo = pending(out)
    print("pending: %d of %d  %s" % (len(todo), N, todo), flush=True)
    print("cap=%ds workers=%d allow_sweep=1\n" % (CAP_S, WORKERS), flush=True)
    done = 0
    peaks = []
    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        for idx, st, el, emit, peak in ex.map(run_case,
                                              [(out, i) for i in todo]):
            done += 1
            if peak:
                peaks.append((peak, idx))
            print("[%2d/%2d] case %2d  %-20s %7.1fs  emitted=%-6s peak=%sMB"
                  % (done, len(todo), idx, st, el,
                     emit if emit is not None else "-", peak), flush=True)
    left = pending(out)
    print("\nrecords present: %d of %d  (missing: %s)"
          % (N - len(left), N, left or "none"))
    if peaks:
        peaks.sort(reverse=True)
        print("peak restart-path RSS: max %.1f MB (case %d), median %.1f MB"
              % (peaks[0][0], peaks[0][1], peaks[len(peaks) // 2][0]))


if __name__ == "__main__":
    main()
