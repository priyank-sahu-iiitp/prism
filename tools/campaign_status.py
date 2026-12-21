"""Campaign progress, readable from any terminal with VS Code closed.

Reads the checkpoint JSON each shard rewrites after every scenario, so it
needs nothing running and holds no locks. Says what is done, what is still
going, and whether anything is blocked.

Usage:
  py tools/campaign_status.py [campaign-dir]          default J:\\synthpng\\07-campaign
  py tools/campaign_status.py --self-check
"""
from __future__ import annotations

import glob
import json
import os
import sys
import time

DEFAULT = r"J:\synthpng\07-campaign"


def read_shards(corpus_dir):
    """(images, crashes, budget stops, memcap stops, pauses, newest mtime)."""
    n = crash = bstop = mstop = pause = 0
    newest = 0.0
    found = False
    # The real corpus is driven by its own tool and writes
    # real_corpus.json, not a sharded checkpoint. Globbing only
    # "*shard*" reported 471 finished images with no failures as "no
    # checkpoint yet", which hides completed work and makes it look as
    # though the corpus never ran.
    files = (glob.glob(os.path.join(corpus_dir, "*shard*.json"))
             + glob.glob(os.path.join(corpus_dir, "real_corpus.json")))
    for f in sorted(files):
        try:
            d = json.load(open(f, encoding="utf-8"))
        except Exception:
            # A checkpoint caught mid-write is normal, not an error: it is
            # rewritten after every scenario. Counting it as missing would
            # make progress appear to go backwards.
            continue
        found = True
        newest = max(newest, os.path.getmtime(f))
        crash += d.get("crash_count") or 0
        pause += d.get("mem_pause_count") or 0
        for v in (d.get("totals") or {}).values():
            if not isinstance(v, dict):
                continue
            n += v.get("n") or 0
            bstop += v.get("budget_stop") or 0
            mstop += v.get("memcap_stop") or 0
    return n, crash, bstop, mstop, pause, newest, found


def main() -> int:
    if "--self-check" in sys.argv:
        return _self_check()
    root = sys.argv[1] if len(sys.argv) > 1 else DEFAULT
    if not os.path.isdir(root):
        print("no campaign directory at %s" % root)
        return 1
    now = time.time()
    total = blocked = 0
    print("%-24s %7s %7s %7s %7s %7s  %s"
          % ("corpus", "images", "crash", "budget", "memcap", "pause",
             "last write"))
    print("-" * 86)
    for phase in sorted(glob.glob(os.path.join(root, "phase*"))):
        print("[%s]" % os.path.basename(phase))
        for d in sorted(glob.glob(os.path.join(phase, "*"))):
            if not os.path.isdir(d):
                continue
            n, crash, bstop, mstop, pause, newest, found = read_shards(d)
            if not found:
                print("%-24s %7s  (no checkpoint yet)"
                      % (os.path.basename(d), "-"))
                continue
            age = now - newest
            when = ("%.0f s ago" % age if age < 120 else
                    "%.0f min ago" % (age / 60))
            flag = "  <-- BLOCKED" if crash else ""
            print("%-24s %7d %7d %7d %7d %7d  %s%s"
                  % (os.path.basename(d), n, crash, bstop, mstop, pause,
                     when, flag))
            total += n
            blocked += crash
    print("-" * 86)
    print("%d images carved" % total)
    log = os.path.join(root, "phase1", "campaign.log")
    if os.path.exists(log):
        tail = open(log, encoding="utf-8", errors="replace").read().splitlines()
        for line in tail[-3:]:
            print("  %s" % line)
    if blocked:
        print("\n%d crash(es) recorded. The checklist blocks the results until "
              "each is explained and fixed; no table may be built from this "
              "run yet." % blocked)
        return 3
    return 0


def _self_check() -> int:
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        d = os.path.join(td, "phase1", "reference")
        os.makedirs(d)
        json.dump({"crash_count": 0, "mem_pause_count": 2,
                   "totals": {"synthpng": {"n": 40, "budget_stop": 3,
                                           "memcap_stop": 1}}},
                  open(os.path.join(d, "hilgert_full_shard0.json"), "w"))
        json.dump({"crash_count": 1, "mem_pause_count": 0,
                   "totals": {"synthpng": {"n": 10, "budget_stop": 0,
                                           "memcap_stop": 0}}},
                  open(os.path.join(d, "hilgert_full_shard1.json"), "w"))
        # a checkpoint caught mid-write must not break the read
        open(os.path.join(d, "hilgert_full_shard2.json"), "w").write('{"to')
        n, crash, bstop, mstop, pause, _, found = read_shards(d)
        assert found, "shards not found"
        assert (n, crash, bstop, mstop, pause) == (50, 1, 3, 1, 2), \
            (n, crash, bstop, mstop, pause)
        # an empty directory reports no checkpoint rather than zero progress
        empty = os.path.join(td, "phase1", "extension")
        os.makedirs(empty)
        assert read_shards(empty)[6] is False
    print("campaign_status self-check OK (shard totals, torn checkpoint "
          "tolerated, empty corpus distinguished from zero)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
