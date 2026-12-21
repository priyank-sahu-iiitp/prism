r"""Suffix-match check on the 53 accepted restarts.

Question the carver cannot ask: for each accepted restart, were the raw
decompressed bytes it produced (BEFORE unfiltering) the true suffix of the
source file's decompressed stream?

  match   -> the restart point was correct; the pixel errors downstream come
             from zero-window contamination and filter propagation
  no match -> the restart was a false sync

The carved PNG cannot answer this: attempt_miss_recovery() defilters with a
synthetic previous row and re-encodes, so the original filter bytes are gone
from the output. The restart is therefore replayed. Replay fidelity is checked
against the recorded payload_offset / bit_offset / rows_head / rows_tail /
first_tail_row -- a case that does not reproduce is reported, never silently
scored.

No carving campaign: each image is replayed once with its own recorded
parameters, and the bit-brute sweep is short-circuited to the offset already
on record rather than re-searched.
"""
from __future__ import annotations

import json
import os
import struct
import sys
import time
import zlib
from pathlib import Path

ARCHIVE = Path(r"J:\synthpng")
FIRING = __import__("pathlib").Path(r"I:/synthpng-outputs-550/struct39/firing")

# The chunk-count control corpus builds its images from the Hilgert dataset's
# source pool (run_campaign.ps1 passes it as --source-dir) and so has no
# png-source-files directory of its own. Where the corpus-local lookup finds
# nothing, fall back to that pool.
SRCPOOL = (ARCHIVE / "02-datasets" / "Hilgert_Dataset" /
           "png-source-files" / "png-source-files")
TOOL = ARCHIVE / "01-tool" / "pngcarver"

# the records were written when the project lived on C:; it is on J: now
OLD_ROOT = r"C:\synthpng-release"


def remap(p: str) -> Path:
    s = str(p)
    if s.upper().startswith(OLD_ROOT.upper()):
        s = str(ARCHIVE) + s[len(OLD_ROOT):]
    return Path(s)


def load_records():
    """Every miss_recovery that actually placed rows, i.e. the accepted ones."""
    out = []
    for jf in sorted(FIRING.glob("ref/*.json")) + sorted(FIRING.glob("real/*.json")):
        d = json.loads(jf.read_text())
        for fi in d.get("files", []):
            mr = fi.get("miss_recovery")
            # AMENDED 15 Dec 2026: a restart is accepted when it entered the
            # stream, whether or not the emission rule let any row out. The
            # original filter was rows_tail > 0, which silently dropped every
            # restart whose rows were all withheld.
            if mr and mr.get("bit_offset") is not None:
                out.append({
                    "json": str(jf),
                    "corpus": "ref" if jf.parent.name == "ref" else "real",
                    "image": str(remap(d["image"])),
                    "blocksize": d.get("blocksize", 512),
                    "validator": d.get("validator", "stream"),
                    "rounds": d.get("rounds", 3),
                    "max_runs": d.get("max_runs", 4),
                    "png_start": fi.get("png_start"),
                    "mr": mr,
                })
    return out


# ---------------------------------------------------------------- ground truth
def gt_json_for(image: Path) -> Path:
    """.../scenarios/scenarios/<scen>/<n>.img -> .../ground-truth/ground-truth/<scen>/<n>.img.json"""
    scen, name = image.parent.name, image.name
    root = image
    while root.name != "scenarios" or root.parent.name != "scenarios":
        root = root.parent
        if root == root.parent:
            raise RuntimeError(f"no scenarios/scenarios above {image}")
    base = root.parent.parent                      # the corpus directory
    return base / "ground-truth" / "ground-truth" / scen / (name + ".json")


def source_png_for(image: Path, png_start: int) -> Path:
    gt = json.loads(gt_json_for(image).read_text())
    best, bestd = None, None
    for f in gt["files"]:
        for fr in f["fragments"]:
            d = abs(int(fr["start_byte"]) - int(png_start))
            if bestd is None or d < bestd:
                best, bestd = f["name"], d
    rel = best.split("/")[-1]
    root = image
    while root.name != "scenarios" or root.parent.name != "scenarios":
        root = root.parent
    base = root.parent.parent
    local = base / "png-source-files" / "png-source-files" / rel
    if local.exists():
        return local
    pooled = SRCPOOL / rel
    if pooled.exists():
        return pooled
    raise FileNotFoundError(
        "source PNG %s found neither at %s nor in the shared pool %s"
        % (rel, local, SRCPOOL))


def true_raw_stream(png: Path):
    """Decompress the source file's whole IDAT stream: filter bytes included,
    nothing unfiltered. Also return the row stride."""
    b = png.read_bytes()
    assert b[:8] == b"\x89PNG\r\n\x1a\n", f"not a PNG: {png}"
    i, idat, ihdr = 8, [], None
    while i + 8 <= len(b):
        (ln,) = struct.unpack(">I", b[i:i + 4])
        t = b[i + 4:i + 8]
        if t == b"IHDR":
            ihdr = struct.unpack(">IIBBBBB", b[i + 8:i + 8 + 13])
        elif t == b"IDAT":
            idat.append(b[i + 8:i + 8 + ln])
        elif t == b"IEND":
            break
        i += 12 + ln
    w, h, depth, ctype = ihdr[0], ihdr[1], ihdr[2], ihdr[3]
    chan = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[ctype]
    stride = (w * chan * depth + 7) // 8 + 1
    return zlib.decompress(b"".join(idat)), stride, h, ihdr[6]


