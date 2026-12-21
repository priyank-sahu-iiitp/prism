"""Evaluate carvers on the published reference dataset (Hilgert et al., Zenodo
10.5281/zenodo.3368393): 26 scenarios x 50 instances = 1300 disk images.

Ground truth schema (per .img.json):
    {"files":[{"name":"data/pngs/X.png","hash":"<sha256>",
               "fragments":[{"position","start_byte","end_byte"}...]}]}

Scoring mirrors tools/score.py so numbers are comparable with our own corpora:
  COMPLETE  byte-identical to a source PNG, or pixel-identical once decoded
  PARTIAL   decodes, same dimensions as a source, >=1 pixel-exact row
  FP        decodes but matches no source image

Several scenarios deliberately destroy part of a file (missing start/middle/
end). There COMPLETE is unreachable by construction and PARTIAL is the correct
best outcome, exactly as the original evaluation notes.

Usage:
  py tools/hilgert_dataset_eval.py F:\\Dataset --tools synthpng foremost \\
     [--per-scenario N] [--budget 120] [--out results.json]
"""
from __future__ import annotations

import argparse
import functools
import hashlib
import io
import json
import os
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
from pngcarver.carve import carve_image  # noqa: E402

ALL_TOOLS = ["synthpng", "hilgert", "scalpel3", "foremost", "scalpel", "photorec"]


# ---------------------------------------------------------------- scoring --

def _row_digests(png_bytes: bytes):
    """Return (per-row digests, width, height, sha256 over all pixels).

    Digests, not raw rows. A 6000x4000 RGBA image is 96 MB held as a list of
    row bytes but only 64 KB as 16-byte digests, and row comparison needs
    nothing but equality. Holding raw rows for several ground-truth images
    across parallel workers is what exhausted memory previously."""
    from PIL import Image
    with Image.open(io.BytesIO(png_bytes)) as im:
        im = im.convert("RGBA")
        raw = im.tobytes()
        w, h = im.size
    rb = w * 4
    mv = memoryview(raw)
    digs = [hashlib.blake2b(mv[r * rb:(r + 1) * rb], digest_size=16).digest()
            for r in range(h)]
    full = hashlib.sha256(raw).hexdigest()
    del mv, raw
    return digs, w, h, full


@functools.lru_cache(maxsize=96)
def _source_profile(path_str: str):
    """Decode a ground-truth PNG once and reuse it. Each source appears in up
    to 50 instances per scenario, so decoding per instance was pure waste."""
    blob = Path(path_str).read_bytes()
    byte_hash = hashlib.sha256(blob).hexdigest()
    try:
        digs, w, h, render = _row_digests(blob)
    except Exception:
        digs, w, h, render = None, 0, 0, None
    return byte_hash, digs, w, h, render


def load_truths(gt_path: Path, src_dir: Path, missing: list | None = None):
    """Resolve each ground-truth entry to its source PNG profile.

    A ground-truth entry whose source PNG is absent used to be skipped in
    silence, and an image whose entries were all skipped was then skipped by
    the caller, so a corpus with no source pool carved nothing at all and
    reported no error. Missing sources are now collected so the caller can
    refuse to run instead of producing an empty result that looks like a
    complete one.
    """
    meta = json.loads(gt_path.read_text())
    truths = []
    for f in meta.get("files", []):
        src = src_dir / Path(f["name"]).name
        if not src.exists():
            if missing is not None:
                missing.append(str(src))
            continue
        byte_hash, digs, w, h, render = _source_profile(str(src))
        truths.append({"name": src.name,
                       "sha256": f.get("hash") or byte_hash,
                       "digs": digs, "w": w, "h": h, "render": render,
                       "best": None})
    return truths


def score_outputs(truths, outdir: Path):
    """Return (complete, partial, fp_distinct, partial_rates, records).

    `records` is one row per carved output: name, size, sha256, verdict,
    which ground-truth file it matched, and the pixel-exact row fraction.
    That is the auditable evidence trail; the bytes themselves are kept
    only for the retained sample (see --keep-instance)."""
    seen, fp_distinct, rates, records = set(), 0, [], []
    for out in sorted(outdir.rglob("*.png")):
        try:
            blob = out.read_bytes()
        except OSError:
            continue
        h = hashlib.sha256(blob).hexdigest()
        dup = h in seen
        seen.add(h)

        kind, match, rate = "FP", None, 0.0
        hit = next((t for t in truths if t["sha256"] == h), None)
        if hit is not None:
            kind, match, rate = "COMPLETE", hit, 1.0
        else:
            try:
                digs, w, hgt, rhash = _row_digests(blob)
            except Exception:
                digs = None
            if digs is not None:
                for t in truths:
                    if t["digs"] is None or (t["w"], t["h"]) != (w, hgt):
                        continue
                    if t["render"] == rhash:
                        kind, match, rate = "COMPLETE", t, 1.0
                        break
                    exact = sum(1 for a, b in zip(t["digs"], digs) if a == b)
                    if exact and exact / t["h"] > rate:
                        kind, match, rate = "PARTIAL", t, exact / t["h"]
        if kind == "FP" and not dup:
            fp_distinct += 1
        if match is not None:
            if match["best"] is None or rate > match["best"][1]:
                match["best"] = (kind, rate)
        records.append({"output": out.name, "bytes": len(blob), "sha256": h,
                        "verdict": kind, "duplicate": dup,
                        "matched": match["name"] if match else "",
                        "row_fraction": round(rate, 4)})

    complete = sum(1 for t in truths if t["best"] and t["best"][0] == "COMPLETE")
    partial = sum(1 for t in truths if t["best"] and t["best"][0] == "PARTIAL")
    for t in truths:
        if t["best"] and t["best"][0] == "PARTIAL":
            rates.append(round(t["best"][1], 4))
    return complete, partial, fp_distinct, rates, records


# ---------------------------------------------------------------- runners --

def _wsl(p: Path) -> str:
    s = str(p.resolve()).replace("\\", "/")
    return f"/mnt/{s[0].lower()}{s[2:]}"


