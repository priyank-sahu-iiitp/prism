"""Phase 5/6 scorer: grade carved outputs against a scenario manifest.

Classification per output (render-hash discipline):
  COMPLETE  byte-identical to a ground-truth file, or pixel-identical
            (RGBA render hash) â€” catches byte-different re-encodes
  PARTIAL   same dimensions as a truth file and >= 1 pixel-exact row
            (graded by scanline recovery rate)
  FP        matches nothing (distinct by content hash)

Metrics: TP = distinct truths with a COMPLETE output; precision =
matched/(matched+FP_distinct); recall = TP/truths; F1.
"""
from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path


def _rows(png_bytes: bytes):
    from PIL import Image
    with Image.open(io.BytesIO(png_bytes)) as im:
        im = im.convert("RGBA")
        raw = im.tobytes()
        w, h = im.size
    rb = w * 4
    return [raw[r * rb:(r + 1) * rb] for r in range(h)], w, h


def score_scenario(manifest_path: Path, outdir: Path) -> dict:
    manifest = json.loads(Path(manifest_path).read_text())
    truths = []
    for f in manifest["files"]:
        src = Path(f["source"]).read_bytes()
        truths.append({
            "id": f["id"], "sha256": f["sha256"],
            "render": f["render"], "src": src,
            "best": None,  # (kind, rate)
        })

    outputs = sorted(Path(outdir).glob("*.png"))
    seen_hashes = set()
    results = []
    fp_distinct = 0
    for out in outputs:
        blob = out.read_bytes()
        h = hashlib.sha256(blob).hexdigest()
        dup = h in seen_hashes
        seen_hashes.add(h)
        kind, match, rate = "FP", None, 0.0
        byte_hit = next((t for t in truths if t["sha256"] == h), None)
        if byte_hit is not None:
            kind, match, rate = "COMPLETE", byte_hit["id"], 1.0
        else:
            try:
                rrows, rw, rh = _rows(blob)
                rhash = hashlib.sha256(b"".join(rrows)).hexdigest()
            except Exception:
                rrows = None
            if rrows is not None:
                for t in truths:
                    tr = t["render"]
                    if (tr["width"], tr["height"]) != (rw, rh):
                        continue
                    if tr["rgba_sha256"] == rhash:
                        kind, match, rate = "COMPLETE", t["id"], 1.0
                        break
                    trows, _, _ = _rows(t["src"])
                    exact = sum(1 for a, c in zip(trows, rrows) if a == c)
                    if exact and exact / rh > rate:
                        kind, match, rate = "PARTIAL", t["id"], exact / rh
        if kind == "FP" and not dup:
            fp_distinct += 1
        if match is not None:
            t = next(t for t in truths if t["id"] == match)
            if t["best"] is None or rate > t["best"][1]:
                t["best"] = (kind, rate)
        results.append({"output": out.name, "kind": kind,
                        "match": match, "rate": round(rate, 4)})

    n_truth = len(truths)
    tp = sum(1 for t in truths if t["best"] and t["best"][0] == "COMPLETE")
    partial = sum(1 for t in truths
                  if t["best"] and t["best"][0] == "PARTIAL")
    matched_outputs = sum(1 for r in results if r["kind"] != "FP")
    precision = (matched_outputs / (matched_outputs + fp_distinct)
                 if matched_outputs + fp_distinct else 1.0)
    recall = tp / n_truth if n_truth else 1.0
    f1 = (2 * precision * recall / (precision + recall)
          if precision + recall else 0.0)
    return {
        "scenario": manifest["scenario"],
        "truths": n_truth, "complete": tp, "partial": partial,
        "partial_rates": {t["id"]: round(t["best"][1], 4) for t in truths
                          if t["best"] and t["best"][0] == "PARTIAL"},
        "fp_distinct": fp_distinct,
        "precision": round(precision, 4), "recall": round(recall, 4),
        "f1": round(f1, 4),
        "outputs": results,
    }
