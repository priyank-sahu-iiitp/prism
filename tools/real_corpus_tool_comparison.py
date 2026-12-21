"""5-tool head-to-head over the real-PNG corpus disk images.

Companion to real_corpus_sweep.py (SynthPNG-only, §3.19) and
tool_comparison.py (battery64-only, §3.17). This script closes the gap: it
builds the SAME kind of k-fragment SEQF disk image used in the real-corpus
sweep (deterministic per source PNG, same Builder/split_sequential as
real_corpus_sweep.build_one), then runs all five tools against each image
and scores them identically by render-hash:

  synthpng   - carve_image(..., validator_name="stream") in-process
  hilgert    - the C++ baseline (WSL, ~/pngc/build/png-carver)
  foremost   - WSL, header/footer carver
  scalpel    - WSL, header/footer carver
  photorec   - WSL, header/footer carver

Usage:
  py tools/real_corpus_tool_comparison.py "<corpus root>" [--per-source N]
     [--k 3] [--block 512] [--budget 60] [--tools synthpng hilgert foremost
     scalpel photorec] [--out results.json] [--work DIR]
"""
from __future__ import annotations

import argparse
import csv
import json
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
from gen_scenarios import Builder, split_sequential      # noqa: E402
from real_corpus_sweep import build_one                  # noqa: E402
# The same scorer and source profiler the main harness uses, so this corpus's
# per-output records carry the identical ten columns and are read by the same
# audit_evidence.py. score_scenario is no longer used: it returns aggregates
# only, and tab:realsource must come from records like every other table.
from hilgert_dataset_eval import (score_outputs,          # noqa: E402
                                  _source_profile)

ALL_TOOLS = ["synthpng", "hilgert", "foremost", "scalpel", "photorec"]

# The pre-registered configuration. Named here rather than defaulted in the
# argument parser so a run of this corpus cannot drift from the campaign's.
ANCHOR_MODE = "known"
EMISSION = "runs"
MEM_CAP_MB = 3000
EV_FIELDS = ("scenario", "instance", "tool", "output", "bytes", "sha256",
             "verdict", "duplicate", "matched", "row_fraction")


class WorkerKilled(RuntimeError):
    """A carve worker died without writing its record."""

    def __init__(self, returncode: int, stderr: str) -> None:
        super().__init__("worker exited %s without a record" % returncode)
        self.returncode = returncode
        self.stderr = stderr


def _wslpath(p: Path) -> str:
    s = str(p.resolve()).replace("\\", "/")
    drive = s[0].lower()
    return f"/mnt/{drive}{s[2:]}"


def flatten_pngs(src: Path, dst: Path) -> int:
    dst.mkdir(parents=True, exist_ok=True)
    n = 0
    for p in sorted(src.rglob("*.png")):
        (dst / f"{n:04d}.png").write_bytes(p.read_bytes())
        n += 1
    return n


# ------------------------------------------------------------------------ #
# Per-tool runners. Each writes zero or more .png files under `out`.
# ------------------------------------------------------------------------ #

def run_synthpng(img: Path, out: Path, block: int, budget: float,
                 mem_cap_mb: int) -> dict:
    """Carve one image in its own process via carve_one.py.

    It used to call carve_image in-process, which cannot work here for two
    reasons. A peak-RSS reading is a process high-water mark, so one heavy
    image poisoned every later image's figure and could trip the cap on an
    image that never approached it. And an in-process call took no memory
    cap at all, so this corpus would have been the one corpus carved outside
    the pre-registered 3,000 MB configuration.

    Returns carve_one.py's JSON summary, so the caller can record cost, peak
    and the stop reason the same way the main harness does.
    """
    out.mkdir(parents=True, exist_ok=True)
    cmd = [sys.executable, str(HERE / "carve_one.py"), str(img), str(out),
           "--blocksize", str(block), "--budget", str(budget),
           "--mem-cap-mb", str(mem_cap_mb), "--anchor-mode", ANCHOR_MODE,
           "--emission", EMISSION, "--max-runs", "4"]
    r = subprocess.run(cmd, check=False, capture_output=True, text=True,
                       errors="replace", timeout=budget * 3 + 120)
    line = (r.stdout or "").strip().splitlines()
    if not line:
        raise WorkerKilled(r.returncode, r.stderr or "")
    return json.loads(line[-1])