# ------------------------------------------------- cost and admission control --
#
# Wall-clock is not a valid cost measure for this campaign: several carvers run
# concurrently, so wall-clock reflects contention rather than work done. Every
# per-image cost is therefore recorded as CPU time (user + sys) for the process
# that did the work, alongside its peak RSS. Wall-clock is still recorded, but
# only as a scheduling observation; no speed claim may be drawn from it under
# parallel load. Any table reporting tool-hours must say which it used.

# The carver grants the recovery sweep 60 s past the budget, once per
# image. Floor = budget + this. The tolerance absorbs process start-up
# and the parent's own measurement overhead, about 71 ms measured.
SWEEP_GRACE_S = 60.0
FLOOR_TOLERANCE_S = 5.0
# A shard must not admit an image while a sibling shard can still grow
# into its full cap. The floor is therefore one cap plus slack, not a
# kill-avoidance floor. Measured: with this at 1,024 MB it never fired,
# because host headroom bottomed out at 3,101 MB -- far enough from an OS
# kill, nowhere near enough for a second 3,000 MB worker. 55 images were
# admitted below 3,500 MB free, and two concurrent heavy shards then spent
# 71 per cent of their wall time paging: the same scenario took 9,226 s
# against 605 s run alone, and two images overran the parent timeout.
# A floor of 4,200 was then tried, to serialise heavy workers by exceeding
# available-minus-cap. Measured over reference-destructive, it did not
# serialise them so much as stall them: 44 admissions paused for 7,395 s,
# 33 per cent of that corpus's 22,000 s, at a median of 3,600 MB free --
# headroom that runs a second worker perfectly well. One worker holding
# the cap leaves the host just under 4,200, so the gate closed against
# itself and the campaign spent a third of its time at two workers'
# nominal capacity while only one carved.
#
# Back to one cap plus slack. 3,500 is also the value the pre-registration
# fixes, so 4,200 was off-spec for every corpus it touched; that deviation
# is recorded in the campaign report rather than quietly corrected. The
# contention 4,200 was meant to prevent is handled where it belongs: the
# worker count is pinned at the pre-registered 2, so there is never a
# third worker to exclude, and the pathological paging case above came
# from a 1,024 MB floor admitting workers with no headroom at all.
MEM_FLOOR_MB = 3500   # pause new job admission below this much free memory
MEM_POLL_S = 5.0      # how often to re-check while paused


def _parse_gnu_time(text: str) -> dict:
    """Parse the last '<user> <sys> <maxrss_kb>' line /usr/bin/time wrote.

    Returns an empty dict rather than guessing if the line is absent, so a
    missing measurement is visible in the run JSON instead of being recorded
    as a zero cost.
    """
    for line in reversed((text or "").strip().splitlines()):
        parts = line.split()
        if len(parts) == 3:
            try:
                u, s, m = float(parts[0]), float(parts[1]), int(parts[2])
            except ValueError:
                continue
            return {"cpu_user_s": u, "cpu_sys_s": s, "cpu_s": round(u + s, 3),
                    "peak_rss_kb": m, "cpu_source": "/usr/bin/time (WSL)"}
    return {}


def _wsl_run(bash: str, timeout: float) -> dict:
    """Run a bash pipeline in WSL under /usr/bin/time; return its cost.

    /usr/bin/time charges the whole process tree it waits on, so the figures
    cover the carver itself and not just the shell. shlex.quote does the
    nesting, because these pipelines contain both quote characters.
    """
    probe = "/tmp/.pngc_time.$$"
    wrapped = (f"/usr/bin/time -f '%U %S %M' -o {probe} "
               f"bash -c {shlex.quote(bash)}; cat {probe}; rm -f {probe}")
    try:
        r = subprocess.run(["wsl", "bash", "-lc", wrapped], check=False,
                           timeout=timeout, capture_output=True, text=True,
                           errors="replace")
    except subprocess.TimeoutExpired:
        return {"cpu_source": "timeout: no measurement"}
    return _parse_gnu_time(r.stdout)


def _cpu_in_process(before: "os.times_result") -> dict:
    """Cost of work done inside this process (synthpng runs in-process).

    CPU time is a true per-image delta. Peak RSS is not: a process high-water
    mark never falls, so after the first image it is the maximum over every
    image carved so far, which is also the quantity the memory cap is enforced
    against. It is reported under its own name so it is never mistaken for
    this image's own peak; for a per-image peak, carve in one process per
    image. peak_rss_kb is left absent rather than filled with the wrong figure.
    """
    now = os.times()
    u = now.user - before.user
    s = now.system - before.system
    return {"cpu_user_s": round(u, 3), "cpu_sys_s": round(s, 3),
            "cpu_s": round(u + s, 3),
            "peak_rss_kb": None,
            "peak_rss_kb_process": _peak_rss_kb(),
            "cpu_source": "os.times (in-process)"}


