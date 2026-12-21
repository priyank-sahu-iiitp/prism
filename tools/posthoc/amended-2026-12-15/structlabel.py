r"""Structural ground-truth label for each accepted restart.

A restart is a bit position in the carver's post-gap payload. The question
this answers is whether that position is a TRUE DEFLATE block header in the
original file's zlib stream.

  correct sync : the restart begins exactly at a true block header
  false sync   : anything else
  unlabelled   : the payload position could not be mapped into the original
                 stream unambiguously -- reported, never guessed

The label never looks at decompressed output, rows, byte agreement or taint,
so a hypothesis about what taint emits can be tested against it without
circularity.

Mapping. The post-gap payload is made of verbatim stream bytes: the carver
strips each IDAT's length, type and CRC before concatenating. So the bytes
at the restart are a substring of the original stream, and the restart's
stream position is found by locating that substring. A match must be unique
to be used; the window grows while a match is ambiguous and shrinks while it
is absent, because a window can straddle the destroyed gap, where the
payload is not contiguous in the original stream.

For false syncs it also records whether the decoder later re-locks onto a
true block boundary, and where.

Run:  python structlabel.py <outdir> [case ...]
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

SCRATCH = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRATCH)
sys.path.insert(0, "J:/synthpng/01-tool/pngcarver")

import blockmap as BM                 # noqa: E402
import suffix_check as SC             # noqa: E402
import taint_eval as TE               # noqa: E402

WIN_START = 256          # first substring length tried
WIN_MAX = 8192           # grown this far while the match is ambiguous
WIN_MIN = 24             # shrunk this far while the match is absent


def locate(payload: bytes, po: int, s: bytes) -> dict:
    """Stream byte offset of payload[po], by unique substring match."""
    n = WIN_START
    tried = []
    while WIN_MIN <= n <= WIN_MAX:
        win = payload[po:po + n]
        if len(win) < n:                      # ran out of payload
            n = len(win)
            if n < WIN_MIN:
                return {"ok": False, "why": "payload tail shorter than %d B"
                                            % WIN_MIN, "tried": tried}
            win = payload[po:po + n]
        hits = []
        start = 0
        while True:
            j = s.find(win, start)
            if j < 0:
                break
            hits.append(j)
            if len(hits) > 1:
                break
            start = j + 1
        tried.append({"n": n, "hits": len(hits)})
        if len(hits) == 1:
            return {"ok": True, "stream_byte": hits[0], "window": n,
                    "tried": tried}
        if len(hits) == 0:
            n //= 2                            # may straddle the gap
        else:
            n *= 2                             # ambiguous, need more context
    return {"ok": False, "why": "no unique match between %d and %d B"
                                % (WIN_MIN, WIN_MAX), "tried": tried}


def contiguity(payload: bytes, po: int, s: bytes, B: int) -> dict:
    """How far the payload stays byte-identical to the stream either side of
    the located point. A long run both ways is what makes the mapping
    trustworthy; a short forward run means the entry sits near a piece
    boundary and the offset arithmetic past it cannot be relied on."""
    fwd = 0
    n = min(len(payload) - po, len(s) - B)
    while fwd < n and payload[po + fwd] == s[B + fwd]:
        fwd += 1
    back = 0
    m = min(po, B)
    while back < m and payload[po - 1 - back] == s[B - 1 - back]:
        back += 1
    return {"forward": fwd, "backward": back,
            "payload_from_start": back >= po,
            "payload_len": len(payload)}


def locate_across(payload: bytes, po: int, srcdir: Path, anchored: Path):
    """Search every source file in the corpus for the restart's bytes.

    A restart whose bytes live in a different file than the one the carver
    was rebuilding is a false sync on the clearest possible evidence: the
    decoder is reading another file's DEFLATE data, so the entry cannot be a
    true block header of the target stream. Reported, with which file, so the
    finding stands on content rather than on a threshold.
    """
    win = payload[po:po + WIN_START]
    if len(win) < WIN_MIN:
        return None
    out = []
    for q in sorted(srcdir.glob("*.png")):
        if q.resolve() == anchored.resolve():
            continue
        try:
            t = BM.stream(q)
        except Exception:                                    # noqa: BLE001
            continue
        j = t.find(win)
        if j < 0:
            continue
        unique = t.find(win, j + 1) < 0
        entry = {"file": q.name, "stream_byte": j, "unique": unique,
                 "stream_len": len(t)}
        try:
            hb = {b["bit"] for b in BM.block_headers(t)}
            entry["at_true_header_of_that_file"] = (j * 8) in hb
        except Exception:                                    # noqa: BLE001
            entry["at_true_header_of_that_file"] = None
        out.append(entry)
        if len(out) >= 4:
            break
    return out or None


def label_case(idx: int) -> dict:
    rec = SC.load_records()[idx]
    out = {"case": idx, "corpus": rec["corpus"], "image": rec["image"],
           "payload_offset": rec["mr"]["payload_offset"],
           "bit_offset": rec["mr"]["bit_offset"]}
    t0 = time.time()

    cap = TE.capture_payload(rec)
    if "hit" not in cap:
        out.update(status="no-shortcut",
                   shortcut_error=cap.get("shortcut_error"),
                   shortcut_miss=cap.get("shortcut_miss", False),
                   seconds=round(time.time() - t0, 1))
        return out

    payload = cap["payload"]
    po, bit = cap["entry"]
    out.update(swept=bool(cap.get("swept")), entry_payload_offset=po,
               entry_bit_offset=bit, payload_len=len(payload))

    src = SC.source_png_for(Path(rec["image"]), rec["png_start"])
    s = BM.stream(src)
    out["source"] = src.name
    out["stream_len"] = len(s)
    try:
        truth = BM.block_headers(s)
    except Exception as e:                                   # noqa: BLE001
        out.update(status="unlabelled", why="source stream will not walk: %r" % e,
                   seconds=round(time.time() - t0, 1))
        return out
    header_bits = {b["bit"] for b in truth}
    out["true_blocks"] = len(truth)
    out["true_header_bits"] = sorted(header_bits)[:64]

    loc = locate(payload, po, s)
    out["locate"] = loc
    if not loc["ok"]:
        # Not found in the target stream. Before calling it unlabelled, see
        # whether the bytes belong to another file in the corpus, which
        # settles the label on content rather than leaving it open.
        other = locate_across(payload, po, src.parent, src)
        out["other_sources"] = other
        if other and any(o["unique"] for o in other):
            out.update(status="ok", structural_correct=False,
                       cross_file=True,
                       why="restart bytes belong to %s, not to the file being "
                           "rebuilt" % other[0]["file"],
                       seconds=round(time.time() - t0, 1))
            return out
        out.update(status="unlabelled", why=loc["why"],
                   seconds=round(time.time() - t0, 1))
        return out

    B = loc["stream_byte"]
    out["contiguity"] = contiguity(payload, po, s, B)
    entry_bit = B * 8 + bit
    out.update(stream_byte=B, entry_stream_bit=entry_bit,
               payload_to_stream_bit_delta=entry_bit - (po * 8 + bit))
    correct = entry_bit in header_bits
    out["structural_correct"] = correct
    nearest = min(header_bits, key=lambda h: abs(h - entry_bit))
    out["nearest_true_header_bit"] = nearest
    out["bits_from_nearest_header"] = entry_bit - nearest
    out["status"] = "ok"

    # where does the decoder sit relative to the true block grid afterwards?
    delta = out["payload_to_stream_bit_delta"]
    w = BM.walk_from(payload, po * 8 + bit,
                     max_out=cap.get("expected_total"))
    out["decoded_blocks"] = len(w["headers"])
    out["decode_stop"] = w["stop"]
    out["decoded_out"] = w["produced"]
    relock = None
    for h in w["headers"]:
        sb = h["bit"] + delta
        if sb in header_bits:
            relock = {"payload_bit": h["bit"], "stream_bit": sb,
                      "out_before": h["out_before"], "btype": h["btype"]}
            break
    out["relock"] = relock
    out["relocks"] = sum(1 for h in w["headers"]
                         if (h["bit"] + delta) in header_bits)
    if os.environ.get("LEMMA") == "1":
        out["lemma"] = zero_value_lemma(cap)
    out["seconds"] = round(time.time() - t0, 1)
    return out


def zero_value_lemma(cap) -> dict:
    """Taint originates only in the synthetic zero window and matches only
    copy, so every tainted byte must hold the value 0. Checked over the
    whole decompressed tail, not just up to the first clean point, so
    stop_when_clean is off here.
    """
    import pngcarver.taint as T
    try:
        tr = T.inflate_tainted(cap["shifted"], cap["entry"][0],
                               max_out=cap.get("expected_total"),
                               stop_when_clean=False)
    except Exception as e:                                   # noqa: BLE001
        return {"ok": None, "why": repr(e)}
    # out[i] * taint[i] is nonzero exactly at a violation, and max() over
    # map() runs in C, so the common no-violation case costs one pass.
    import operator
    worst = max(map(operator.mul, tr.out, tr.taint), default=0)
    tainted = sum(tr.taint)
    violations = []
    if worst:
        for i, t in enumerate(tr.taint):
            if t and tr.out[i] != 0:
                violations.append({"pos": i, "value": tr.out[i]})
                if len(violations) >= 16:
                    break
    return {"ok": not violations, "out_len": len(tr.out),
            "tainted_bytes": tainted, "violations": len(violations),
            "first_violations": violations,
            "clear_at": tr.clear_at, "complete": tr.complete}


def main():
    outdir = Path(sys.argv[1])
    outdir.mkdir(parents=True, exist_ok=True)
    cases = [int(a) for a in sys.argv[2:]] or list(range(len(SC.load_records())))
    for idx in cases:
        p = outdir / ("struct_%03d.json" % idx)
        if p.exists():
            continue
        try:
            r = label_case(idx)
        except Exception as e:                               # noqa: BLE001
            r = {"case": idx, "status": "crash", "error": repr(e)}
        p.write_text(json.dumps(r, indent=1), encoding="utf-8")
        print("case %2d  %-11s correct=%-5s nearest%+d bits  relock=%s  %ss"
              % (idx, r.get("status"), r.get("structural_correct"),
                 r.get("bits_from_nearest_header", 0),
                 bool(r.get("relock")), r.get("seconds")), flush=True)


if __name__ == "__main__":
    main()
