"""Assemble the held-out evaluation deposit, for Zenodo or OSF.

Why this exists: a git commit date is set by the author and this repository is
private, so a reviewer can verify neither. A third-party deposit made before
the campaign is what makes the held-out declaration checkable. The deposit
therefore has to go out BEFORE any corpus is carved, and it has to pin the
corpora by content, not by promise.

What goes in:

  HELD-OUT.md          the declaration itself
  FREEZE-CHECKLIST.md  what must be true before the campaign
  DEPOSIT.md           written here: what each file is, and what is absent
  lockfiles            one per corpus that exists, with content hashes
  MANIFEST.sha256      SHA-256 of every file in the deposit

A corpus whose lockfile does not exist yet is pinned instead by the generator's
git commit and its seed, which together reproduce it byte for byte. That
substitution is stated in DEPOSIT.md rather than left implicit, because a
reader must be able to tell a pinned corpus from a reproducible recipe.

Usage:
    python make_deposit.py --outdir deposit [--chunkcount DIR] [--planted DIR]
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, HERE)


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def git(*args: str) -> str | None:
    try:
        r = subprocess.run(["git"] + list(args), cwd=REPO, text=True,
                           capture_output=True, timeout=30)
        return r.stdout.strip() or None
    except Exception:                                        # noqa: BLE001
        return None


def tree_dirty(exclude_dir: str | None = None) -> list[str]:
    """Paths with uncommitted changes, ignoring one output directory.

    The deposit bundle is itself tracked, so writing it dirties the tree. The
    question this answers is whether the *code being described* is clean, and
    the artefact being generated is not part of that.
    """
    out = git("status", "--porcelain") or ""
    rel = None
    if exclude_dir:
        try:
            rel = os.path.relpath(os.path.abspath(exclude_dir),
                                  REPO).replace(os.sep, "/")
        except ValueError:
            rel = None
    paths = []
    for line in out.splitlines():
        # porcelain is "XY <path>", but the caller strips stdout, so the
        # first line can arrive without its leading status space. Splitting
        # on whitespace is therefore safer than a fixed offset.
        bits = line.strip().split(None, 1)
        if len(bits) < 2:
            continue
        q = bits[1].strip()
        if " -> " in q:                       # rename: take the new path
            q = q.split(" -> ", 1)[1]
        q = q.strip('"')
        if not q:
            continue
        if rel and (q == rel or q.startswith(rel + "/")):
            continue
        paths.append(q)
    return paths


def file_commit(relpath: str) -> str | None:
    return git("log", "-1", "--format=%H", "--", relpath)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--outdir", default=os.path.join(REPO, "deposit"))
    ap.add_argument("--chunkcount", default=None,
                    help="directory of the chunk-count controlled corpus")
    ap.add_argument("--planted", default=None,
                    help="directory of the planted nps-2009 corpus")
    ap.add_argument("--struct", default=None,
                    help="directory of structural sync labels; required "
                         "with --taint, since the pre-registration's sync "
                         "definition is structural")
    ap.add_argument("--taint", default=None,
                    help="taint records, for the pre-registration's "
                         "development-case list")
    a = ap.parse_args(argv)

    out = a.outdir
    os.makedirs(out, exist_ok=True)

    included: list[tuple[str, str]] = []     # (name in deposit, source path)
    # The pre-registration is generated into the bundle, not copied, so it
    # always describes the tree being deposited.
    if a.taint:
        import make_prereg
        prereg = os.path.join(out, "PREREGISTRATION.md")
        if not a.struct:
            raise SystemExit("--taint needs --struct: the pre-registration "
                             "defines a correct sync structurally and must "
                             "not fall back to an output-derived label")
        if make_prereg.main(["--taint", a.taint, "--struct", a.struct,
                             "--out", prereg]) != 0:
            return 1
        included.append(("PREREGISTRATION.md", prereg))
    for name in ("HELD-OUT.md", "FREEZE-CHECKLIST.md"):
        src = os.path.join(REPO, name)
        if not os.path.exists(src):
            print("missing, cannot deposit without it: %s" % name)
            return 1
        included.append((name, src))

    corpora = []

    def add_corpus(label: str, directory: str | None, generator: str,
                   seed: str) -> None:
        """A corpus is pinned by its lockfile if one exists, otherwise by the
        generator commit and seed that reproduce it."""
        entry = {"corpus": label, "generator": generator,
                 "generator_commit": file_commit("tools/" + generator),
                 "seed": seed}
        lock = os.path.join(directory, "lockfile.json") if directory else None
        if lock and os.path.exists(lock):
            prefix = label.replace(" ", "-").lower()
            for fn in ("lockfile.json", "manifest.csv"):
                p = os.path.join(directory, fn)
                if os.path.exists(p):
                    included.append(("%s-%s" % (prefix, fn), p))
            with open(lock, encoding="utf-8") as f:
                d = json.load(f)
            entry.update(pinned_by="lockfile",
                         images=d.get("images"),
                         manifest_sha256=d.get("manifest_sha256"),
                         lockfile_sha256=sha256_file(lock))
        else:
            entry.update(pinned_by="generator commit and seed",
                         reason="the corpus has not been generated yet, so no "
                                "lockfile of content hashes exists; the "
                                "commit and seed reproduce it byte for byte")
        corpora.append(entry)

    add_corpus("chunk-count controlled", a.chunkcount,
               "gen_chunkcount_control.py", "42")
    add_corpus("planted nps-2009", a.planted, "plant_corpus.py", "20261211")

    # dataset lockfiles already in the repository
    for name in ("DATASETS.lock.json", "EXTENSION.lock.json",
                 "TOOLS.lock.json"):
        p = os.path.join(REPO, name)
        if os.path.exists(p):
            included.append((name, p))

    for name, src in included:
        dst = os.path.join(out, name)
        # the pre-registration is generated straight into the bundle, so it
        # is already where it belongs and must not be copied onto itself
        if os.path.abspath(src) == os.path.abspath(dst):
            continue
        shutil.copy2(src, dst)

    head = git("rev-parse", "HEAD")
    # --dirty would fire on the bundle's own files, which are written by
    # this tool; cleanliness of the code is judged by tree_dirty(out) below
    desc = git("describe", "--tags", "--always")
    now = datetime.datetime.now(datetime.timezone.utc)

    _unclean = tree_dirty(out)
    dirty = bool(_unclean)
    if dirty:
        desc = "%s-dirty" % desc
    lines = [
        "# Held-out evaluation deposit\n\n",
        "Bundle assembled %s (UTC), before any corpus in it was carved.\n"
        % now.strftime("%Y-%m-%d %H:%M:%S"),
        "The authoritative date is the one the deposit service records on "
        "upload, not this line.\n\n",
    ]
    if dirty:
        lines.append(
            "> **WARNING: the working tree was dirty when this bundle was "
            "assembled.** The generator commits cited below may not be the "
            "code that produced the corpora. Commit first, then reassemble.\n\n")
    lines += [
        "This deposit exists to make the held-out declaration verifiable by\n",
        "a third party. A git commit date is set by the author and the\n",
        "repository is private, so neither establishes that the division\n",
        "between development and held-out data was fixed before the results\n",
        "were known. The deposit date does.\n\n",
        "Repository state: `%s` (%s)\n\n" % (head, desc),
        "## What is pinned, and how\n\n",
    ]
    for c in corpora:
        lines.append("### %s\n\n" % c["corpus"])
        lines.append("- pinned by: **%s**\n" % c["pinned_by"])
        lines.append("- generator: `tools/%s`, commit `%s`\n"
                     % (c["generator"], c["generator_commit"]))
        lines.append("- seed: `%s`\n" % c["seed"])
        if c["pinned_by"] == "lockfile":
            lines.append("- images: %s\n" % c.get("images"))
            lines.append("- manifest SHA-256: `%s`\n"
                         % c.get("manifest_sha256"))
            lines.append("- lockfile SHA-256: `%s`\n"
                         % c.get("lockfile_sha256"))
            lines.append("\nThe manifest carries a SHA-256 per image, so the "
                         "manifest hash pins every image in the corpus.\n\n")
        else:
            lines.append("\n**No lockfile.** %s\n\n" % c["reason"])
    lines.append("## Files\n\n")
    manifest = []
    for name, _ in sorted(included):
        p = os.path.join(out, name)
        manifest.append((name, sha256_file(p), os.path.getsize(p)))
        lines.append("- `%s` (%d bytes)\n" % (name, os.path.getsize(p)))
    lines.append("\nSHA-256 of every file is in `MANIFEST.sha256`.\n")

    with open(os.path.join(out, "DEPOSIT.md"), "w", encoding="utf-8") as f:
        f.writelines(lines)

    # newline="\n" on purpose: this file exists so a reviewer can run
    # `sha256sum -c MANIFEST.sha256`, and CRLF leaves a stray carriage
    # return on every filename, which makes that command fail on all of them
    with open(os.path.join(out, "MANIFEST.sha256"), "w",
              encoding="utf-8", newline="\n") as f:
        for name, digest, _ in manifest:
            f.write("%s  %s\n" % (digest, name))

    print("deposit assembled in %s" % out)
    for name, digest, size in manifest:
        print("  %-44s %9d  %s" % (name, size, digest[:16]))
    print("\nfiles: %d" % (len(manifest) + 2))
    for c in corpora:
        print("  %-26s pinned by %s" % (c["corpus"], c["pinned_by"]))
    print("\nNot uploaded: this tool only assembles the bundle. Depositing it "
          "needs a Zenodo or OSF account.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