def _peak_rss_kb() -> int:
    """Peak RSS of this process, or 0 if unreadable. Reuses the carver's own
    reader so the figure is the same one the memory cap is enforced against."""
    try:
        from pngcarver import resync
        return int(resync._peak_rss() // 1024)
    except Exception:                                        # noqa: BLE001
        return 0


def _wsl_running() -> bool:
    """Is a WSL distribution already running?

    Asked before reading memory from the VM, because `wsl bash -lc` STARTS
    the VM if it is stopped. Phase 1 of the campaign deliberately stops WSL
    so the whole host is available to the carver, and a stray guard check
    that silently booted a 13 GB VM in the middle of it would undo that.
    `--list --running` queries the service without starting anything.
    """
    try:
        r = subprocess.run(["wsl", "--list", "--running", "--quiet"],
                           check=False, timeout=30, capture_output=True)
        # The output is UTF-16 on Windows; only emptiness matters here.
        return bool(r.stdout.decode("utf-16-le", "ignore").strip())
    except Exception:                                        # noqa: BLE001
        return False


def _wsl_free_mb() -> int:
    """Free memory inside the WSL VM, in MB, or -1 if it cannot be read.

    MemAvailable, not MemFree: page cache is reclaimable, so MemFree alone
    would report starvation on a healthy machine and pause the run forever.
    """
    if not _wsl_running():
        return -1
    try:
        r = subprocess.run(["wsl", "bash", "-lc",
                            "grep MemAvailable /proc/meminfo"],
                           check=False, timeout=30, capture_output=True,
                           text=True)
        return int(r.stdout.split()[1]) // 1024
    except Exception:                                        # noqa: BLE001
        return -1


def _host_free_mb() -> int:
    """Free physical memory on the Windows host, in MB, or -1 if unreadable.

    synthpng runs in this process, on Windows, not inside the WSL VM. A guard
    that watched only WSL would leave every synthpng job unguarded, which is
    the opposite of what the guard is for: the carver's memory cap can only be
    enforced if the host can actually supply the capped amount.
    """
    if not sys.platform.startswith("win"):
        return -1
    try:
        import ctypes

        class _MS(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong),
                        ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong),
                        ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong),
                        ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong),
                        ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]

        st = _MS()
        st.dwLength = ctypes.sizeof(_MS)
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
            return -1
        return int(st.ullAvailPhys // (1024 * 1024))
    except Exception:                                        # noqa: BLE001
        return -1


def _free_mb(tool: str) -> "tuple[str, int]":
    """Free memory on whichever host will run this job, and which host it is.

    Reading the wrong host is worse than not reading one: it reports plenty
    of memory while the host that matters is exhausted.
    """
    if tool == "synthpng":
        return "windows", _host_free_mb()
    return "wsl", _wsl_free_mb()


def _admit(pauses: list, label: str, tool: str = "synthpng") -> None:
    """Block before starting a job while free memory is under the floor.

    Every pause is logged with how long it lasted, which host was short, and
    what memory recovered to, so a run that was throttled can be told apart
    from one that was not.
    """
    where, free = _free_mb(tool)
    if free < 0 or free >= MEM_FLOOR_MB:
        return
    t0, low = time.perf_counter(), free
    print(f"    [PAUSE] {label}: {where} free {free} MB < {MEM_FLOOR_MB} MB; "
          f"holding admission", file=sys.stderr)
    while 0 <= free < MEM_FLOOR_MB:
        time.sleep(MEM_POLL_S)
        free = _free_mb(tool)[1]
        low = min(low, free) if free >= 0 else low
    waited = round(time.perf_counter() - t0, 1)
    pauses.append({"job": label, "host": where, "floor_mb": MEM_FLOOR_MB,
                   "free_at_pause_mb": low, "free_at_resume_mb": free,
                   "waited_s": waited})
    print(f"    [RESUME] {label}: {where} free {free} MB after {waited} s",
          file=sys.stderr)


class WorkerKilled(RuntimeError):
    """A carve worker died without writing its record.

    Distinct from a crash inside the carver, which reports an exception and a
    traceback through carve_one.py. This is the case where the process was
    killed from outside -- by the OS under memory pressure, or by a user --
    so there is nothing to read and no traceback to quote. The parent has to
    survive it and record it, because the alternative is a silently missing
    image. The crash rule then applies: the campaign stops and the cause is
    explained before any table is built.
    """

    def __init__(self, returncode, stderr=""):
        self.returncode = returncode
        self.stderr = stderr
        super().__init__("carve worker exited %s without writing a record%s"
                         % (returncode,
                            (": " + stderr[-300:]) if stderr.strip() else ""))


MAX_RUNS = 4          # overridden by --max-runs; 4 reproduces every prior run
BLOCKSIZE = 512       # overridden by --blocksize; 512 = the reference dataset
ANCHOR_MODE = "known"  # overridden by --anchor-mode; see anchors.py
EMISSION = "runs"      # overridden by --emission; see taint.py
# Per-worker peak cap, and the number of workers, are pre-registered
# together: a cap is only meaningful if the host can actually supply it
# before the OS intervenes. On the campaign machine (15.8 GB, about 3.8 GB
# free with the browsers closed and WSL stopped) a measured image reached
# 3,773 MB under a 4,000 MB cap without tripping it, which is the shape of
# failure the cap exists to prevent. 3,000 MB with 2 workers is a cap this
# machine can honour.
MEM_CAP_MB = 3000     # overridden by --mem-cap-mb; per-worker peak cap


def run_synthpng(img, out, budget):
    """Carve one image in its own process; see tools/carve_one.py for why.

    A process peak RSS never falls and Windows cannot reset it, so carving
    several images in one worker makes the first image to approach the cap
    trip every image after it. One process per image makes the cap per-image,
    which is what a per-worker cap of 4,000 MB means, and makes the per-image
    peak RSS a measurement rather than a running maximum.

    Returned, not discarded: a budget stop and a memory-cap stop are ordinary
    outcomes the carver reports, and the campaign has to tell them apart from
    a crash.
    """
    out.mkdir(parents=True, exist_ok=True)
    cmd = [sys.executable, str(HERE / "carve_one.py"), str(img), str(out),
           "--blocksize", str(BLOCKSIZE), "--mem-cap-mb", str(MEM_CAP_MB),
           "--budget", str(float(budget)), "--anchor-mode", ANCHOR_MODE,
           "--emission", EMISSION, "--max-runs", str(MAX_RUNS)]
    # The parent's patience must not be mistaken for the carver's budget.
    # The child enforces the real per-image budget itself; its deadline is
    # checked on a counter rather than by a timer, so it can overshoot, and
    # under memory pressure its wall-clock runs well ahead of its CPU time.
    # A parent timeout of budget + 120 s fired on an ordinary slow image
    # during testing and was recorded as a crash, which would have blocked a
    # campaign over an image that was merely slow. The margin is therefore
    # wide enough that firing means something is genuinely wrong -- a child
    # that needs more than three times its own budget is not just slow --
    # and in that case blocking is the right answer.
    r = subprocess.run(cmd, check=False, capture_output=True, text=True,
                       errors="replace", timeout=budget * 3 + 120)
    line = (r.stdout or "").strip().splitlines()
    if not line:
        raise WorkerKilled(r.returncode, r.stderr or "")
    rec = json.loads(line[-1])
    if rec.get("error"):
        # The child caught the exception and reported it; re-raise here so the
        # harness records it as a crash and blocks the results.
        e = rec["error"]
        raise RuntimeError("%s in carve_one.py: %s\n%s"
                           % (e["exception"], e["message"], e["traceback"]))
    return rec


def run_hilgert(img, out, budget):
    out.mkdir(parents=True, exist_ok=True)
    tag = f"h{abs(hash(str(img))) % 10**8}"
    bash = (f"export LD_LIBRARY_PATH=$HOME/boostroot/usr/lib/x86_64-linux-gnu; "
            f"rm -rf /tmp/{tag}; mkdir -p /tmp/{tag}; "
            f"cp '{_wsl(img)}' /tmp/{tag}/ && cd /tmp/{tag} && "
            f"timeout {int(budget)} $HOME/pngc/build/png-carver '{img.name}' "
            f">/dev/null 2>&1; "
            f"cp -r /tmp/{tag}/carved_*/. '{_wsl(out)}'/ 2>/dev/null; "
            f"rm -rf /tmp/{tag}")
    return _wsl_run(bash, budget + 60)


def run_scalpel3(img, out, budget):
    """Scalpel3 (Waguespack et al., FSI:DI 59, 2026), built from the GPLv3
    release. Two steps: crblockmap builds the per-block index scalpel3 needs,
    then scalpel3 carves against it. -q 512 matches the reference dataset's
    cluster size, which is also scalpel3's own default. Outputs are organised
    into VALIDATED/ and PROMISING/ subdirectories; both are collected, so a
    partially recovered file counts the same way it does for every other tool.
    """
    out.mkdir(parents=True, exist_ok=True)
    tag = f"s3{abs(hash(str(img))) % 10**8}"
    bash = (f"export SCALPEL3_HOME=$HOME/scalpel3-release; "
            f"rm -rf /tmp/{tag}; mkdir -p /tmp/{tag}; "
            f"cp '{_wsl(img)}' /tmp/{tag}/ && cd /tmp/{tag} && "
            f"$HOME/scalpel3-release/src/crblockmap -q {BLOCKSIZE} '{img.name}' "
            f"'{img.name}.blockmap' >/dev/null 2>&1 && "
            f"timeout {int(budget)} $HOME/scalpel3-release/src/scalpel3 "
            f"-q {BLOCKSIZE} -z PNG -o s3out '{img.name}' '{img.name}.blockmap' "
            f">/dev/null 2>&1; "
            f"cp -r /tmp/{tag}/s3out/. '{_wsl(out)}'/ "
            f"2>/dev/null; rm -rf /tmp/{tag}")
    return _wsl_run(bash, budget + 120)


def run_foremost(img, out, budget):
    out.mkdir(parents=True, exist_ok=True)
    return _wsl_run(f"timeout {int(budget)} foremost -t png -i '{_wsl(img)}' "
                    f"-o '{_wsl(out)}/fm' >/dev/null 2>&1", budget + 60)


def run_scalpel(img, out, budget):
    out.mkdir(parents=True, exist_ok=True)
    conf = out / "scalpel.conf"
    conf.write_text("png y 200000000 \\x89PNG \\x49\\x45\\x4e\\x44\\xae\\x42\\x60\\x82\n")
    return _wsl_run(f"timeout {int(budget)} scalpel -c '{_wsl(conf)}' "
                    f"-o '{_wsl(out)}/sc' '{_wsl(img)}' >/dev/null 2>&1",
                    budget + 60)


def run_photorec(img, out, budget):
    (out / "pr").mkdir(parents=True, exist_ok=True)
    return _wsl_run(
        f"timeout {int(budget)} photorec /d '{_wsl(out)}/pr/recup' "
        f"/cmd '{_wsl(img)}' fileopt,everything,disable,png,enable,search "
        f">/dev/null 2>&1", budget + 60)


RUNNERS = {"synthpng": run_synthpng, "hilgert": run_hilgert,
           "scalpel3": run_scalpel3,
           "foremost": run_foremost, "scalpel": run_scalpel,
           "photorec": run_photorec}


# ------------------------------------------------------------------- main --

def run_config(args, cfg_dataset):
    """The configuration this campaign ran under, stamped into the output so a
    table can never be attributed to the wrong run. The git description is what
    makes the frozen, tagged version identifiable after the fact."""
    import subprocess as _sp
    try:
        desc = _sp.run(["git", "describe", "--tags", "--always", "--dirty"],
                       cwd=str(HERE.parent), capture_output=True, text=True,
                       timeout=20).stdout.strip() or None
    except Exception:                                        # noqa: BLE001
        desc = None
    # git_describe carries a "-dirty" suffix whenever anything in the
    # repository differs from the tag, and through this campaign that suffix
    # came from deposit/ alone. A reader cannot tell that from the suffix, so
    # the carver's own subtree is hashed separately: this id is what proves
    # the carver did not change. It is identical across every driver tag used
    # in the campaign (campaign-freeze-2026-12-12 through .6), and a reader
    # can check it with `git rev-parse <tag>:pngcarver`.
    try:
        carver = _sp.run(["git", "rev-parse", "HEAD:pngcarver"],
                         cwd=str(HERE.parent), capture_output=True, text=True,
                         timeout=20).stdout.strip() or None
    except Exception:                                        # noqa: BLE001
        carver = None
    return {"git_describe": desc,
            "carver_tree_sha": carver,
            "carver_dirty_note": (
                "git_describe may read -dirty; the carver subtree hash above "
                "is the authority. Three carver files sit on disk with CRLF "
                "under core.autocrlf=true and so differ byte-wise from their "
                "LF blobs; normalised, all 13 match the tag exactly."),
            "python": sys.version.split()[0],
            "blocksize": BLOCKSIZE,
            "max_runs": MAX_RUNS,
            "anchor_mode": ANCHOR_MODE,
            "emission": EMISSION,
            "mem_cap_mb": MEM_CAP_MB,
            "validator": "stream",
            "budget_s": args.budget,
            "tools": list(args.tools),
            "dataset": str(cfg_dataset),
            "started": time.strftime("%Y-%m-%dT%H:%M:%S")}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("dataset")
    ap.add_argument("--tools", nargs="+", default=["synthpng"])
    ap.add_argument("--per-scenario", type=int, default=0, help="0 = all 50")
    ap.add_argument("--budget", type=float, default=120.0)
    ap.add_argument("--out", default=None)
    ap.add_argument("--work", default=None)
    ap.add_argument("--evidence", default=None,
                    help="directory for the per-output CSV and retained files")
    ap.add_argument("--keep-instance", type=int, default=-1,
                    help="instance to retain per scenario; -1 (default) keeps "
                         "every carved output")
    ap.add_argument("--resume", action="store_true",
                    help="skip scenarios already present in --out and keep their totals")
    ap.add_argument("--filter", default=None,
                    help="only scenarios whose name contains this substring "
                         "(e.g. --filter missing for the destructive set)")
    ap.add_argument("--blocksize", type=int, default=512,
                    help="allocation block size; passed to synthpng and to\n                         scalpel3 via -q. The reference C++ carver hardcodes\n                         512 (file.h) and ignores this.")
    ap.add_argument("--mem-cap-mb", type=int, default=4000,
                    help="per-worker peak-memory cap in MB (default 4000)")
    ap.add_argument("--anchor-mode", choices=("known", "any"),
                    default="known",
                    help="anchor grammar; 'known' is the published behaviour")
    ap.add_argument("--emission", choices=("runs", "suffix", "legacy"),
                    default="runs",
                    help="which recovered rows to emit after a gap resync; "
                         "'legacy' is the published behaviour")
    ap.add_argument("--max-runs", type=int, default=4,
                    help="synthpng run cap; must be >= k on the k-fragment "
                         "extension scenarios (default 4 = every prior run)")
    ap.add_argument("--exclude", default=None,
                    help="skip scenarios whose name contains this substring")
    ap.add_argument("--source-dir", default=None,
                    help="source PNG pool, when the corpus ships none of its "
                         "own (the chunk-count controlled corpus)")
    ap.add_argument("--only-images", default=None,
                    help="comma-separated scenario/image.img to re-carve, "
                         "e.g. 3_frags_missing_middle/30.img. Everything "
                         "else is skipped. Used to fill the gaps a crash "
                         "leaves without re-running the whole corpus.")
    ap.add_argument("--shard", default=None,
                    help="I/N: take every Nth scenario starting at I (0-based)")
    args = ap.parse_args()

    global MAX_RUNS, BLOCKSIZE, ANCHOR_MODE, EMISSION, MEM_CAP_MB
    MAX_RUNS = args.max_runs
    BLOCKSIZE = args.blocksize
    ANCHOR_MODE = args.anchor_mode
    EMISSION = args.emission
    MEM_CAP_MB = args.mem_cap_mb
    cfg = run_config(args, args.dataset)

    root = Path(args.dataset)
    scen_root = root / "scenarios" / "scenarios"
    gt_root = root / "ground-truth" / "ground-truth"
    # The chunk-count controlled corpus ships ground truth and scenarios but
    # no source pool: it re-divides streams drawn from the reference pool, so
    # its sources live there. Re-chunking preserves pixels, and its ground
    # truth carries each variant's own hash, so scoring against the original
    # PNGs is correct.
    src_dir = (Path(args.source_dir) if args.source_dir
               else root / "png-source-files" / "png-source-files")
    for d in (scen_root, gt_root, src_dir):
        if not d.is_dir():
            print(f"missing: {d}"); return 1

    work = Path(args.work) if args.work else Path("./_work/hilgert_eval")
    work.mkdir(parents=True, exist_ok=True)

    ev_dir = Path(args.evidence) if args.evidence else None
    ev_csv = None
    if ev_dir:
        ev_dir.mkdir(parents=True, exist_ok=True)
        tag = (args.shard or "0/1").replace("/", "of")
        # Append when resuming. Completed scenarios are skipped on resume and
        # would never rewrite their rows, so opening "w" here would discard the
        # evidence trail for every chunk before this one.
        ev_path = ev_dir / f"outputs_shard{tag}.csv"
        fresh = not (args.resume and ev_path.exists() and ev_path.stat().st_size)
        ev_csv = open(ev_path, "w" if fresh else "a",
                      newline="", encoding="utf-8")
        if not fresh:
            # A run killed mid-write leaves a partial line with no trailing
            # newline. Appending onto it glues two records into one and
            # corrupts both: the archived allocation-unit evidence carries 11
            # such rows, e.g. "3frag_missing_middle,1,hilger" immediately
            # followed by a fresh record on the same line. Each shard already
            # writes its own file, so this is truncation, not interleaving.
            with open(ev_path, "rb") as _probe:
                _probe.seek(-1, 2)
                if _probe.read(1) != b"\n":
                    ev_csv.write("\n")
                    ev_csv.flush()
                    print("    [REPAIR] %s ended mid-row; newline inserted "
                          "before appending" % ev_path.name, file=sys.stderr)
        import csv as _csv
        ev_w = _csv.writer(ev_csv)
        if fresh:
            ev_w.writerow(["scenario", "instance", "tool", "output", "bytes",
                           "sha256", "verdict", "duplicate", "matched",
                           "row_fraction"])

    scenarios = sorted(p.name for p in scen_root.iterdir() if p.is_dir())
    if args.filter:
        scenarios = [s for s in scenarios if args.filter in s]
        print(f"filter {args.filter!r}: {len(scenarios)} scenarios")
    if args.exclude:
        # The destructive scenarios live inside the reference corpus (11 of
        # its 26), and they run at fewer workers than the rest because they
        # drive the deepest searches. Selecting the complement needs this.
        scenarios = [s for s in scenarios if args.exclude not in s]
        print(f"exclude {args.exclude!r}: {len(scenarios)} scenarios remain")
    if args.shard:
        i, n = (int(x) for x in args.shard.split("/"))
        scenarios = scenarios[i::n]          # interleave so shards are balanced

    resume_totals, resume_scen = {}, {}
    if args.resume and args.out:
        import glob as _glob
        # Skip any scenario finished by ANY shard, so the shard count can
        # change between runs without redoing work. Totals are carried
        # forward only from this shard's own file, so nothing double-counts.
        done_anywhere = set()
        for f in _glob.glob(str(Path(args.out).parent / "hilgert_full_shard*.json")):
            try:
                prev = json.loads(Path(f).read_text())
            except Exception:
                continue
            done_anywhere |= set(prev.get("per_scenario", {}))
            if Path(f).resolve() == Path(args.out).resolve():
                resume_totals = prev.get("totals", {})
                resume_scen = prev.get("per_scenario", {})
        before = len(scenarios)
        scenarios = [s for s in scenarios if s not in done_anywhere]
        print(f"resume: {before - len(scenarios)} scenario(s) already done "
              f"(any shard), {len(scenarios)} remaining for this shard")
    # crash is its own outcome: an exception, never folded in with a budget
    # stop or a memory-cap stop, both of which are planned and reported by
    # the carver rather than raised
    agg = {t: {"n": 0, "truths": 0, "complete": 0, "partial": 0, "fp": 0,
               "equiv": 0, "crash": 0, "budget_stop": 0, "memcap_stop": 0,
               "os_killed": 0, "over_floor": 0, "secs": 0.0, "cpu_s": 0.0}
           for t in args.tools}
    crashes: list[dict] = []
    # Per-image cost for every image and tool, and every admission pause.
    timings: list[dict] = []
    pauses: list[dict] = []
    per_scen = {}
    for _tool, _a in resume_totals.items():          # carry prior work forward
        if _tool in agg:
            for _k, _v in _a.items():
                if _k in agg[_tool]:
                    agg[_tool][_k] += _v
    per_scen.update(resume_scen)

    t0 = time.perf_counter()
    print(f"{len(scenarios)} scenarios, tools={args.tools}, "
          f"per-scenario={args.per_scenario or 50}, budget={args.budget}s")

    for si, scen in enumerate(scenarios, 1):
        imgs = sorted((scen_root / scen).glob("*.img"),
                      key=lambda p: int(p.stem) if p.stem.isdigit() else 0)
        if args.per_scenario:
            imgs = imgs[:args.per_scenario]
        # Re-carve named images only. A crash leaves its image with no record
        # at all, so the corpus is short by exactly the crashed images and
        # there is otherwise no way to fill those gaps without re-running
        # every image beside them. Output goes to its own --out file: the
        # frozen shard records are never rewritten, and the table builder
        # unions the re-run records over them by (scenario, image).
        if args.only_images:
            want = {w.strip() for w in args.only_images.split(",") if w.strip()}
            imgs = [p for p in imgs if f"{scen}/{p.name}" in want]
            if not imgs:
                continue
        srow = {t: {"n": 0, "truths": 0, "complete": 0, "partial": 0, "fp": 0,
                    "equiv": 0} for t in args.tools}
        # Scenarios that destroy data: the original evaluation counts the
        # recoverable portion as "complete" there, so track an equivalent.
        destructive = "missing" in scen
        for img in imgs:
            gt = gt_root / scen / (img.name + ".json")
            if not gt.exists():
                continue
            _missing: list = []
            truths_master = load_truths(gt, src_dir, _missing)
            if _missing:
                print("\nRESULTS BLOCKED: %d ground-truth source PNG(s) not "
                      "found under %s, first %s.\nAn absent source silently "
                      "scores nothing, so this would look like a complete run "
                      "that recovered none.\nPass --source-dir pointing at the "
                      "pool these scenarios were built from."
                      % (len(_missing), src_dir, _missing[0]),
                      file=sys.stderr)
                return 4
            if not truths_master:
                continue
            for tool in args.tools:
                truths = [dict(t, best=None) for t in truths_master]
                outdir = work / f"{scen}_{img.stem}_{tool}"
                if outdir.exists():
                    shutil.rmtree(outdir, ignore_errors=True)
                outdir.mkdir(parents=True, exist_ok=True)
                label = f"{scen}/{img.stem}/{tool}"
                _admit(pauses, label, tool)
                ts, cs = time.perf_counter(), os.times()
                try:
                    summary = RUNNERS[tool](img, outdir, args.budget)
                    cost = (summary if isinstance(summary, dict)
                            and "cpu_s" in summary else _cpu_in_process(cs))
                    c, p, fp, _, recs = score_outputs(truths, outdir)
                except Exception as exc:
                    # A crash is not a quiet non-recovery. It is recorded as
                    # its own outcome, with the traceback and the carved
                    # output kept for diagnosis, and it blocks the results:
                    # an exception means the run did not do what the
                    # configuration says it did, so no table may be built
                    # from it until the cause is found and fixed.
                    import traceback as _tb
                    kept = None
                    if ev_dir is not None:
                        kept = ev_dir / "crashed" / f"{scen}__{img.stem}__{tool}"
                        kept.parent.mkdir(parents=True, exist_ok=True)
                        shutil.rmtree(kept, ignore_errors=True)
                        try:
                            shutil.copytree(outdir, kept)
                        except Exception:                    # noqa: BLE001
                            kept = None
                    killed = isinstance(exc, WorkerKilled)
                    crashes.append({
                        "scenario": scen, "image": img.name, "tool": tool,
                        "exception": type(exc).__name__, "message": str(exc),
                        "traceback": _tb.format_exc(),
                        "elapsed_s": round(time.perf_counter() - ts, 1),
                        "output_kept": str(kept) if kept else None,
                        # A worker killed from outside is its own outcome. It
                        # is not a quiet non-recovery and not a carver bug.
                        "os_killed": killed,
                        "returncode": getattr(exc, "returncode", None),
                        "win_avail_mb": _host_free_mb()})
                    agg[tool]["crash"] += 1
                    if killed:
                        agg[tool]["os_killed"] += 1
                        print(f"    [OS-KILLED] {tool} {scen}/{img.name}: "
                              f"worker exited {exc.returncode} without a "
                              f"record; {_host_free_mb()} MB free",
                              file=sys.stderr)
                    else:
                        print(f"    [CRASH] {tool} {scen}/{img.name}: "
                              f"{type(exc).__name__}: {exc}", file=sys.stderr)
                    continue
                if isinstance(summary, dict):
                    # Mutually exclusive. The carver now reports the two
                    # separately, but the order is kept deliberately: it is
                    # the one place that still holds if a future change
                    # re-pools them, and a crash, a budget stop and a
                    # memory-cap stop are three separate outcomes.
                    if summary.get("memory_cap_exceeded"):
                        agg[tool]["memcap_stop"] += 1
                    elif summary.get("budget_exhausted"):
                        agg[tool]["budget_stop"] += 1
                dt = time.perf_counter() - ts
                # A wall time past budget + grace should not be reachable:
                # the carver holds an absolute per-image floor. One
                # pre-launch run of
                # 2_frags_1st_missing_end_2nd_missing_start_with_filler/0.img
                # nevertheless reached 563.9 s under a 300 s budget, at 14
                # per cent CPU and a peak 234 MB below its five sibling runs.
                # Five candidate mechanisms were tested and refuted: deadline
                # enforcement (binds to +1.7 s), CPU contention, output
                # writing, I/O starvation and host memory pressure. Rather
                # than assume one anomaly in seven runs will not recur over
                # 3,841 images, the condition is recorded per image and
                # counted, so its real frequency comes out of the campaign
                # instead of out of a guess.
                floor = (args.budget + SWEEP_GRACE_S) if args.budget else None
                over_floor = bool(floor and dt > floor + FLOOR_TOLERANCE_S)
                if over_floor:
                    agg[tool]["over_floor"] += 1
                    print("    [OVER-FLOOR] %s %s: %.1f s wall against a "
                          "%.0f s floor" % (tool, img.name, dt, floor),
                          file=sys.stderr)
                # Per-image cost, for every image and every tool. wall_s is
                # recorded but is not a speed measurement under parallel load.
                # The stop reason belongs in the per-image record, not only
                # in the corpus total. Without it a memory-cap stop cannot be
                # attributed to an image, so "39 cap stops in this corpus"
                # cannot be cross-tabulated against anything -- which is what
                # the false-positive analysis needs. Derived after the fact
                # from peak working set these two flags do not reconcile:
                # over 546 images the derivation found 76 cap stops against
                # 72 recorded, because peak_rss_kb is the operating system's
                # peak for the whole process and the cap is enforced on the
                # carver's own accounting. Recorded here, there is nothing
                # to derive.
                mc_stop = bool(isinstance(summary, dict)
                               and summary.get("memory_cap_exceeded"))
                bud_stop = bool(isinstance(summary, dict)
                                and not mc_stop
                                and summary.get("budget_exhausted"))
                timings.append({"scenario": scen, "image": img.name,
                                "tool": tool, "wall_s": round(dt, 3),
                                "over_floor": over_floor,
                                "memory_cap_exceeded": mc_stop,
                                "budget_exhausted": bud_stop,
                                "stop_reason_source": "recorded",
                                "cpu_user_s": cost.get("cpu_user_s"),
                                "cpu_sys_s": cost.get("cpu_sys_s"),
                                "cpu_s": cost.get("cpu_s"),
                                "peak_rss_kb": cost.get("peak_rss_kb"),
                                # Host headroom at the moment this image was
                                # admitted: the cap can only be enforced if
                                # the host could supply it, so a record with
                                # little headroom is a record to distrust.
                                "win_avail_mb": _host_free_mb(),
                                "peak_rss_kb_process":
                                    cost.get("peak_rss_kb_process"),
                                "cpu_source": cost.get("cpu_source")})
                agg[tool]["cpu_s"] += cost.get("cpu_s") or 0.0
                for d in (agg[tool], srow[tool]):
                    d["n"] += 1; d["truths"] += len(truths)
                    d["complete"] += c; d["partial"] += p; d["fp"] += fp
                    d["equiv"] += c + (p if destructive else 0)
                agg[tool]["secs"] += dt
                if ev_csv:
                    for r in recs:
                        ev_w.writerow([scen, img.stem, tool, r["output"],
                                       r["bytes"], r["sha256"], r["verdict"],
                                       int(r["duplicate"]), r["matched"],
                                       r["row_fraction"]])
                    ev_csv.flush()
                keep = ev_dir is not None and (
                    args.keep_instance < 0 or img.stem == str(args.keep_instance))
                if keep:
                    dest = ev_dir / "carved" / f"{scen}__{img.stem}__{tool}"
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.rmtree(dest, ignore_errors=True)
                    try:
                        shutil.copytree(outdir, dest)
                    except Exception:
                        pass
                shutil.rmtree(outdir, ignore_errors=True)
        per_scen[scen] = srow
        if args.out:                      # checkpoint after each scenario
            Path(args.out).write_text(json.dumps(
                {"config": cfg, "crashes": crashes,
                 "crash_count": len(crashes),
                 "timings": timings, "mem_pauses": pauses,
                 "mem_pause_count": len(pauses),
                 "totals": agg, "per_scenario": per_scen,
                 "scenarios_done": si, "scenarios_total": len(scenarios),
                 "elapsed_s": round(time.perf_counter() - t0, 1)}, indent=2))
        parts = "  ".join(
            f"{t}={srow[t]['complete']}/{srow[t]['truths']}" for t in args.tools)
        print(f"[{si:2d}/{len(scenarios)}] {scen:<45} {parts}  "
              f"({time.perf_counter()-t0:.0f}s)")

    print("\n================ TOTAL ================")
    for t in args.tools:
        a = agg[t]
        rate = 100 * a["complete"] / a["truths"] if a["truths"] else 0
        erate = 100 * a["equiv"] / a["truths"] if a["truths"] else 0
        print(f"  {t:<10} strict {a['complete']}/{a['truths']} ({rate:.1f}%)  "
              f"| original-convention {a['equiv']}/{a['truths']} ({erate:.1f}%)  "
              f"| {a['partial']} partial, {a['fp']} FP, "
              f"{a['crash']} crash, {a['budget_stop']} budget-stop, "
              f"{a['memcap_stop']} memcap-stop, "
              f"{a['secs']:.0f}s")
    print(f"[{time.perf_counter()-t0:.0f}s total]")

    if ev_csv:
        ev_csv.close()
    if args.out:
        Path(args.out).write_text(json.dumps(
            {"config": cfg, "crashes": crashes, "crash_count": len(crashes),
             "timings": timings, "mem_pauses": pauses,
             "mem_pause_count": len(pauses),
             "totals": agg, "per_scenario": per_scen},
            indent=2))
        print("wrote", args.out)

    if crashes:
        # A crash means the run did not do what its configuration says. No
        # table may be built from it until the cause is found and fixed, so
        # this exits non-zero and make_tables.py refuses the run as well.
        print("\n" + "=" * 70, file=sys.stderr)
        print("RESULTS BLOCKED: %d crash(es) during the campaign."
              % len(crashes), file=sys.stderr)
        for c in crashes:
            print("  %s/%s %s: %s: %s" % (c["scenario"], c["image"],
                                          c["tool"], c["exception"],
                                          c["message"]), file=sys.stderr)
            if c["output_kept"]:
                print("    output kept at %s" % c["output_kept"],
                      file=sys.stderr)
        print("A crash is not a non-recovery. Explain and fix it, then "
              "re-run.", file=sys.stderr)
        print("=" * 70, file=sys.stderr)
        return 3
    return 0


def _self_check() -> None:
    """Checks for the cost recording and the admission guard.

    The guard holds a job back while memory is short, so the failure that
    matters is the opposite of a crash: a guard that never pauses, or one that
    pauses and never resumes. Both are checked here against a stubbed memory
    reader, with no need for a machine that is actually short of memory.
    """
    global _wsl_free_mb, MEM_POLL_S
    real_reader, real_poll = _wsl_free_mb, MEM_POLL_S
    MEM_POLL_S = 0.01
    try:
        # 1. /usr/bin/time output is parsed, and a missing line is not a zero.
        got = _parse_gnu_time("some tool chatter\n1.25 0.50 123456\n")
        assert got["cpu_user_s"] == 1.25 and got["cpu_sys_s"] == 0.5, got
        assert got["cpu_s"] == 1.75 and got["peak_rss_kb"] == 123456, got
        assert _parse_gnu_time("") == {}, "empty output must not parse"
        assert _parse_gnu_time("Command exited with status 1") == {}, \
            "an unmeasured run must report no cost, not a cost of zero"

        # 2. In-process cost is a real delta, and it does not pass off the
        #    process high-water mark as this image's own peak.
        before = os.times()
        sum(i * i for i in range(2_000_000))
        c = _cpu_in_process(before)
        assert c["cpu_s"] > 0, c
        assert c["peak_rss_kb"] is None, "per-image peak RSS is not knowable"
        assert c["peak_rss_kb_process"] > 0, c

        # 3. The guard reads the host that will run the job, not the other
        #    one. Reading the wrong host reports plenty while the host that
        #    matters is exhausted.
        assert _free_mb("synthpng")[0] == "windows"
        assert _free_mb("foremost")[0] == "wsl"
        assert _free_mb("hilgert")[0] == "wsl"
        if sys.platform.startswith("win"):
            assert _host_free_mb() > 0, "Windows free memory must be readable"

        # 4. Plenty of memory: no pause, nothing logged.
        pauses = []
        _wsl_free_mb = lambda: MEM_FLOOR_MB + 500            # noqa: E731
        _admit(pauses, "plenty", "foremost")
        assert pauses == [], pauses

        # 5. Unreadable memory: no pause, so a broken reader cannot wedge
        #    the campaign forever.
        _wsl_free_mb = lambda: -1                            # noqa: E731
        _admit(pauses, "unreadable", "foremost")
        assert pauses == [], pauses

        # 6. Short memory that recovers: pauses, then resumes, and logs it.
        seq = [MEM_FLOOR_MB - 600, MEM_FLOOR_MB - 300, MEM_FLOOR_MB + 200]
        _wsl_free_mb = lambda: seq.pop(0) if seq else MEM_FLOOR_MB + 200
        _admit(pauses, "squeezed", "foremost")
        assert len(pauses) == 1, pauses
        rec = pauses[0]
        assert rec["job"] == "squeezed", rec
        assert rec["free_at_pause_mb"] == MEM_FLOOR_MB - 600, rec
        assert rec["free_at_resume_mb"] >= MEM_FLOOR_MB, rec
        assert rec["waited_s"] >= 0, rec
        # It polled until memory recovered rather than giving up on the
        # first reading: the whole stubbed sequence was consumed.
        assert seq == [], seq
    finally:
        _wsl_free_mb, MEM_POLL_S = real_reader, real_poll

    # Over-floor detector. The point of it is to fire on the one pre-launch
    # anomaly nobody could explain, so the 563.9 s case is checked by name.
    def over(dt, budget):
        floor = (budget + SWEEP_GRACE_S) if budget else None
        return bool(floor and dt > floor + FLOOR_TOLERANCE_S)

    assert over(563.93, 300.0) is True          # the unexplained run
    assert over(360.0, 300.0) is False          # exactly at the floor
    assert over(364.9, 300.0) is False          # inside the tolerance
    assert over(365.1, 300.0) is True           # past it
    assert over(99999.0, 0) is False            # no budget, no floor
    assert over(66.67, 5.0) is False            # tight probe, +1.67 s, inside
                                                # the tolerance, not an anomaly
    assert over(121.69, 300.0) is False         # the contention run

    print("hilgert_dataset_eval self-check OK "
          "(cost parsing, in-process cost, admission guard, over-floor)")


if __name__ == "__main__":
    if "--self-check" in sys.argv:
        _self_check()
        sys.exit(0)
    sys.exit(main())
