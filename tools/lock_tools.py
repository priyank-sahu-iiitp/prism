"""Record the versions of external tools the evaluation depends on.

Separate from DATASETS.lock.json, which is a pure content-hash map for data.
This file pins *programs*, which have versions rather than hashes.

Versions are queried, never typed, so the lockfile cannot drift from what is
installed. A tool that is not installed is recorded as absent rather than
omitted, so a reader can tell "not needed yet" from "forgotten".

Usage:
    python lock_tools.py                 # show what is installed
    python lock_tools.py --write         # update TOOLS.lock.json
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
LOCK = os.path.join(os.path.dirname(HERE), "TOOLS.lock.json")

# name -> (executable, version arguments, why it is needed)
TOOLS = {
    "libewf": ("ewfexport", ["-V"],
               "converts the M57-Patents USB images from E01 to the raw "
               "image the planter parses; required only if M57 is used as a "
               "source for the planted corpus"),
    "python": (sys.executable, ["--version"],
               "runs the carver and every generator"),
    "git": ("git", ["--version"],
            "pins the repository state recorded in each deposit"),
}


def probe(exe: str, args: list[str]) -> dict:
    path = shutil.which(exe) if not os.path.isabs(exe) else exe
    if not path:
        return {"present": False, "version": None,
                "note": "not installed on this machine"}
    try:
        r = subprocess.run([path] + args, capture_output=True, text=True,
                           timeout=30)
        text = (r.stdout or "") + (r.stderr or "")
        first = next((ln.strip() for ln in text.splitlines() if ln.strip()),
                     "")
        # Only the basename is recorded. This file is deposited publicly and
        # an absolute path would publish the operator's home directory and
        # account name, which pins nothing: the version string is what makes
        # a run reproducible.
        return {"present": True, "version": first,
                "resolved": os.path.basename(path)}
    except Exception as e:                                   # noqa: BLE001
        return {"present": True, "version": None,
                "note": "found but would not report a version: %r" % (e,)}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true")
    a = ap.parse_args(argv)

    out = {"recorded": datetime.datetime.now(
        datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "tools": {}}
    missing = []
    for name, (exe, args, why) in sorted(TOOLS.items()):
        info = probe(exe, args)
        info["why"] = why
        # basename only, for the same reason as "resolved" above
        info["executable"] = os.path.basename(exe)
        out["tools"][name] = info
        state = info.get("version") or info.get("note")
        print("%-8s %-8s %s" % (name, "ok" if info["present"] else "ABSENT",
                                state))
        if not info["present"]:
            missing.append(name)

    if a.write:
        with open(LOCK, "w", encoding="utf-8") as f:
            json.dump(out, f, indent=2)
            f.write("\n")
        print("\nwrote %s" % LOCK)
    if missing:
        print("\nabsent: %s" % ", ".join(missing))
        print("Recorded as absent, not omitted. Re-run with --write after "
              "installing, so the lockfile carries the version actually used.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