def run_hilgert(img: Path, out: Path, budget: float) -> None:
    """Copy into a scratch dir inside WSL (avoids /mnt/c I/O overhead and
    matches run_carve_all.ps1's invocation), run with a timeout, copy the
    carved_* output back."""
    out.mkdir(parents=True, exist_ok=True)
    wimg = _wslpath(img)
    wout = _wslpath(out)
    tag = img.stem
    bash = (
        f"export LD_LIBRARY_PATH=$HOME/boostroot/usr/lib/x86_64-linux-gnu; "
        f"rm -rf /tmp/carve_{tag}; mkdir -p /tmp/carve_{tag}; "
        f"cp '{wimg}' /tmp/carve_{tag}/ && cd /tmp/carve_{tag} && "
        f"timeout {int(budget)} $HOME/pngc/build/png-carver '{img.name}' "
        f">/dev/null 2>&1; "
        f"cp -r /tmp/carve_{tag}/carved_*/. '{wout}'/ 2>/dev/null; "
        f"rm -rf /tmp/carve_{tag}"
    )
    subprocess.run(["wsl", "bash", "-lc", bash], check=False,
                   timeout=budget + 30)


def run_foremost(img: Path, out: Path, budget: float) -> None:
    out.mkdir(parents=True, exist_ok=True)
    subprocess.run(["wsl", "bash", "-lc",
                    f"timeout {int(budget)} foremost -t png -i '{_wslpath(img)}' "
                    f"-o '{_wslpath(out)}/fm' >/dev/null 2>&1"],
                   check=False, timeout=budget + 30)


def run_scalpel(img: Path, out: Path, budget: float) -> None:
    out.mkdir(parents=True, exist_ok=True)
    conf = out / "scalpel.conf"
    conf.write_text("png y 20000000 \\x89PNG \\x49\\x45\\x4e\\x44\\xae\\x42\\x60\\x82\n")
    subprocess.run(["wsl", "bash", "-lc",
                    f"timeout {int(budget)} scalpel -c '{_wslpath(conf)}' "
                    f"-o '{_wslpath(out)}/sc' '{_wslpath(img)}' >/dev/null 2>&1"],
                   check=False, timeout=budget + 30)


def run_photorec(img: Path, out: Path, budget: float) -> None:
    (out / "pr").mkdir(parents=True, exist_ok=True)
    subprocess.run(["wsl", "bash", "-lc",
                    f"timeout {int(budget)} photorec /d '{_wslpath(out)}/pr/recup' "
                    f"/cmd '{_wslpath(img)}' "
                    f"fileopt,everything,disable,png,enable,search "
                    f">/dev/null 2>&1"],
                   check=False, timeout=budget + 30)


EXTERNAL_RUNNERS = {"foremost": run_foremost, "scalpel": run_scalpel,
                    "photorec": run_photorec}


# ------------------------------------------------------------------------ #

