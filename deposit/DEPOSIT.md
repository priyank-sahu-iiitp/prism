# Held-out evaluation deposit

Bundle assembled 2026-12-12 07:30:03 (UTC), before any corpus in it was carved.
The authoritative date is the one the deposit service records on upload, not this line.

This deposit exists to make the held-out declaration verifiable by
a third party. A git commit date is set by the author and the
repository is private, so neither establishes that the division
between development and held-out data was fixed before the results
were known. The deposit date does.

Repository state: `f0f78e0b02ddbabf53dc359fef7a9025a917e9b6` (f0f78e0)

## What is pinned, and how

### chunk-count controlled

- pinned by: **lockfile**
- generator: `tools/gen_chunkcount_control.py`, commit `2123f515a68c89342e0e8bdb61f6f1433342cd68`
- seed: `42`
- images: 700
- manifest SHA-256: `3fef84c1370282b315ec9c6043e1d456d919daa998eb211e1192642c283b24b4`
- lockfile SHA-256: `8c44c615abb5c68f44590aef03edff68ca34e9bcaa29c909374536a24d473fd9`

The manifest carries a SHA-256 per image, so the manifest hash pins every image in the corpus.

### planted nps-2009

- pinned by: **generator commit and seed**
- generator: `tools/plant_corpus.py`, commit `2f38b6396440c282d5f0014af553ab397c861d0a`
- seed: `20261211`

**No lockfile.** the corpus has not been generated yet, so no lockfile of content hashes exists; the commit and seed reproduce it byte for byte

## Files

- `DATASETS.lock.json` (807 bytes)
- `EXTENSION.lock.json` (132884 bytes)
- `FREEZE-CHECKLIST.md` (23242 bytes)
- `HELD-OUT.md` (4414 bytes)
- `PREREGISTRATION.md` (14574 bytes)
- `TOOLS.lock.json` (807 bytes)
- `chunk-count-controlled-lockfile.json` (633 bytes)
- `chunk-count-controlled-manifest.csv` (115287 bytes)

SHA-256 of every file is in `MANIFEST.sha256`.
