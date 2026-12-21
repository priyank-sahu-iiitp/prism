"""Head-to-head: deployed carvers (foremost, scalpel, photorec) vs SynthPNG.

Runs each external carver (via WSL) on every scenario in a battery directory,
flattens its recovered PNGs, and scores them against the scenario manifest with
the SAME render-hash grading as run_battery.py — so the numbers are directly
comparable. Contiguous carvers are expected to recover CONT and fail the
fragmented scenarios; that gap is the point.

Usage: py tools/tool_comparison.py BATTERY_DIR [--tools foremost scalpel photorec]
Requires WSL with foremost/scalpel/photorec installed; scoring needs PIL here.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from score import score_scenario  # noqa: E402


def _wslpath(p: Path) -> str:
    s = str(p.resolve()).replace("\\", "/")
    drive = s[0].lower()
    return f"/mnt/{drive}{s[2:]}"


def run_foremost(img: Path, out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    subprocess.run(["wsl", "bash", "-lc",
                    f"foremost -t png -i {_wslpath(img)} -o {_wslpath(out)}/fm "
                    f">/dev/null 2>&1"], check=False)


def run_scalpel(img: Path, out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    conf = out / "scalpel.conf"
    conf.write_text("png y 20000000 \\x89PNG \\x49\\x45\\x4e\\x44\\xae\\x42\\x60\\x82\n")
    subprocess.run(["wsl", "bash", "-lc",
                    f"scalpel -c {_wslpath(conf)} -o {_wslpath(out)}/sc "
                    f"{_wslpath(img)} >/dev/null 2>&1"], check=False)


def run_photorec(img: Path, out: Path) -> None:
    (out / "pr").mkdir(parents=True, exist_ok=True)
    subprocess.run(["wsl", "bash", "-lc",
                    f"photorec /d '{_wslpath(out)}/pr/recup' /cmd '{_wslpath(img)}' "
                    f"fileopt,everything,disable,png,enable,search "
                    f">/dev/null 2>&1"], check=False)


RUNNERS = {"foremost": run_foremost, "scalpel": run_scalpel,
           "photorec": run_photorec}


def flatten_pngs(src: Path, dst: Path) -> int:
    dst.mkdir(parents=True, exist_ok=True)
    n = 0
    for p in src.rglob("*.png"):
        (dst / f"{n:04d}.png").write_bytes(p.read_bytes())
        n += 1
    return n


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("battery")
    ap.add_argument("--tools", nargs="+",
                    default=["foremost", "scalpel", "photorec"])
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    battery = Path(args.battery)
    images = sorted(battery.glob("*.dd"))
    scratch = Path(tempfile.mkdtemp(prefix="toolcmp_"))
    rows = {t: {"complete": 0, "partial": 0, "fp": 0, "truths": 0}
            for t in args.tools}

    print(f"{'scenario':<14} " + " ".join(f"{t:>20}" for t in args.tools))
    for img in images:
        manifest = Path(str(img) + ".json")
        if not manifest.exists():
            continue
        cells = []
        for tool in args.tools:
            work = scratch / f"{img.stem}_{tool}"
            RUNNERS[tool](img, work)
            flat = work / "flat"
            flatten_pngs(work, flat)
            try:
                s = score_scenario(manifest, flat)
            except Exception as exc:
                cells.append(f"ERR:{type(exc).__name__}")
                continue
            rows[tool]["complete"] += s["complete"]
            rows[tool]["partial"] += s["partial"]
            rows[tool]["fp"] += s["fp_distinct"]
            rows[tool]["truths"] += s["truths"]
            cells.append(f"C{s['complete']}/P{s['partial']}/FP{s['fp_distinct']}")
        print(f"{img.stem:<14} " + " ".join(f"{c:>20}" for c in cells))

    print("\n=== aggregate (complete / partial / distinct-FP over all truths) ===")
    for t in args.tools:
        r = rows[t]
        print(f"  {t:<10} {r['complete']}/{r['truths']} complete, "
              f"{r['partial']} partial, {r['fp']} FP")
    print("  (compare SynthPNG: battery64 512B = 13/21 complete, 0 FP)")

    if args.out:
        Path(args.out).write_text(json.dumps(rows, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