def sweep(corpus: Path, per_source: int, k: int, block: int, budget: float,
         tools: list[str], workroot: Path, mem_cap_mb: int = MEM_CAP_MB,
         ev_w=None, ev_fh=None, keep: bool = True,
         timings: list | None = None) -> dict:
    results: dict = {}
    if timings is None:
        timings = []
    for src in sorted(p for p in corpus.iterdir() if p.is_dir()):
        pngs = sorted(src.rglob("*.png"))
        if per_source:
            step = max(1, len(pngs) // per_source)
            pngs = pngs[::step][:per_source]
        agg = {t: {"n": 0, "complete": 0, "partial": 0, "fp": 0,
                   "carve_fail": 0, "budget_stop": 0, "memcap_stop": 0,
                   "os_killed": 0, "secs": 0.0, "cpu_s": 0.0}
               for t in tools}
        skipped = 0
        work = workroot / src.name
        work.mkdir(parents=True, exist_ok=True)
        t_src0 = time.perf_counter()
        for idx, png in enumerate(pngs):
            ddwork = work / f"src_img{idx:04d}"
            ddwork.mkdir(parents=True, exist_ok=True)
            dd = build_one(png, ddwork, k, block, idx)
            if dd is None:
                skipped += 1
                continue
            # One ground truth per image: build_one fragments exactly one
            # source PNG ("f0"), so the truth set is that PNG's profile.
            # Scored with the harness's score_outputs rather than
            # score_scenario, because only the former yields per-output
            # records, and every table number must come from records.
            byte_hash, digs, w, hgt, render = _source_profile(str(png))
            truths = [{"name": png.name, "sha256": byte_hash, "digs": digs,
                       "w": w, "h": hgt, "render": render, "best": None}]
            instance = f"img{idx:04d}"
            for tool in tools:
                agg[tool]["n"] += 1
                outdir = work / f"{instance}_{tool}"
                if outdir.exists():
                    shutil.rmtree(outdir, ignore_errors=True)
                ts = time.perf_counter()
                summary = None
                try:
                    if tool == "synthpng":
                        summary = run_synthpng(dd, outdir, block, budget,
                                               mem_cap_mb)
                        flat = outdir
                    elif tool == "hilgert":
                        run_hilgert(dd, outdir, budget)
                        flat = outdir / "flat"
                        flatten_pngs(outdir, flat)
                    else:
                        EXTERNAL_RUNNERS[tool](dd, outdir, budget)
                        flat = outdir / "flat"
                        flatten_pngs(outdir, flat)
                    c, p, fp, _rates, recs = score_outputs(truths, flat)
                except WorkerKilled as exc:
                    agg[tool]["os_killed"] += 1
                    print(f"    [OS-KILLED] {tool} on {png.name}: exit "
                          f"{exc.returncode}", file=sys.stderr)
                    continue
                except Exception as exc:
                    agg[tool]["carve_fail"] += 1
                    print(f"    [!] {tool} failed on {png.name}: "
                          f"{type(exc).__name__}: {exc}", file=sys.stderr)
                    continue
                dt = time.perf_counter() - ts
                agg[tool]["complete"] += c
                agg[tool]["partial"] += p
                agg[tool]["fp"] += fp
                agg[tool]["secs"] += dt
                if summary is not None:
                    # Mutually exclusive, and in the same order the main
                    # harness uses.
                    if summary.get("memory_cap_exceeded"):
                        agg[tool]["memcap_stop"] += 1
                    elif summary.get("budget_exhausted"):
                        agg[tool]["budget_stop"] += 1
                    agg[tool]["cpu_s"] += summary.get("cpu_s") or 0.0
                    timings.append({
                        "source": src.name, "instance": instance,
                        "image": png.name, "tool": tool,
                        "wall_s": round(dt, 3),
                        "cpu_s": summary.get("cpu_s"),
                        "cpu_user_s": summary.get("cpu_user_s"),
                        "cpu_sys_s": summary.get("cpu_sys_s"),
                        "peak_rss_kb": summary.get("peak_rss_kb"),
                        "mem_cap_mb": summary.get("mem_cap_mb"),
                        "budget_exhausted": summary.get("budget_exhausted"),
                        "memory_cap_exceeded":
                            summary.get("memory_cap_exceeded"),
                    })
                if ev_w is not None:
                    for r in recs:
                        ev_w.writerow([f"seqf_real/{src.name}", instance,
                                       tool, r["output"], r["bytes"],
                                       r["sha256"], r["verdict"],
                                       int(r["duplicate"]), r["matched"],
                                       r["row_fraction"]])
                    ev_fh.flush()
            # The built disk image is reproducible from the source PNG, the
            # seed and the block size, so it is removed. Carved outputs are
            # not: they are the evidence, and are kept unless the caller
            # explicitly asks otherwise.
            shutil.rmtree(ddwork, ignore_errors=True)
            if not keep:
                for tool in tools:
                    shutil.rmtree(work / f"{instance}_{tool}",
                                  ignore_errors=True)
        results[src.name] = {"skipped": skipped, "tools": agg}
        elapsed = time.perf_counter() - t_src0
        print(f"\n=== {src.name}  ({elapsed:.0f}s) ===")
        for tool in tools:
            a = agg[tool]
            rate = 100 * a["complete"] / a["n"] if a["n"] else 0
            print(f"  {tool:<10} {a['complete']:>3}/{a['n']:<3} complete "
                  f"({rate:4.0f}%)  partial={a['partial']}  FP={a['fp']}  "
                  f"fail={a['carve_fail']}")
    return results


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("corpus")
    ap.add_argument("--per-source", type=int, default=0)
    ap.add_argument("--k", type=int, default=3)
    ap.add_argument("--block", type=int, default=512)
    ap.add_argument("--budget", type=float, default=60.0)
    ap.add_argument("--tools", nargs="+", default=ALL_TOOLS)
    ap.add_argument("--out", default=None)
    ap.add_argument("--work", default=None)
    ap.add_argument("--mem-cap-mb", type=int, default=MEM_CAP_MB,
                    help="per-worker cap, the pre-registered 3000 by default")
    ap.add_argument("--evidence", default=None,
                    help="directory for the per-output evidence CSV")
    ap.add_argument("--keep-instance", type=int, default=-1,
                    help="-1 keeps every carved output, as the campaign does")
    args = ap.parse_args(argv)

    work = Path(args.work) if args.work else \
        Path("./_work/_realsweep_5tool")
    work.mkdir(parents=True, exist_ok=True)

    # The configuration this run actually used, written beside the records so
    # a reader never has to infer it. The campaign's rule is that every table
    # number comes from records; a record without its configuration is not
    # enough to satisfy that.
    stamp = {"anchor_mode": ANCHOR_MODE, "emission": EMISSION,
             "blocksize": args.block, "budget_s_per_image": args.budget,
             "mem_cap_mb_per_worker": args.mem_cap_mb,
             "k_fragments": args.k, "keep_instance": args.keep_instance,
             "tools": list(args.tools), "corpus": str(args.corpus),
             "started": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}

    ev_fh = ev_w = None
    if args.evidence:
        ev_dir = Path(args.evidence)
        ev_dir.mkdir(parents=True, exist_ok=True)
        ev_path = ev_dir / "evidence_real_corpus.csv"
        fresh = not ev_path.exists() or ev_path.stat().st_size == 0
        if not fresh:
            # Never append onto a row that was cut off mid-write.
            with open(ev_path, "rb") as probe:
                probe.seek(-1, 2)
                torn = probe.read(1) != b"\n"
        else:
            torn = False
        ev_fh = open(ev_path, "a", newline="", encoding="utf-8")
        if torn:
            ev_fh.write("\n")
            ev_fh.flush()
            print(f"    [REPAIR] {ev_path.name} ended mid-row; newline "
                  f"inserted before appending", file=sys.stderr)
        ev_w = csv.writer(ev_fh)
        if fresh:
            ev_w.writerow(list(EV_FIELDS))
            ev_fh.flush()
        (ev_dir / "config.json").write_text(json.dumps(stamp, indent=2),
                                            encoding="utf-8")

    t0 = time.perf_counter()
    print(f"5-tool sweep: k={args.k}-fragment SEQF, block={args.block}, "
          f"per-source={args.per_source or 'all'}, tools={args.tools}")
    print(f"config: anchor={ANCHOR_MODE} emission={EMISSION} "
          f"budget={args.budget}s cap={args.mem_cap_mb}MB "
          f"keep_instance={args.keep_instance}")
    timings: list = []
    res = sweep(Path(args.corpus), args.per_source, args.k, args.block,
               args.budget, args.tools, work, mem_cap_mb=args.mem_cap_mb,
               ev_w=ev_w, ev_fh=ev_fh, keep=args.keep_instance < 0,
               timings=timings)

    print("\n================ TOTAL ================")
    totals = {}
    for tool in args.tools:
        tot = {kk: sum(r["tools"][tool][kk] for r in res.values())
              for kk in ("n", "complete", "partial", "fp", "carve_fail",
                         "budget_stop", "memcap_stop", "os_killed",
                         "secs", "cpu_s")}
        totals[tool] = tot
        rate = 100 * tot["complete"] / tot["n"] if tot["n"] else 0
        print(f"  {tool:<10} {tot['complete']}/{tot['n']} complete "
              f"({rate:.1f}%), {tot['partial']} partial, {tot['fp']} FP, "
              f"{tot['carve_fail']} carve-fail")
    print(f"\n[{time.perf_counter()-t0:.0f}s total]")

    if ev_fh is not None:
        ev_fh.close()

    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(json.dumps(
            {"config": stamp, "per_source": res, "totals": totals,
             "timings": timings}, indent=2), encoding="utf-8")

    killed = sum(totals[t].get("os_killed", 0) for t in args.tools)
    failed = sum(totals[t].get("carve_fail", 0) for t in args.tools)
    if killed or failed:
        print(f"\nRESULTS BLOCKED: {killed} os-killed, {failed} carve-fail. "
              f"The campaign rule is to stop and explain, not to carry on.",
              file=sys.stderr)
        return 3
    return 0


def _self_check() -> int:
    """Carve two real images end to end and prove the records are written.

    The defect this guards against is the one that was shipped: a corpus that
    produces aggregates and no per-output records, carved outside the
    pre-registered memory cap, with its outputs deleted afterwards.
    """
    import tempfile
    corpus = Path(r"J:\synthpng\02-datasets\PNG Corpora")
    if not corpus.exists():
        print("self-check needs the real corpus at %s" % corpus,
              file=sys.stderr)
        return 1
    tmp = Path(tempfile.mkdtemp(prefix="realcheck_"))
    ev = tmp / "evidence"
    out = tmp / "run.json"
    rc = main([str(corpus), "--per-source", "1", "--tools", "synthpng",
               "--block", "512", "--budget", "60", "--mem-cap-mb", "3000",
               "--work", str(tmp / "work"), "--evidence", str(ev),
               "--out", str(out)])
    assert rc == 0, rc

    rows = (ev / "evidence_real_corpus.csv").read_text(
        encoding="utf-8").strip().splitlines()
    assert rows[0] == ",".join(EV_FIELDS), rows[0]
    assert len(rows) > 1, "no per-output records were written"

    cfg = json.loads((ev / "config.json").read_text(encoding="utf-8"))
    assert cfg["mem_cap_mb_per_worker"] == 3000, cfg
    assert cfg["emission"] == "runs" and cfg["anchor_mode"] == "known", cfg

    run = json.loads(out.read_text(encoding="utf-8"))
    assert run["config"]["mem_cap_mb_per_worker"] == 3000, run["config"]
    t = run["timings"]
    assert t, "no per-image cost recorded"
    assert all(x["mem_cap_mb"] == 3000 for x in t), t
    assert all(x["cpu_s"] is not None for x in t), t
    # One process per image: a peak must not be a running maximum.
    assert all(x["peak_rss_kb"] for x in t), t

    kept = list((tmp / "work").rglob("*.png"))
    assert kept, "carved outputs were deleted; --keep-instance -1 means keep"

    print("real_corpus_tool_comparison self-check OK "
          "(%d evidence rows, %d cost records, %d outputs kept, cap stamped)"
          % (len(rows) - 1, len(t), len(kept)))
    print("  scratch left at %s" % tmp)
    return 0


if __name__ == "__main__":
    if "--self-check" in sys.argv:
        sys.exit(_self_check())
    sys.exit(main())
