#!/usr/bin/env python3
"""Verify the Phase 2 stratified sample against the archived per-output hashes.

The archive was produced without a per-image time budget. The campaign's
sample runs the same baselines under a 300 s budget, enforced for the
external tools by GNU `timeout` inside WSL. An image the budget stops
therefore has every right to differ from its archived output without the
archive being wrong, so it is reported separately and is not a mismatch.

Verification rule (set by the user, 2026-12-13):

  * Compare output hashes only for sample images that finished within the
    budget.
  * Report budget-stopped sample images separately, with count and ids.
    They are not mismatches and do not trigger a re-run.
  * A mismatch on an image that finished within budget means a full re-run
    of that carver/corpus pair, and is reported before anything is rebuilt.

Budget-stop detection for the external baselines is by wall time, because
`timeout`'s exit status is discarded by the runner's shell line (`...;
cp -r ...`) and never reaches the record. The carver's own
`budget_exhausted` flag is only set from its own summary and stays False
for hilgert and scalpel3, so it cannot be used here. An image killed at
the budget reads a wall just over it; BUDGET_EPS_S absorbs the WSL
start-up and copy-out either side of the carve.

Usage:
    py tools/verify_phase2_sample.py [--campaign J:/synthpng/07-campaign]
                                     [--archive J:/synthpng]
                                     [--json out.json]
    py tools/verify_phase2_sample.py --self-check
"""
from __future__ import annotations

import argparse
import csv
import glob
import json
import os
import sys
from collections import defaultdict

BUDGET_EPS_S = 1.0   # wall >= budget - this counts as a budget stop

# corpus name in the campaign -> directory of archived outputs_*.csv files.
# The destructive corpora built from the real PNG pool (derived-*) have no
# archived per-output hashes at all, so nothing can be verified for them;
# they are listed so the report says so rather than passing them over.
ARCHIVE = {
    "reference-reorder":     "03-evaluation-evidence/hilgert_evidence",
    "reference-destructive": "03-evaluation-evidence/hilgert_evidence",
    "extension":             "03-evaluation-evidence/hilgert_ext_evidence",
    "alloc-512":             "06-blocksize-sweep/evidence_512",
    "alloc-4096":            "06-blocksize-sweep/evidence_4096",
    "alloc-8192":            "06-blocksize-sweep/evidence_8192",
    "alloc-16384":           "06-blocksize-sweep/evidence_16384",
    "alloc-32768":           "06-blocksize-sweep/evidence_32768",
    "alloc-65536":           "06-blocksize-sweep/evidence_65536",
    "derived-reorder":       None,
    "derived-destructive":   None,
}


def read_outputs(d):
    """(scenario, instance, tool, output) -> sha256, from outputs_*.csv.

    Several shardings of the same run sit side by side in the archive
    directories (shard0of4 and shard0of7 both exist). They are the same
    carves under a different split, so a key seen twice with the same hash
    is not a conflict; a key seen twice with different hashes is, and is
    returned so the caller can report it rather than silently taking one.
    """
    out, clashes, malformed = {}, [], []
    for f in sorted(glob.glob(os.path.join(d, "outputs_*.csv"))):
        with open(f, newline="", encoding="utf-8", errors="replace") as fh:
            for row in csv.DictReader(fh):
                if row.get("scenario") == "scenario":
                    continue
                # Some archive CSVs carry rows whose fields slipped a column:
                # in evidence_512 two of them hold a tool name where the hash
                # belongs. A row whose sha256 is not 64 hex digits is not a
                # hash, so it is counted as malformed rather than compared.
                h = (row.get("sha256") or "").strip().lower()
                if len(h) != 64 or any(c not in "0123456789abcdef" for c in h):
                    malformed.append(f"{row.get('scenario')}/"
                                     f"{row.get('instance')} in "
                                     f"{os.path.basename(f)}")
                    continue
                row["sha256"] = h
                # A stray row whose tool column holds a hash is a known
                # defect in evidence_512; skip it rather than key on it.
                if len(row.get("tool") or "") > 20:
                    continue
                k = (row["scenario"], str(row["instance"]), row["tool"],
                     row["output"])
                if k in out and out[k] != row["sha256"]:
                    clashes.append(k)
                out[k] = row["sha256"]
    return out, clashes, malformed


def stop_flags(run_jsons, budget_default=300.0):
    """(scenario, image, tool) -> ('budget'|'cap'|'ok', wall_s)."""
    flags = {}
    for f in run_jsons:
        with open(f, encoding="utf-8") as fh:
            j = json.load(fh)
        budget = float((j.get("config") or {}).get("budget_s") or
                       budget_default)
        for r in j.get("timings", []):
            wall = float(r.get("wall_s") or 0.0)
            if r.get("memory_cap_exceeded"):
                why = "cap"
            elif r.get("budget_exhausted") or wall >= budget - BUDGET_EPS_S:
                why = "budget"
            else:
                why = "ok"
            flags[(r["scenario"], r["image"], r["tool"])] = (why, wall)
    return flags


