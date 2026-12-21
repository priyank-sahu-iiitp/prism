"""Plant known PNGs into the unallocated space of a real drive image, then
destroy parts of them, keeping exact ground truth.

Base images: the Digital Corpora "NPS Test Disk Images" (nps-2009-canon2,
nps-2009-ntfs1, nps-2009-ubnist1, nps-2009-casper-rw, nps-2009-hfsjtest1).
Those carry the explicit statement that the NPS-created data in them is public
domain and free of any copyright restriction, and that the images are approved
for release to the general public, so a derived corpus is redistributable.
M57-Patents is deliberately NOT supported here: its S3 bucket carries a
docs/License reading "research, education, training only", which the website
never surfaces, and it embeds Microsoft binaries that are not CC0.

What "unallocated" means here is not a guess. The planter reads the volume's
own allocation metadata and writes only into clusters that metadata marks
free, so nothing a live filesystem can reach is touched. FAT12/16/32 is
implemented, because a FAT free-cluster test is exact and small: cluster n is
free iff its FAT entry is 0. NTFS is detected and refused rather than
approximated.

Usage:
    python plant_corpus.py --image nps-2009-canon2.raw --sources <dir> \
        --out planted.raw --truth truth.json --seed 20261211
    python plant_corpus.py --self-check
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import struct
import sys
import zlib

SECTOR = 512

SCENARIOS = (
    "contiguous",            # one run, nothing destroyed: a control
    "2frag_reorder",         # two runs, out of order
    "3frag_reorder",         # three runs, out of order
    "3frag_missing_middle",  # three runs, the middle one overwritten
    "3frag_missing_end",     # three runs, the last one overwritten
)


# --------------------------------------------------------------------------
# volume geometry

class NotFAT(Exception):
    pass


class FATVolume:
    """Just enough FAT to answer 'which clusters are free'."""

    def __init__(self, data: bytearray, part_off: int = 0):
        self.data = data
        self.off = part_off
        bpb = data[part_off:part_off + 512]
        if bpb[510:512] != b"\x55\xaa":
            raise NotFAT("no boot signature at offset %d" % part_off)
        self.bps = struct.unpack_from("<H", bpb, 11)[0]
        self.spc = bpb[13]
        self.reserved = struct.unpack_from("<H", bpb, 14)[0]
        self.nfats = bpb[16]
        self.root_entries = struct.unpack_from("<H", bpb, 17)[0]
        total16 = struct.unpack_from("<H", bpb, 19)[0]
        self.spf16 = struct.unpack_from("<H", bpb, 22)[0]
        total32 = struct.unpack_from("<I", bpb, 32)[0]
        self.spf32 = struct.unpack_from("<I", bpb, 36)[0]
        if self.bps not in (512, 1024, 2048, 4096) or self.spc == 0:
            raise NotFAT("implausible BPB: bps=%d spc=%d" % (self.bps, self.spc))
        self.total_sectors = total16 or total32
        self.spf = self.spf16 or self.spf32
        if not self.total_sectors or not self.spf:
            raise NotFAT("no sector/FAT size")

        root_sectors = (self.root_entries * 32 + self.bps - 1) // self.bps
        self.first_data_sector = self.reserved + self.nfats * self.spf + root_sectors
        data_sectors = self.total_sectors - self.first_data_sector
        self.n_clusters = data_sectors // self.spc
        if self.n_clusters < 1:
            raise NotFAT("no data clusters")
        if self.n_clusters < 4085:
            self.bits = 12
        elif self.n_clusters < 65525:
            self.bits = 16
        else:
            self.bits = 32
        self.cluster_bytes = self.spc * self.bps

    @property
    def fat_offset(self) -> int:
        return self.off + self.reserved * self.bps

    def fat_entry(self, n: int) -> int:
        d, base = self.data, self.fat_offset
        if self.bits == 16:
            return struct.unpack_from("<H", d, base + n * 2)[0]
        if self.bits == 32:
            return struct.unpack_from("<I", d, base + n * 4)[0] & 0x0FFFFFFF
        i = base + (n * 3) // 2
        v = struct.unpack_from("<H", d, i)[0]
        return (v & 0x0FFF) if n % 2 == 0 else (v >> 4)

    def cluster_offset(self, n: int) -> int:
        return self.off + (self.first_data_sector + (n - 2) * self.spc) * self.bps

    def free_clusters(self) -> list[int]:
        """Clusters whose FAT entry is 0. Cluster numbering starts at 2."""
        return [n for n in range(2, self.n_clusters + 2) if self.fat_entry(n) == 0]


def open_volume(data: bytearray) -> FATVolume:
    """Try the image as a bare volume, then as the partitions of an MBR."""
    try:
        return FATVolume(data, 0)
    except NotFAT:
        pass
    if data[510:512] != b"\x55\xaa":
        raise NotFAT("not a bare FAT volume and no MBR signature")
    errs = []
    for i in range(4):
        e = 446 + i * 16
        ptype = data[e + 4]
        start = struct.unpack_from("<I", data, e + 8)[0]
        if ptype == 0 or start == 0:
            continue
        if ptype == 0x07:
            errs.append("partition %d is NTFS (type 0x07); not implemented" % i)
            continue
        try:
            return FATVolume(data, start * SECTOR)
        except NotFAT as ex:
            errs.append("partition %d: %s" % (i, ex))
    raise NotFAT("no FAT volume found. " + "; ".join(errs))


# --------------------------------------------------------------------------
# planting

def contiguous_runs(free: list[int]) -> list[tuple[int, int]]:
    """Free clusters collapsed into (start, count) runs."""
    runs, s, prev = [], None, None
    for c in free:
        if s is None:
            s = prev = c
        elif c == prev + 1:
            prev = c
        else:
            runs.append((s, prev - s + 1))
            s = prev = c
    if s is not None:
        runs.append((s, prev - s + 1))
    return runs


def take(runs: list[tuple[int, int]], n_clusters: int) -> list[int] | None:
    """Claim n_clusters from the run list, preferring a single run. Mutates
    `runs`. Returns the claimed cluster numbers, or None if there is not
    enough room."""
    runs.sort(key=lambda r: -r[1])
    for i, (s, c) in enumerate(runs):
        if c >= n_clusters:
            runs[i] = (s + n_clusters, c - n_clusters)
            if runs[i][1] == 0:
                runs.pop(i)
            return list(range(s, s + n_clusters))
    got = []
    while runs and len(got) < n_clusters:
        s, c = runs.pop(0)
        step = min(c, n_clusters - len(got))
        got.extend(range(s, s + step))
        if c - step:
            runs.append((s + step, c - step))
    return got if len(got) == n_clusters else None


def plant_one(vol, data, runs, png: bytes, scenario: str, rng):
    """Write one PNG into free clusters under `scenario`. Returns a truth
    record, or None if there was no room."""
    cb = vol.cluster_bytes
    k = {"contiguous": 1, "2frag_reorder": 2}.get(scenario, 3)
    if len(png) < k:
        return None            # cannot make k non-empty fragments

    # Split by BYTES, so every fragment is non-empty. Splitting by cluster
    # count instead leaves empty trailing fragments for any file smaller than
    # k clusters, and "destroying" an empty fragment destroys nothing.
    cut = [(len(png) * i) // k for i in range(k)] + [len(png)]
    sizes = [cut[i + 1] - cut[i] for i in range(k)]
    assert all(s > 0 for s in sizes), sizes
    need = [(s + cb - 1) // cb for s in sizes]

    # Allocate each fragment its own cluster run, so fragments are genuinely
    # discontiguous rather than merely reordered within one run.
    groups = []
    for n in need:
        g = take(runs, n)
        if g is None:
            return None
        groups.append(g)

    order = list(range(k))
    if "reorder" in scenario or "missing" in scenario:
        rng.shuffle(order)

    # fragment i of the FILE goes to cluster group order[i]
    placed = []
    for i in range(k):
        group = groups[order[i]]
        chunk = png[cut[i]:cut[i + 1]]
        off = vol.cluster_offset(group[0])
        data[off:off + len(chunk)] = chunk
        placed.append(dict(fragment=i, clusters=[group[0], len(group)],
                           image_offset=off, file_offset=cut[i],
                           length=len(chunk)))
    n_cl = sum(need)

    destroyed = None
    if scenario == "3frag_missing_middle":
        destroyed = placed[1]
    elif scenario == "3frag_missing_end":
        destroyed = placed[-1]
    if destroyed is not None:
        off, ln = destroyed["image_offset"], destroyed["length"]
        data[off:off + ln] = rng.randbytes(ln)   # overwrite, as a reused drive would
        destroyed = dict(destroyed, overwritten=True)

    return dict(scenario=scenario, size=len(png),
                sha256=hashlib.sha256(png).hexdigest(),
                clusters_used=n_cl, cluster_bytes=cb,
                fragments=placed, destroyed=destroyed)


def run(image, sources, out, truth_path, seed, limit=None):
    data = bytearray(open(image, "rb").read())
    base = bytes(data)
    vol = open_volume(data)
    free = vol.free_clusters()
    runs = contiguous_runs(free)
    print("volume: FAT%d  cluster=%d B  clusters=%d  free=%d (%.1f%%)  runs=%d"
          % (vol.bits, vol.cluster_bytes, vol.n_clusters, len(free),
             100.0 * len(free) / vol.n_clusters, len(runs)))

    pngs = sorted(f for f in os.listdir(sources) if f.lower().endswith(".png"))
    if limit:
        pngs = pngs[:limit]
    rng = random.Random(seed)
    recs, skipped = [], []
    for i, fn in enumerate(pngs):
        blob = open(os.path.join(sources, fn), "rb").read()
        scen = SCENARIOS[i % len(SCENARIOS)]
        r = plant_one(vol, data, runs, blob, scen, rng)
        if r is None:
            skipped.append(fn)
            continue
        r["source_png"] = fn
        recs.append(r)

    free_set = set(free)
    truth = dict(base_image=os.path.basename(image),
                 base_sha256=hashlib.sha256(base).hexdigest(),
                 planted_sha256=hashlib.sha256(bytes(data)).hexdigest(),
                 seed=seed, fat_bits=vol.bits,
                 cluster_bytes=vol.cluster_bytes,
                 free_clusters_before=len(free_set),
                 planted=len(recs), skipped=skipped, records=recs)
    open(out, "wb").write(bytes(data))
    json.dump(truth, open(truth_path, "w"), indent=1)
    print("planted %d PNGs (%d skipped for space) -> %s"
          % (len(recs), len(skipped), out))

    # the guarantee that makes the corpus defensible
    verify(base, bytes(data), vol, free_set)
    return truth


def verify(base: bytes, planted: bytes, vol: FATVolume, free_set: set):
    """Nothing outside the free clusters may have changed."""
    cb = vol.cluster_bytes
    changed_alloc = []
    for n in range(2, vol.n_clusters + 2):
        if n in free_set:
            continue
        o = vol.cluster_offset(n)
        if base[o:o + cb] != planted[o:o + cb]:
            changed_alloc.append(n)
            if len(changed_alloc) > 5:
                break
    # metadata areas too
    meta_end = vol.off + vol.first_data_sector * vol.bps
    meta_ok = base[:meta_end] == planted[:meta_end]
    assert not changed_alloc, \
        "allocated clusters were modified: %s" % changed_alloc[:5]
    assert meta_ok, "filesystem metadata was modified"
    print("verified: no allocated cluster and no metadata byte was touched")


# --------------------------------------------------------------------------
# self-check

def make_fat16(n_clusters=4200, spc=4, allocated=()):
    """A minimal but real FAT16 volume, so the planter is testable without
    downloading a 2 GB base image."""
    bps, spf = 512, (n_clusters + 2) * 2 // 512 + 1
    reserved, nfats, root_entries = 1, 2, 512
    root_sectors = (root_entries * 32 + bps - 1) // bps
    first_data = reserved + nfats * spf + root_sectors
    total = first_data + n_clusters * spc

    img = bytearray(total * bps)
    bpb = bytearray(512)
    bpb[0:3] = b"\xeb\x3c\x90"
    bpb[3:11] = b"MSWIN4.1"
    struct.pack_into("<H", bpb, 11, bps)
    bpb[13] = spc
    struct.pack_into("<H", bpb, 14, reserved)
    bpb[16] = nfats
    struct.pack_into("<H", bpb, 17, root_entries)
    struct.pack_into("<H", bpb, 19, total if total < 0x10000 else 0)
    struct.pack_into("<H", bpb, 22, spf)
    if total >= 0x10000:
        struct.pack_into("<I", bpb, 32, total)
    bpb[510:512] = b"\x55\xaa"
    img[0:512] = bpb

    fat = reserved * bps
    struct.pack_into("<H", img, fat, 0xFFF8)
    struct.pack_into("<H", img, fat + 2, 0xFFFF)
    for n in allocated:
        struct.pack_into("<H", img, fat + n * 2, 0xFFFF)
        o = (first_data + (n - 2) * spc) * bps
        img[o:o + spc * bps] = bytes([0xA5]) * (spc * bps)
    return img


def tiny_png(w=8, h=8, tag=0):
    raw = b"".join(b"\x00" + bytes([(tag + x) & 0xFF] * (w * 3)) for _ in range(h)
                   for x in [0])
    def chunk(t, p):
        return (struct.pack(">I", len(p)) + t + p
                + struct.pack(">I", zlib.crc32(t + p) & 0xFFFFFFFF))
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def self_check():
    import tempfile
    d = tempfile.mkdtemp(prefix="plant_sc_")
    allocated = tuple(range(2, 900))
    img = make_fat16(allocated=allocated)
    base_p = os.path.join(d, "base.raw")
    open(base_p, "wb").write(img)

    srcdir = os.path.join(d, "src")
    os.makedirs(srcdir)
    for i in range(10):
        open(os.path.join(srcdir, "t%02d.png" % i), "wb").write(tiny_png(tag=i))

    # geometry is read back correctly
    vol = open_volume(bytearray(img))
    free = set(vol.free_clusters())
    assert vol.bits == 16, vol.bits
    assert free.isdisjoint(allocated), "allocated clusters reported free"
    assert len(free) == vol.n_clusters - len(allocated), \
        (len(free), vol.n_clusters, len(allocated))
    print("ok: FAT16 geometry and free list  (clusters=%d free=%d)"
          % (vol.n_clusters, len(free)))

    out_p = os.path.join(d, "planted.raw")
    truth_p = os.path.join(d, "truth.json")
    truth = run(base_p, srcdir, out_p, truth_p, seed=1234)

    assert truth["planted"] == 10, truth["planted"]
    planted = open(out_p, "rb").read()
    assert len(planted) == len(img), "image size changed"

    # every scenario appeared, and the destroyed fragment really is destroyed
    scens = {r["scenario"] for r in truth["records"]}
    assert scens == set(SCENARIOS), scens
    n_dest = 0
    for r in truth["records"]:
        src = open(os.path.join(srcdir, r["source_png"]), "rb").read()
        if r["destroyed"] is None:
            # every fragment must be byte-exact where it was placed
            for fr in r["fragments"]:
                got = planted[fr["image_offset"]:fr["image_offset"] + fr["length"]]
                want = src[fr["file_offset"]:fr["file_offset"] + fr["length"]]
                assert got == want, "fragment %d of %s not intact" % (
                    fr["fragment"], r["source_png"])
        else:
            n_dest += 1
            fr = r["destroyed"]
            got = planted[fr["image_offset"]:fr["image_offset"] + fr["length"]]
            want = src[fr["file_offset"]:fr["file_offset"] + fr["length"]]
            assert got != want, "destroyed fragment survived in %s" % r["source_png"]
    assert n_dest == 4, n_dest
    print("ok: %d scenarios, %d destroyed fragments, intact fragments verified"
          % (len(scens), n_dest))

    # the signature is findable, which is what a carver needs
    assert planted.count(b"\x89PNG\r\n\x1a\n") >= 10, "signatures missing"
    print("ok: %d PNG signatures present in the planted image"
          % planted.count(b"\x89PNG\r\n\x1a\n"))

    # NTFS must be refused, not approximated
    ntfs = bytearray(1 << 20)
    ntfs[510:512] = b"\x55\xaa"
    ntfs[446 + 4] = 0x07
    struct.pack_into("<I", ntfs, 446 + 8, 128)
    try:
        open_volume(ntfs)
        raise AssertionError("NTFS image was not refused")
    except NotFAT as e:
        assert "NTFS" in str(e), e
        print("ok: NTFS refused with a clear message")

    print("\nself-check PASSED")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--image")
    ap.add_argument("--sources")
    ap.add_argument("--out")
    ap.add_argument("--truth")
    ap.add_argument("--seed", type=int, default=20261211)
    ap.add_argument("--limit", type=int)
    ap.add_argument("--self-check", action="store_true")
    a = ap.parse_args()
    if a.self_check:
        return self_check()
    for need in ("image", "sources", "out", "truth"):
        if not getattr(a, need):
            ap.error("--%s is required" % need)
    run(a.image, a.sources, a.out, a.truth, a.seed, a.limit)


if __name__ == "__main__":
    main()