# ------------------------------------------------------------------- the replay
def replay(rec):
    """Re-run the carver on one image, capturing the Resync the restart used."""
    sys.path.insert(0, str(TOOL))
    from pngcarver import carve as carve_mod
    from pngcarver import resync as resync_mod

    want_off = rec["mr"]["payload_offset"]
    want_bit = rec["mr"]["bit_offset"]
    captured = {}

    real_bb = resync_mod.bit_brute_resync
    real_sb = resync_mod.find_stored_resync

    def fast_bb(payload, search_from, *, expected_total, stride, **kw):
        # the offset is already on record: try it directly before sweeping
        try:
            sh = resync_mod.shift_bits(payload, want_bit)
            hit = resync_mod._try_entry(sh, want_off, expected_total=expected_total,
                                        stride=stride, min_rows=kw.get("min_rows", 1))
            if hit is not None:
                r = resync_mod.Resync(want_off, want_bit, "bit-brute", hit[0], hit[1])
                captured["hit"] = r
                captured["shortcut"] = True
                return r
        except Exception as e:
            captured["shortcut_error"] = repr(e)
        r = real_bb(payload, search_from, expected_total=expected_total,
                    stride=stride, **kw)
        captured["hit"] = r
        captured["shortcut"] = False
        return r

    def wrap_sb(payload, search_from, *, expected_total, stride, **kw):
        r = real_sb(payload, search_from, expected_total=expected_total,
                    stride=stride, **kw)
        if r is not None:
            captured["hit"] = r
            captured["shortcut"] = False
        return r

    resync_mod.bit_brute_resync = fast_bb
    resync_mod.find_stored_resync = wrap_sb
    try:
        carve_mod.carve_image(
            rec["image"], None, blocksize=rec["blocksize"],
            validator_name=rec["validator"], rounds=rec["rounds"],
            max_runs=rec["max_runs"], miss_recovery=True,
        )
    finally:
        resync_mod.bit_brute_resync = real_bb
        resync_mod.find_stored_resync = real_sb
    return captured.get("hit"), captured


def compare(tail_raw: bytes, true_raw: bytes, start_pos: int):
    """Three readings of the same comparison."""
    n = len(tail_raw)
    res = {"tail_len": n, "true_len": len(true_raw), "start_pos": start_pos}

    # (a) placed where the carver placed it
    at = true_raw[start_pos:start_pos + n]
    res["match_at_placement"] = (at == tail_raw)

    # (b) the suffix of the true stream of the same length
    suf = true_raw[len(true_raw) - n:] if n <= len(true_raw) else b""
    res["match_true_suffix"] = bool(suf) and (suf == tail_raw)

    # (c) convergence: the longest common suffix. A correct restart point whose
    #     early output was contaminated by the zero window shows a long common
    #     suffix with a short dirty prefix; a false sync shows almost none.
    cmp_to = at if len(at) == n else suf
    k = 0
    while k < n and k < len(cmp_to) and tail_raw[n - 1 - k] == cmp_to[len(cmp_to) - 1 - k]:
        k += 1
    res["common_suffix_bytes"] = k
    res["common_suffix_frac"] = (k / n) if n else 0.0
    res["dirty_prefix_bytes"] = n - k
    return res


def run_one(rec):
    t0 = time.perf_counter()
    out = {"corpus": rec["corpus"], "image": rec["image"],
           "png_start": rec["png_start"], "mr": rec["mr"]}
    try:
        src = source_png_for(Path(rec["image"]), rec["png_start"])
        out["source_png"] = str(src)
        true_raw, stride, height, interlace = true_raw_stream(src)
        out["stride"], out["height"], out["interlace"] = stride, height, interlace

        hit, cap = replay(rec)
        out["shortcut"] = cap.get("shortcut")
        if hit is None:
            out["status"] = "replay_no_hit"
            return out

        skip = -hit.start_pos % stride
        tail_raw = hit.tail_out[skip:]
        first_tail_row = (hit.start_pos + skip) // stride
        rows_tail = len(tail_raw) // stride

        # fidelity: the replay must reproduce what was recorded
        mr = rec["mr"]
        out["fidelity"] = {
            "payload_offset": (hit.payload_offset, mr["payload_offset"]),
            "bit_offset": (hit.bit_offset, mr["bit_offset"]),
            "first_tail_row": (first_tail_row, mr["first_tail_row"]),
            "rows_tail": (rows_tail, mr["rows_tail"]),
        }
        out["faithful"] = all(a == b for a, b in out["fidelity"].values())

        out.update(compare(tail_raw, true_raw, hit.start_pos + skip))
        out["status"] = "ok"
    except Exception as e:
        out["status"] = "error"
        out["error"] = f"{type(e).__name__}: {e}"
    out["seconds"] = round(time.perf_counter() - t0, 2)
    return out


def main():
    which = sys.argv[1] if len(sys.argv) > 1 else "all"
    outdir = Path(sys.argv[2]) if len(sys.argv) > 2 else Path(".")
    outdir.mkdir(parents=True, exist_ok=True)
    recs = load_records()
    if which != "all":
        recs = [recs[int(which)]]
    for i, rec in enumerate(recs):
        idx = int(which) if which != "all" else i
        res = run_one(rec)
        (outdir / f"case_{idx:03d}.json").write_text(json.dumps(res, indent=1))
        print(f"[{idx:3d}] {res['status']:14} faithful={res.get('faithful')} "
              f"suffix={res.get('common_suffix_frac', 0):.3f} "
              f"{res.get('seconds')}s", flush=True)


if __name__ == "__main__":
    main()