def instance_of(image):
    """'7.img' -> '7'. The evidence CSVs key on the instance number."""
    return os.path.splitext(image)[0]


def verify(campaign, archive):
    report = {"corpora": [], "rule": "hashes compared only for sample images "
                                     "that finished within the budget"}
    for d in sorted(glob.glob(os.path.join(campaign, "phase2", "*-sample"))):
        corpus = os.path.basename(d)[: -len("-sample")]
        runs = sorted(glob.glob(os.path.join(d, "*.json")))
        flags = stop_flags(runs)
        live, live_clashes, live_bad = read_outputs(os.path.join(d, "evidence"))
        entry = {"corpus": corpus, "sample_carves": len(flags),
                 "live_hash_clashes": len(live_clashes),
                 "live_malformed_rows": live_bad}
        arch_dir = ARCHIVE.get(corpus, None)
        if not arch_dir:
            entry["verifiable"] = False
            entry["reason"] = ("no archived per-output hashes exist for this "
                               "corpus" if corpus in ARCHIVE else
                               "corpus not in the archive map")
            report["corpora"].append(entry)
            continue
        arch, arch_clashes, arch_bad = read_outputs(
            os.path.join(archive, arch_dir))
        entry.update(verifiable=True, archive=arch_dir,
                     archive_hash_clashes=len(arch_clashes),
                     archive_malformed_rows=arch_bad)

        per_tool = defaultdict(lambda: {"compared": 0, "match": 0,
                                        "mismatch": [], "match_empty": 0,
                                        "budget_stopped": [],
                                        "cap_stopped": [],
                                        "no_archive_rows": []})
        for (scen, image, tool), (why, wall) in sorted(flags.items()):
            t = per_tool[tool]
            inst = instance_of(image)
            if why == "budget":
                t["budget_stopped"].append(f"{scen}/{image} {wall:.1f}s")
                continue
            if why == "cap":
                t["cap_stopped"].append(f"{scen}/{image} {wall:.1f}s")
                continue
            # Compare the multiset of content hashes, not the filenames.
            # scalpel3 names every output
            # UUIDS-$$<random uuid>$$...$$-<sha256>.png, so the name differs
            # on every run while the bytes are identical; keying on the name
            # reported all 19 of its sampled carves as mismatches when the
            # sha256 in those very names agreed. The claim being tested is
            # that the same bytes come out, and that is what this compares.
            a_keys = sorted(v for k, v in arch.items()
                            if k[0] == scen and k[1] == inst and k[2] == tool)
            l_keys = sorted(v for k, v in live.items()
                            if k[0] == scen and k[1] == inst and k[2] == tool)
            if not a_keys and not l_keys:
                # Both runs emitted nothing for this image. Agreement on
                # emitting nothing is agreement.
                t["compared"] += 1
                t["match"] += 1
                t["match_empty"] += 1
                continue
            if not a_keys:
                t["no_archive_rows"].append(f"{scen}/{image}")
                continue
            t["compared"] += 1
            if a_keys == l_keys:
                t["match"] += 1
            else:
                only_a = [h[:12] for h in a_keys if h not in l_keys]
                only_l = [h[:12] for h in l_keys if h not in a_keys]
                t["mismatch"].append(
                    f"{scen}/{image}: {len(a_keys)} archive output(s) vs "
                    f"{len(l_keys)} live; archive-only {only_a}, "
                    f"live-only {only_l}")

        entry["tools"] = {}
        archive_tools = {k[2] for k in arch}
        for tool, t in sorted(per_tool.items()):
            t["archive_has_tool"] = tool in archive_tools
            entry["tools"][tool] = {
                "compared": t["compared"], "match": t["match"],
                "match_both_emitted_nothing": t["match_empty"],
                "match_rate": (round(t["match"] / t["compared"], 4)
                               if t["compared"] else None),
                "mismatch_count": len(t["mismatch"]),
                "mismatch_ids": t["mismatch"],
                "budget_stopped_count": len(t["budget_stopped"]),
                "budget_stopped_ids": t["budget_stopped"],
                "cap_stopped_count": len(t["cap_stopped"]),
                "cap_stopped_ids": t["cap_stopped"],
                "absent_from_archive": t["no_archive_rows"],
                "archive_has_tool": t["archive_has_tool"],
            }
        report["corpora"].append(entry)
    return report


