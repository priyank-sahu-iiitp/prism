#!/usr/bin/env python3
r"""Carve a corpus keeping the carver's full per-image summary.

Why this exists. The campaign harness calls tools/carve_one.py, which
filters the carver's summary down to the handful of keys the harness reads
(_KEEP) and drops the rest, including the per-file `miss_recovery` block.
That block is the restart: its payload offset, bit offset and row counts are
what the taint evaluation replays and what the structural sync label is
computed from. So the campaign's chunk-count records cannot answer a
question about restarts, however complete they are about outcomes -- the
field was never written.

The held-out taint analysis needs records of the same shape as
08-session-evidence/firing/{ref,real}/*.json, which an earlier run produced
for the reference and real corpora. This script produces them for any
corpus, with the carver untouched: it calls carve_image directly, one
process per image for the same reason carve_one.py does, and writes the
whole summary.

It deliberately does not reuse carve_one.py: that file is spawned per image
by a campaign that may be running, and editing it mid-run is how a frozen
run stops being one.

Usage:
    py tools/capture_records.py <corpus-root> <outdir> [--blocksize 512]
        [--budget 300] [--mem-cap-mb 3000] [--workers 2] [--limit N]
    py tools/capture_records.py --self-check
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent

CHILD = r'''
import json, os, sys, time
from pathlib import Path
sys.path.insert(0, r"%s")
from pngcarver.carve import carve_image
from pngcarver import resync
img, out, bs, bud, cap, am, em, mr = sys.argv[1:9]
t0 = time.perf_counter(); c0 = os.times()
err, s = None, {}
try:
    s = carve_image(Path(img), Path(out), blocksize=int(bs),
                    validator_name="stream", max_runs=int(mr),
                    miss_recovery=True, anchor_mode=am, emission=em,
                    mem_cap_mb=int(cap), budget=float(bud)) or {}
except BaseException as exc:
    import traceback
    err = {"exception": type(exc).__name__, "message": str(exc),
           "traceback": traceback.format_exc()}
c1 = os.times()
s = dict(s)
s.update({"image": img, "size_bytes": os.path.getsize(img),
          "blocksize": int(bs), "validator": "stream",
          "max_runs": int(mr), "anchor_mode": am, "emission": em,
          "mem_cap_mb": int(cap), "budget_s": float(bud),
          "wall_s": round(time.perf_counter() - t0, 3),
          "cpu_s": round((c1.user - c0.user) + (c1.system - c0.system), 3),
          "peak_rss_kb": int(resync._peak_rss() // 1024),
          "error": err})
sys.stdout.write(json.dumps(s, default=str) + "\n")
''' % str(HERE.parent)


def images(root: Path, limit: int | None):
    """Every .img under the corpus, grouped scenario/image, sorted."""
    scen = root / "scenarios"
    if (scen / "scenarios").is_dir():
        scen = scen / "scenarios"        # the datasets nest it twice
    out = []
    for d in sorted(p for p in scen.iterdir() if p.is_dir()):
        imgs = sorted(d.glob("*.img"))
        out += [(d.name, p) for p in (imgs[:limit] if limit else imgs)]
    return out


def carve(job):
    scen, img, outdir, a, childpy = job
    rec_path = outdir / f"{scen}__{img.stem}.json"
    if rec_path.exists():
        return scen, img.name, "skipped", 0.0
    work = outdir / "work" / f"{scen}__{img.stem}"
    work.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    p = subprocess.run(
        [sys.executable, "-I", str(childpy), str(img), str(work),
         str(a.blocksize), str(a.budget), str(a.mem_cap_mb),
         a.anchor_mode, a.emission, str(a.max_runs)],
        capture_output=True, text=True, errors="replace",
        timeout=a.budget * 3 + 120)
    lines = (p.stdout or "").strip().splitlines()
    if not lines:
        rec = {"image": str(img), "scenario": scen, "status": "no-record",
               "returncode": p.returncode, "stderr_tail": (p.stderr or "")[-600:]}
    else:
        rec = json.loads(lines[-1])
        rec["scenario"] = scen
    rec_path.write_text(json.dumps(rec, indent=1), encoding="utf-8")
    return scen, img.name, ("error" if rec.get("error") or
                            rec.get("status") == "no-record" else "ok"), \
        time.time() - t0


def restart_count(outdir: Path):
    """How many accepted restarts the records hold: the taint case list."""
    n = 0
    for f in sorted(outdir.glob("*.json")):
        rec = json.loads(f.read_text(encoding="utf-8"))
        for fi in rec.get("files", []) or []:
            mr = fi.get("miss_recovery")
            if mr and (mr.get("rows_tail") or 0) > 0:
                n += 1
    return n


def self_check():
    """The record shape this script exists to preserve."""
    rec = {"files": [{"miss_recovery": {"rows_tail": 12, "payload_offset": 1,
                                        "bit_offset": 3}},
                     {"miss_recovery": {"rows_tail": 0}},
                     {"miss_recovery": None},
                     {}]}
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        p = Path(td)
        (p / "s__0.json").write_text(json.dumps(rec), encoding="utf-8")
        # only the restart that placed rows counts as an accepted restart
        assert restart_count(p) == 1, restart_count(p)
        (p / "s__1.json").write_text(json.dumps({"files": []}), encoding="utf-8")
        assert restart_count(p) == 1
    assert "miss_recovery=True" in CHILD
    print("self-check OK: accepted restarts counted, miss_recovery requested")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("root", nargs="?")
    ap.add_argument("outdir", nargs="?")
    ap.add_argument("--blocksize", type=int, default=512)
    ap.add_argument("--budget", type=float, default=300.0)
    ap.add_argument("--mem-cap-mb", type=int, default=3000)
    ap.add_argument("--anchor-mode", default="known")
    ap.add_argument("--emission", default="runs")
    ap.add_argument("--max-runs", type=int, default=4)
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--limit", type=int, help="first N images per scenario")
    ap.add_argument("--self-check", action="store_true")
    a = ap.parse_args()
    if a.self_check:
        self_check()
        return 0
    if not a.root or not a.outdir:
        ap.error("root and outdir are required")
    outdir = Path(a.outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    childpy = outdir / "_child.py"
    childpy.write_text(CHILD, encoding="utf-8")
    jobs = [(s, p, outdir, a, childpy) for s, p in images(Path(a.root), a.limit)]
    print(f"{len(jobs)} images, {a.workers} workers, cap {a.mem_cap_mb} MB, "
          f"budget {a.budget} s", flush=True)
    bad, t0 = 0, time.time()
    with ThreadPoolExecutor(max_workers=a.workers) as ex:
        for i, (scen, img, state, dt) in enumerate(ex.map(carve, jobs), 1):
            if state == "error":
                bad += 1
                print(f"  [{i}/{len(jobs)}] {scen}/{img} {state}", flush=True)
            elif i % 50 == 0:
                print(f"  [{i}/{len(jobs)}] {dt:.1f}s "
                      f"({time.time() - t0:.0f}s elapsed)", flush=True)
    print(f"done in {time.time() - t0:.0f}s; {bad} error(s); "
          f"{restart_count(outdir)} accepted restarts")
    return 2 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