def render(report):
    lines, rerun = [], []
    for e in report["corpora"]:
        if not e.get("verifiable"):
            lines.append(f"{e['corpus']:24s} NOT VERIFIABLE -- {e['reason']}")
            continue
        for tool, t in e["tools"].items():
            if not t["archive_has_tool"]:
                lines.append(
                    f"{e['corpus']:24s} {tool:9s} NOT VERIFIABLE -- the "
                    f"archive holds no per-output hashes for this tool on "
                    f"this corpus")
                continue
            rate = ("n/a" if t["match_rate"] is None
                    else f"{100 * t['match_rate']:5.1f}%")
            lines.append(
                f"{e['corpus']:24s} {tool:9s} "
                f"match {t['match']:4d}/{t['compared']:<4d} {rate}  "
                f"(of which both-empty {t['match_both_emitted_nothing']:4d})  "
                f"budget-stopped {t['budget_stopped_count']:3d}  "
                f"cap {t['cap_stopped_count']:3d}  "
                f"mismatch {t['mismatch_count']:3d}")
            if t["mismatch_count"]:
                rerun.append((e["corpus"], tool, t["mismatch_ids"]))
    bad = []
    for e in report["corpora"]:
        for where in ("live_malformed_rows", "archive_malformed_rows"):
            for r in e.get(where) or []:
                bad.append(f"  {e['corpus']} {where.split('_')[0]}: {r}")
    out = ["Phase 2 sample verification",
           "Rule: " + report["rule"], ""] + lines
    if bad:
        out += ["", "Malformed rows skipped (sha256 field is not 64 hex "
                    "digits; a pre-existing defect in the archive CSVs):"]
        out += sorted(set(bad))
    if rerun:
        out += ["", "FULL RE-RUN REQUIRED (mismatch within budget):"]
        for corpus, tool, ids in rerun:
            out.append(f"  {corpus} / {tool}")
            out += [f"    {i}" for i in ids[:20]]
            if len(ids) > 20:
                out.append(f"    ... and {len(ids) - 20} more")
    else:
        out += ["", "No within-budget mismatch: no re-run required."]
    return "\n".join(out)


def self_check():
    """One runnable check of the rule the whole script exists to apply."""
    flags = stop_flags.__wrapped__ if hasattr(stop_flags, "__wrapped__") \
        else stop_flags
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        p = os.path.join(td, "run.json")
        with open(p, "w", encoding="utf-8") as fh:
            json.dump({"config": {"budget_s": 300.0}, "timings": [
                {"scenario": "s", "image": "0.img", "tool": "hilgert",
                 "wall_s": 12.0, "budget_exhausted": False,
                 "memory_cap_exceeded": False},
                {"scenario": "s", "image": "1.img", "tool": "hilgert",
                 "wall_s": 300.4, "budget_exhausted": False,
                 "memory_cap_exceeded": False},
                {"scenario": "s", "image": "2.img", "tool": "hilgert",
                 "wall_s": 299.2, "budget_exhausted": False,
                 "memory_cap_exceeded": False},
                {"scenario": "s", "image": "3.img", "tool": "hilgert",
                 "wall_s": 290.0, "budget_exhausted": False,
                 "memory_cap_exceeded": False},
                {"scenario": "s", "image": "4.img", "tool": "synthpng",
                 "wall_s": 44.0, "budget_exhausted": False,
                 "memory_cap_exceeded": True},
            ]}, fh)
        f = flags([p])
    assert f[("s", "0.img", "hilgert")][0] == "ok"
    # killed just past the budget, and just under it after start-up overhead
    assert f[("s", "1.img", "hilgert")][0] == "budget"
    assert f[("s", "2.img", "hilgert")][0] == "budget"
    # a genuine finish close to, but clear of, the budget is still compared
    assert f[("s", "3.img", "hilgert")][0] == "ok"
    # a cap stop is its own exclusion, not a budget stop
    assert f[("s", "4.img", "synthpng")][0] == "cap"
    assert instance_of("7.img") == "7"
    print("self-check OK: budget stops excluded, near-budget finishes kept, "
          "cap stops separated")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--campaign", default="J:/synthpng/07-campaign")
    ap.add_argument("--archive", default="J:/synthpng")
    ap.add_argument("--json")
    ap.add_argument("--self-check", action="store_true")
    a = ap.parse_args()
    if a.self_check:
        self_check()
        return 0
    rep = verify(a.campaign, a.archive)
    print(render(rep))
    if a.json:
        with open(a.json, "w", encoding="utf-8") as fh:
            json.dump(rep, fh, indent=1)
        print(f"\nwrote {a.json}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
