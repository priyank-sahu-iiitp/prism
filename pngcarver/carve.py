"""Orchestrator: per-signature carving with escalating repair rounds.

Pipeline (mirrors the baseline, Hilgert et al. 2019):

  scan      one pass: index PNG signatures + chunk-type signatures
  round 0   chunk-jump walk only -> contiguous files carved
  round 1   bifragment repair of each broken chunk
  round 2   + displaced-middle (sliding window)
  round 3   + multi-run composition (brute force, bounded by --max-runs)
  fallback  incomplete files with at least one validated chunk are written
            as-is: validated head + best-effort tail extent (the baseline's
            writeUnRecovered), producing the expected truncated output for
            missing-end scenarios.

A broken chunk is repaired between its own header (trusted: type + declared
length) and a candidate end anchor — the signature of an allowed next chunk
type (ordering constraints from chunks.py) found by the scan in unused
blocks. The interior must be a whole number of blocks; generators enumerate
interior compositions and the validator decides.

Every repair attempt is recorded (anchors considered, candidates tested,
rejection counts, accepted blocks, timing) and dumped as a JSON decision
log — these numbers feed the evaluation tables directly.
"""
from __future__ import annotations

import hashlib
import json
import mmap
import struct
import time
import zlib
from dataclasses import dataclass, field
from pathlib import Path

from . import jump, resync, taint
from .resync import (MemoryCapExceeded, memory_cap_exceeded,  # noqa: F401
                     set_memory_cap)
from .anchors import admissible, find_generic
from .chunks import PLTE_SEEN, PLTE_UNKNOWN, PNG_SIGNATURE, allowed_next
from .generators import GENERATORS, ROUND_PLAN, to_runs
from .pngfilter import defilter_rows, encode_rows
from .scan import ScanResult, scan
from .validate import (RepairContext, Rejection, Validator, _parse_prefix,
                       make_validator, read_be32)


class BudgetExceeded(Exception):
    pass


class _BudgetCursor:
    """Wraps a validator prefix cursor with a wall-clock budget check."""

    def __init__(self, inner, deadline: float | None) -> None:
        self._inner = inner
        self._deadline = deadline
        self._count = 0

    def push(self, run, fresh_run: bool = True):
        self._count += 1
        if self._count % 1024 == 0:
            if (self._deadline is not None
                    and time.perf_counter() > self._deadline):
                raise BudgetExceeded
            resync._check_memory_cap()
        return self._inner.push(run, fresh_run)

    def pop(self) -> None:
        self._inner.pop()

    def try_complete(self, suffix):
        self._count += 1
        if self._count % 1024 == 0:
            if (self._deadline is not None
                    and time.perf_counter() > self._deadline):
                raise BudgetExceeded
            resync._check_memory_cap()
        return self._inner.try_complete(suffix)


@dataclass(frozen=True)
class Geometry:
    front_size: int
    back_size: int
    n_blocks: int
    next_chunk_start: int
    # interior candidate pool in logical order; when the anchor lies before
    # the fracture (out-of-order storage), the pool wraps around the image
    # end, mirroring the baseline's modular block walking
    pool_ranges: tuple[tuple[int, int], ...]  # (lo, hi) inclusive


def front_size_at(offset: int, bs: int) -> int:
    front = bs - (offset % bs)
    if front < 8:  # LENGTH+TYPE must sit in the head
        front += bs
    return front


def chunk_geometry(chunk_offset: int, chunk_length: int, anchor: int,
                   bs: int, nbytes: int) -> Geometry | None:
    next_chunk_start = anchor - 4
    if next_chunk_start <= 0 or next_chunk_start > nbytes:
        return None
    front = front_size_at(chunk_offset, bs)
    back = next_chunk_start % bs
    if back < 4:  # CRC field must sit in the tail
        back += bs
    interior = (12 + chunk_length) - front - back
    if interior < 0 or interior % bs:
        return None
    head_end = chunk_offset + front
    tail_start = next_chunk_start - back
    if tail_start < 0 or head_end > nbytes:
        return None
    last_block = (nbytes // bs) - 1
    if tail_start >= head_end:
        pool = ((head_end // bs, tail_start // bs - 1),)
    else:
        pool = ((head_end // bs, last_block), (0, tail_start // bs - 1))
    return Geometry(front, back, interior // bs, next_chunk_start, pool)


class UsedBlocks:
    def __init__(self, nblocks: int) -> None:
        self._used = bytearray(nblocks)

    def is_used(self, block: int) -> bool:
        return block >= len(self._used) or bool(self._used[block])

    def mark(self, blocks) -> None:
        for b in blocks:
            if 0 <= b < len(self._used):
                self._used[b] = 1


def blocks_of_fragments(fragments, bs: int) -> set[int]:
    out: set[int] = set()
    for s, e in fragments:
        if e > s:
            out.update(range(s // bs, (e + bs - 1) // bs))
    return out


def normalize_fragments(fragments) -> list[tuple[int, int]]:
    """Merge fragments that are adjacent in logical order."""
    merged: list[tuple[int, int]] = []
    for s, e in fragments:
        if e <= s:
            continue
        if merged and merged[-1][1] == s:
            merged[-1] = (merged[-1][0], e)
        else:
            merged.append((s, e))
    return merged


def _chunk(ctype: bytes, payload: bytes) -> bytes:
    return (struct.pack(">I", len(payload)) + ctype + payload
            + struct.pack(">I", zlib.crc32(ctype + payload)))


def _iter_prefix_chunks(buf: bytes, front_size: int):
    """Yield (offset, length, type) for validated chunks in a file prefix."""
    end = len(buf) - front_size
    off = 8
    while off + 8 <= end:
        length = struct.unpack(">I", buf[off:off + 4])[0]
        yield off, length, bytes(buf[off + 4:off + 8])
        off += 12 + length


@dataclass
class RepairRecord:
    round: int
    chunk_offset: int
    chunk_type: str
    chunk_length: int
    anchors_considered: int = 0
    candidates_tested: int = 0
    rejections: dict[str, int] = field(default_factory=dict)
    success: bool = False
    generator: str | None = None
    anchor: int | None = None
    accepted_runs: list[tuple[int, int]] | None = None
    elapsed_s: float = 0.0
    stream_stats: dict | None = None


@dataclass
class _FailState:
    fragments: list[tuple[int, int]]
    cur_start: int
    fracture: int
    fracture_type: bytes | None
    fracture_length: int | None


class Carver:
    """Carves one PNG starting at a found PNG signature offset."""

    def __init__(self, data, nbytes: int, scan_result: ScanResult,
                 used: UsedBlocks, png_start: int, bs: int,
                 validator: Validator, *, max_runs: int = 3,
                 deadline: float | None = None,
                 hard_deadline: float | None = None,
                 anchor_mode: str = "known",
                 emission: str = "runs") -> None:
        self.data = data
        self.nbytes = nbytes
        self.scan = scan_result
        self.used = used
        self.png_start = png_start
        self.bs = bs
        self.validator = validator
        self.max_runs = max_runs
        self.deadline = deadline
        # An absolute wall-clock floor for this image, budget + grace, fixed
        # once. The recovery sweep below grants grace from the moment it
        # starts, and it starts once per candidate PNG, so without an
        # absolute floor an image with K candidates could run K graces past
        # its budget. A scenario whose filler is random bytes produces many
        # spurious signatures, and one such image ran past 1,020 s under a
        # 300 s budget. The pre-registration says the budget applies to every
        # image; this is what makes that true.
        self.hard_deadline = hard_deadline
        # "known": the 18 registered PNG 1.2 types only, the published
        # behaviour. "any": additionally accept a CRC-valid chunk of an
        # unregistered ancillary type as an anchor candidate (see anchors.py).
        self.anchor_mode = anchor_mode
        # "runs":   emit every row taint tracking marks clean, wherever it
        #           sits, as maximal clean runs with the dirty rows between
        #           them left blank.
        # "suffix": emit only the maximal clean suffix, i.e. the last run and
        #           only when the band's last row is clean.
        # "legacy": emit every placed row, the published behaviour.
        # Only miss-recovery output is affected; a completed file is
        # byte-exact in every mode, so completion counts cannot change.
        if emission not in ("runs", "suffix", "legacy"):
            raise ValueError("emission must be 'runs', 'suffix' or 'legacy'")
        self.emission = emission
        self._generic: list | None = None

        self.fragments: list[tuple[int, int]] = []
        self.complete = False
        self.method: str | None = None
        self.repairs: list[RepairRecord] = []
        self.chunks_validated = 0
        self.recovered_blob: bytes | None = None
        self.miss_info: dict | None = None
        self._fail_state: _FailState | None = None

    # ------------------------------------------------------------------ #

    def _generic_anchors(self, fr_type: bytes, plte_state: int) -> list[int]:
        """Offsets of CRC-valid chunks whose type the grammar does not know.

        The ordering grammar has no entry for an unregistered type, so it can
        neither allow nor forbid one. PNG 5.4 settles it: an ancillary chunk
        is by definition one a decoder may skip without understanding it, so
        an unknown ancillary may legally sit anywhere between IHDR and IEND.
        An unknown CRITICAL type is refused, because a file containing one
        cannot be decoded at all and is not ours to reassemble.

        Discovery is image-wide and cached: the sweep is a single regex pass
        plus a CRC per survivor, and every repair on this image reuses it.
        """
        if self._generic is None:
            self._generic = [a for a in find_generic(self.data)
                             if admissible(a.chunk_type)]
        # IEND ends the file, so nothing may follow it
        if fr_type == b"IEND":
            return []
        return [a.type_offset for a in self._generic]

    def _round_gens(self, round_no: int) -> tuple[tuple[str, ...], int]:
        """Generator names + max_runs bound for a repair round.

        CRC mode mirrors the baseline plan (flat enumerations, blind round-3
        composition). Pruning validators (E1) use the tree-search composition
        directly with escalating run depth — same physical model, but the
        validator's prefix rejections make the deeper rounds tractable.
        """
        if getattr(self.validator, "supports_pruning", False):
            if round_no == 0:
                return (), self.max_runs
            depth = {1: 2, 2: 3}.get(round_no, max(3, self.max_runs))
            return ("multirun",), depth
        return ROUND_PLAN.get(round_no, ()), self.max_runs

    def try_round(self, round_no: int) -> bool:
        """Re-walk from the signature; repair fractures with this round's
        generator set. Returns True when the file completes."""
        gens, round_max_runs = self._round_gens(round_no)
        fragments: list[tuple[int, int]] = []
        cur_start = self.png_start
        off = self.png_start + 8
        plte_seen = False
        validated = 0

        while True:
            w = jump.walk(self.data, off, plte_seen=plte_seen)
            plte_seen = w.plte_seen
            validated += len(w.chunks)
            if w.complete:
                fragments.append((cur_start, w.end))
                self.fragments = normalize_fragments(fragments)
                self.complete = True
                self.method = "contiguous" if round_no == 0 else "repaired"
                self.chunks_validated = validated
                self.used.mark(blocks_of_fragments(self.fragments, self.bs))
                return True
            self.chunks_validated = max(self.chunks_validated, validated)
            if w.fracture_type is None:
                break  # header unreadable: terminal fracture
            self._fail_state = _FailState(list(fragments), cur_start,
                                          w.fracture, w.fracture_type,
                                          w.fracture_length)
            if not gens:
                break
            accepted = self._repair(round_no, gens, round_max_runs,
                                    fragments, cur_start,
                                    w.fracture, w.fracture_type,
                                    w.fracture_length, plte_seen)
            if accepted is None:
                break
            fragments, cur_start, off = accepted
            if w.fracture_type == b"PLTE":
                plte_seen = True
            validated += 1  # the repaired chunk itself
        return False

    # ------------------------------------------------------------------ #

    def _repair(self, round_no: int, gens, round_max_runs: int,
                fragments, cur_start: int,
                fracture: int, fr_type: bytes, fr_length: int,
                plte_seen: bool):
        """Try to repair the broken chunk at `fracture`. On success returns
        (new_fragments, new_cur_start, resume_offset)."""
        t0 = time.perf_counter()
        rec = RepairRecord(round_no, fracture, fr_type.decode("ascii"),
                           fr_length)
        self.repairs.append(rec)

        front = front_size_at(fracture, self.bs)
        head_end = fracture + front
        if head_end > self.nbytes:
            rec.elapsed_s = time.perf_counter() - t0
            return None
        self_used = blocks_of_fragments(
            fragments + [(cur_start, head_end)], self.bs)

        # validated file bytes through the broken chunk's head: lets the
        # stream validator (E1) rebuild the zlib state at the fracture
        file_prefix = b"".join(
            [self.data[s:e] for s, e in fragments]
            + [self.data[cur_start:head_end]])
        self.validator.begin_fracture(file_prefix, front_size=front,
                                      chunk_type=fr_type,
                                      chunk_length=fr_length)

        plte_state = PLTE_SEEN if plte_seen else PLTE_UNKNOWN
        allowed = allowed_next(fr_type, plte_state)
        candidates: list[int] = []
        for t in allowed:
            candidates.extend(self.scan.chunk_signatures.get(t, ()))
        if self.anchor_mode == "any":
            candidates.extend(self._generic_anchors(fr_type, plte_state))
        own_type_offset = fracture + 4
        anchors = sorted(set(a for a in candidates if a != own_type_offset))
        # nearest-after-fracture first, then wrap to earlier offsets
        anchors = ([a for a in anchors if a > fracture]
                   + [a for a in anchors if a <= fracture])

        try:
            for anchor in anchors:
                if self.used.is_used(anchor // self.bs):
                    continue
                if anchor // self.bs in self_used:
                    continue
                geo = chunk_geometry(fracture, fr_length, anchor,
                                     self.bs, self.nbytes)
                if geo is None:
                    continue
                avail = [b for lo, hi in geo.pool_ranges
                         for b in range(lo, hi + 1)
                         if not self.used.is_used(b) and b not in self_used]
                if geo.n_blocks > len(avail):
                    continue
                rec.anchors_considered += 1
                ctx = RepairContext(
                    data=self.data, blocksize=self.bs,
                    chunk_offset=fracture, chunk_length=fr_length,
                    chunk_type=fr_type, front_size=geo.front_size,
                    back_size=geo.back_size,
                    next_chunk_start=geo.next_chunk_start,
                    stored_crc=read_be32(self.data, geo.next_chunk_start - 4),
                    anchor_type=bytes(self.data[anchor:anchor + 4]),
                )
                base_filter = self.validator.prefix_filter(ctx)
                filt = None if base_filter is None else \
                    _BudgetCursor(base_filter, self.deadline)
                for gen_name in gens:
                    gen = GENERATORS[gen_name]
                    for blocks in gen(avail, geo.n_blocks,
                                      max_runs=round_max_runs,
                                      prefix_filter=filt):
                        rec.candidates_tested += 1
                        if (self.deadline is not None
                                and rec.candidates_tested % 1024 == 0
                                and time.perf_counter() > self.deadline):
                            raise BudgetExceeded
                        rej = self.validator.validate(ctx, blocks)
                        if rej is not None:
                            rec.rejections[rej.reason] = \
                                rec.rejections.get(rej.reason, 0) + 1
                            continue
                        # accepted
                        runs = to_runs(blocks)
                        rec.success = True
                        rec.generator = gen_name
                        rec.anchor = anchor
                        rec.accepted_runs = runs
                        new_fragments = fragments + [(cur_start, head_end)]
                        for s, count in runs:
                            new_fragments.append(
                                (s * self.bs, (s + count) * self.bs))
                        new_cur = geo.next_chunk_start - geo.back_size
                        return new_fragments, new_cur, geo.next_chunk_start
            return None
        finally:
            rec.elapsed_s = time.perf_counter() - t0
            stats = getattr(self.validator, "stats", None)
            if stats:
                s = dict(stats)
                sample = s.pop("latency_sample", [])
                if s.get("reject_count"):
                    s["reject_bytes_mean"] = round(
                        s["reject_bytes_sum"] / s["reject_count"], 1)
                s["latency_sample"] = sample[:200]
                rec.stream_stats = s

    # ------------------------------------------------------------------ #

    def _dirty_row_mask(self, post_gap: bytes, hit, expected: int,
                        stride: int, skip: int,
                        rows_tail: int) -> list[bool]:
        """Which rows of the recovered tail taint tracking cannot vouch for.
        All True means the whole band came out of the synthetic window and
        nothing may be emitted.

        This re-inflates the stream through the tainting inflater rather than
        reusing zlib's output, because the taint is produced by the match
        copies and cannot be recovered from the bytes afterwards. It is the
        only pure-Python inflate in the carve path; `stop_when_clean` exits as
        soon as the trailing window is provably clean, so on a healthy restart
        it stops far short of the whole stream.

        Placement is untouched: the rows keep the offsets the header
        arithmetic gave them. This decides only which of them are emitted.
        """
        all_dirty = [True] * rows_tail
        shifted = resync.shift_bits(post_gap, hit.bit_offset)
        try:
            tr = taint.inflate_tainted(shifted, hit.payload_offset,
                                       max_out=expected,
                                       stop_when_clean=True)
        except Exception:                       # noqa: BLE001
            return all_dirty    # cannot prove any row clean, so emit none
        tail = hit.tail_out
        n = min(len(tr.out), len(tail))
        if tr.out[:n] != tail[:n]:
            return all_dirty    # disagrees with zlib: prove nothing
        filters = [tail[skip + r * stride] for r in range(rows_tail)]
        return taint.row_dirty(tr.taint, len(tail), tr.clear_at, filters,
                               stride, skip, rows_tail)

    def attempt_miss_recovery(self) -> bool:
        """E3: when repair failed because the data is gone (MISS), resync
        the DEFLATE stream after the gap and emit a re-encoded PNG with
        head rows + blank gap rows + recovered tail rows. Partial,
        quantified recovery — `miss_info` carries the numbers."""
        st = self._fail_state
        if (st is None or self.chunks_validated == 0
                or st.fracture_type != b"IDAT" or st.fracture_length is None):
            return False
        c = st.fracture
        chunk_end = c + 12 + st.fracture_length
        # gap confined to the broken chunk: its own tail + everything after
        # must validate through IEND. Otherwise the gap destroyed whole
        # chunks too — resync the chunk *structure* at the next IDAT
        # signature from which the walk completes. When no tail exists at
        # all (missing end), recovery degrades to head-only rescue.
        w2 = None
        chunk_tail_ok = False
        if chunk_end + 12 <= self.nbytes:
            w2 = jump.walk(self.data, chunk_end)
            chunk_tail_ok = w2.complete
            if not w2.complete:
                for a in sorted(self.scan.chunk_signatures.get(b"IDAT", ())):
                    if a - 4 <= chunk_end:
                        continue
                    if self.used.is_used(a // self.bs):
                        continue  # belongs to an already-carved file
                    w3 = jump.walk(self.data, a - 4)
                    if w3.complete:
                        w2 = w3
                        break
                else:
                    w2 = None

        front = front_size_at(c, self.bs)
        head_end = c + front
        file_prefix = b"".join(
            [self.data[s:e] for s, e in st.fragments]
            + [self.data[st.cur_start:head_end]])
        try:
            ihdr, payloads = _parse_prefix(file_prefix, front)
        except Exception:
            return False
        if ihdr is None or ihdr.interlace != 0 or ihdr.compression != 0:
            return False
        stride = ihdr.stride
        expected = ihdr.expected_raw_size
        bpp = max(1, ihdr.channels * ihdr.bit_depth // 8)

        # head side: prefix IDAT payloads + the broken chunk's payload as
        # stored in place (MISS overwrites in place, geometry holds);
        # E1 checks find where corruption begins
        data_start = c + 8
        prefix_idats = [file_prefix[o + 8:o + 8 + ln]
                        for o, ln, t in _iter_prefix_chunks(file_prefix,
                                                            front)
                        if t == b"IDAT"]
        chunk_payload = self.data[data_start:data_start
                                  + st.fracture_length]
        head_out, consumed = resync.head_extent(
            prefix_idats + [chunk_payload],
            expected_total=expected, stride=stride)
        rows_head = len(head_out) // stride
        in_chunk = max(0, consumed - sum(len(p) for p in prefix_idats))

        # post-gap stream bytes: the broken chunk's remaining payload (only
        # when its own structure survived) plus the validated tail IDATs
        pieces = []
        if chunk_tail_ok:
            pieces.append(chunk_payload[in_chunk:])
        if w2 is not None:
            pieces += [self.data[ch.offset + 8:ch.end - 4]
                       for ch in w2.chunks if ch.type == b"IDAT"]
        post_gap = b"".join(pieces)

        # the recovery sweep honors a wall-clock deadline of its own: at
        # least 60s of grace even when the repair rounds consumed the
        # whole image budget, but never unbounded
        deadline = time.perf_counter() + 60.0
        if self.deadline is not None:
            deadline = max(self.deadline, deadline)
        if self.hard_deadline is not None:
            # never past the image's absolute floor, however many candidates
            # have already taken their grace
            deadline = min(deadline, self.hard_deadline)
        hit = None
        if len(post_gap) >= 8:
            hit = resync.find_stored_resync(
                post_gap, 0, expected_total=expected, stride=stride,
                deadline=deadline)
            if hit is None:
                hit = resync.bit_brute_resync(
                    post_gap, 0, expected_total=expected, stride=stride,
                    deadline=deadline)

        height = ihdr.height
        if hit is not None:
            # end-anchored row alignment for the recovered tail
            skip = -hit.start_pos % stride
            tail_raw = hit.tail_out[skip:]
            first_tail_row = (hit.start_pos + skip) // stride
            rows_tail = len(tail_raw) // stride
            if first_tail_row < rows_head:
                rows_head = first_tail_row  # garbage must not shadow tail
            strategy = hit.strategy
            rows_tail_legacy = rows_tail
            tail_dirty = None
            if self.emission != "legacy" and rows_tail:
                tail_dirty = self._dirty_row_mask(post_gap, hit, expected,
                                                  stride, skip, rows_tail)
                if self.emission == "suffix":
                    # the suffix is the last clean run, and only when the
                    # band's last row is clean: blank everything before it
                    keep = taint.clean_suffix_rows(tail_dirty)
                    tail_dirty = [True] * (rows_tail - keep) + [False] * keep
                rows_tail = sum(1 for d in tail_dirty if not d)
                if rows_tail == 0:
                    tail_raw = b""
                    tail_dirty = None
                    first_tail_row = height
                    if rows_head < 1:
                        return False
        else:
            # head-only rescue: emit the validated head rows as a viewable
            # PNG (missing end, or no decodable data after the gap)
            tail_raw = b""
            first_tail_row = height
            rows_tail = 0
            rows_tail_legacy = 0
            tail_dirty = None
            strategy = "head-only"
            if rows_head < 1:
                return False

        head_rows = defilter_rows(head_out[:rows_head * stride], stride, bpp)
        tail_rows = defilter_rows(tail_raw, stride, bpp)  # synthetic prev
        width_bytes = stride - 1
        blank = bytearray(width_bytes)
        if tail_dirty is not None:
            # The band keeps the row slots the placement arithmetic gave it;
            # a row taint cannot vouch for is blanked in place rather than
            # shifting anything. Defiltering runs over the whole band first,
            # so a clean row that reads the row above still reads the row
            # that was actually there.
            tail_rows = [blank if d else r
                         for r, d in zip(tail_rows, tail_dirty)]
        all_rows = (head_rows
                    + [blank] * (first_tail_row - rows_head)
                    + tail_rows)
        if len(all_rows) != height:
            return False

        compressed = zlib.compress(
            encode_rows(all_rows, width_bytes), 6)
        ihdr_payload = struct.pack(">IIBBBBB", ihdr.width, ihdr.height,
                                   ihdr.bit_depth, ihdr.color_type, 0, 0, 0)
        blob = bytearray(PNG_SIGNATURE)
        blob += _chunk(b"IHDR", ihdr_payload)
        for off, length, ctype in _iter_prefix_chunks(file_prefix, front):
            if ctype in (b"PLTE", b"tRNS"):
                blob += file_prefix[off:off + 12 + length]
        blob += _chunk(b"IDAT", compressed)
        blob += _chunk(b"IEND", b"")

        self.recovered_blob = bytes(blob)
        self.method = "miss-recovered"
        self.miss_info = {
            "strategy": strategy,
            "payload_offset": hit.payload_offset if hit else None,
            "bit_offset": hit.bit_offset if hit else None,
            "rows_head": rows_head,
            "first_tail_row": first_tail_row,
            "rows_tail": rows_tail,
            "emission": self.emission,
            # what the published path would have emitted, so the ablation row
            # and the trimming cost come from the same run
            "rows_tail_legacy": rows_tail_legacy,
            "rows_trimmed": rows_tail_legacy - rows_tail,
            # the emitted runs, as (first, last) row indices within the band.
            # Placement stays arithmetic: a run's rows sit at the band offset
            # the header gave them plus the run's offset inside the band.
            # None only in legacy mode, where no mask is computed; [] means a
            # mask was computed and vouched for nothing
            "emitted_runs": (None if self.emission == "legacy"
                             else [(a + first_tail_row, b + first_tail_row)
                                   for a, b in taint.clean_runs(tail_dirty)]
                             if tail_dirty is not None else []),
            "height": height,
            "structural_recovery_rate": round(
                (rows_head + rows_tail) / height, 4),
        }
        span_end = w2.end if w2 is not None else min(chunk_end, self.nbytes)
        frags = normalize_fragments(
            st.fragments + [(st.cur_start, head_end), (head_end, span_end)])
        self.fragments = frags
        self.used.mark(blocks_of_fragments(frags, self.bs))
        return True

    def _head_has_idat(self, st: "_FailState") -> bool:
        """True if the CRC-validated prefix holds at least one IDAT chunk.
        A fallback stub whose head is IHDR-only (no image data) decodes to
        garbage and matches no ground-truth file — a false positive the
        baseline's writeUnRecovered emits and we suppress."""
        head = b"".join([self.data[s:e] for s, e in st.fragments]
                        + [self.data[st.cur_start:st.fracture]])
        off = 8  # past the PNG signature
        while off + 8 <= len(head):
            length = struct.unpack(">I", head[off:off + 4])[0]
            if bytes(head[off + 4:off + 8]) == b"IDAT":
                return True
            off += 12 + length
        return False

    def finish_unrecovered(self) -> bool:
        """Baseline writeUnRecovered: validated head + best-effort tail
        extent (following unused blocks, capped by the broken chunk size).
        Emitted only when the validated head carries image data (>=1 IDAT);
        an IHDR-only stub is abandoned rather than written as a false hit."""
        st = self._fail_state
        if (st is None or self.chunks_validated == 0
                or not self._head_has_idat(st)):
            self.method = "abandoned"
            return False
        front = front_size_at(st.fracture, self.bs)
        head_end = min(st.fracture + front, self.nbytes)
        frags = st.fragments + [(st.cur_start, head_end)]
        if st.fracture_length is not None:
            max_blocks = (12 + st.fracture_length) // self.bs + 1
            own = blocks_of_fragments(frags, self.bs)
            b = head_end // self.bs
            ext_end = head_end
            taken = 0
            while (taken < max_blocks and (b + 1) * self.bs <= self.nbytes
                   and not self.used.is_used(b) and b not in own):
                ext_end = (b + 1) * self.bs
                b += 1
                taken += 1
            if ext_end > head_end:
                frags.append((head_end, ext_end))
        self.fragments = normalize_fragments(frags)
        self.method = "unrecovered"
        self.used.mark(blocks_of_fragments(self.fragments, self.bs))
        return True

    def assemble(self) -> bytes:
        out = bytearray()
        for s, e in self.fragments:
            out += self.data[s:e]
        return bytes(out)


# ---------------------------------------------------------------------- #

def carve_image(image_path, outdir=None, *, blocksize: int = 512,
                validator_name: str = "crc", rounds: int = 3,
                max_runs: int = 3, stream_feed_budget: int = 65536,
                stream_min_reject_rate: float = 0.0,
                stream_strict: bool = False,
                miss_recovery: bool = True,
                anchor_mode: str = "known",
                emission: str = "runs",
                mem_cap_mb: int = 0,
                budget: float | None = None,
                log_path=None, verbose: bool = False) -> dict:
    set_memory_cap(mem_cap_mb)
    image_path = Path(image_path)
    outdir = Path(outdir) if outdir else image_path.parent / f"carved_{image_path.stem}"
    outdir.mkdir(parents=True, exist_ok=True)
    validator = make_validator(validator_name,
                               feed_budget=stream_feed_budget,
                               min_reject_rate=stream_min_reject_rate,
                               strict=stream_strict)

    t0 = time.perf_counter()
    started = time.strftime("%Y-%m-%dT%H:%M:%S")
    deadline = t0 + budget if budget else None
    # The recovery sweep is allowed 60 s of grace past the budget, once for
    # the image rather than once per candidate PNG.
    SWEEP_GRACE_S = 60.0
    hard_deadline = t0 + budget + SWEEP_GRACE_S if budget else None

    with open(image_path, "rb") as f:
        data = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)
        try:
            nbytes = len(data)
            sigs = scan(data)
            if verbose:
                print(f"[*] {image_path.name}: {nbytes} bytes, "
                      f"{len(sigs.png_signatures)} PNG signature(s)")

            used = UsedBlocks((nbytes + blocksize - 1) // blocksize)
            carvers = [Carver(data, nbytes, sigs, used, off, blocksize,
                              validator, max_runs=max_runs, deadline=deadline,
                              hard_deadline=hard_deadline,
                              anchor_mode=anchor_mode,
                              emission=emission)
                       for off in sigs.png_signatures]

            budget_hit = False
            mem_hit = False
            # Either limit abandons the image, but they are different
            # outcomes, so the stop flag is separate from the reason flags.
            stop = False
            for round_no in range(0, rounds + 1):
                for cv in carvers:
                    if cv.complete or stop:
                        continue
                    try:
                        cv.try_round(round_no)
                    except BudgetExceeded:
                        budget_hit = True
                        stop = True
                    except MemoryCapExceeded:
                        # abandon the search for this image and record why;
                        # never retry, because a retry would exceed it again.
                        # This must not set budget_hit: a memory-cap stop is
                        # not a time exhaustion, and budget_exhausted is read
                        # straight from the per-output records to build the
                        # outcome tables, so pooling the two there would
                        # overcount budget stops.
                        mem_hit = True
                        stop = True
                if all(cv.complete for cv in carvers):
                    break

            for cv in carvers:
                if not cv.complete:
                    ok = False
                    if miss_recovery:
                        try:
                            ok = cv.attempt_miss_recovery()
                        except MemoryCapExceeded:
                            # the restart sweep is where the cap actually
                            # bites; abandon recovery for this image and
                            # record it, rather than losing the whole run
                            mem_hit = True
                            ok = False
                    if not ok:
                        cv.finish_unrecovered()

            results = []
            for cv in carvers:
                entry = {
                    "png_start": cv.png_start,
                    "complete": cv.complete,
                    "method": cv.method,
                    "fragments": [list(fr) for fr in cv.fragments],
                    "chunks_validated": cv.chunks_validated,
                    "repairs": [
                        {
                            "round": r.round,
                            "chunk_offset": r.chunk_offset,
                            "chunk_type": r.chunk_type,
                            "chunk_length": r.chunk_length,
                            "anchors_considered": r.anchors_considered,
                            "candidates_tested": r.candidates_tested,
                            "rejections": r.rejections,
                            "success": r.success,
                            "generator": r.generator,
                            "anchor": r.anchor,
                            "accepted_runs": r.accepted_runs,
                            "elapsed_s": round(r.elapsed_s, 6),
                            "stream_stats": r.stream_stats,
                        }
                        for r in cv.repairs
                    ],
                }
                if cv.miss_info is not None:
                    entry["miss_recovery"] = cv.miss_info
                if cv.fragments:
                    blob = cv.recovered_blob if cv.recovered_blob is not None \
                        else cv.assemble()
                    name = f"{cv.png_start:x}.png"
                    (outdir / name).write_bytes(blob)
                    entry["output"] = name
                    entry["size"] = len(blob)
                    entry["sha256"] = hashlib.sha256(blob).hexdigest()
                    if verbose:
                        tag = cv.method or "?"
                        print(f"  [+] @0x{cv.png_start:x}  {tag:12s} "
                              f"{len(blob):>10d} B  -> {name}")
                elif verbose:
                    print(f"  [-] @0x{cv.png_start:x}  no recoverable data")
                results.append(entry)
        finally:
            data.close()

    elapsed = time.perf_counter() - t0
    summary = {
        "image": str(image_path),
        "blocksize": blocksize,
        "validator": validator.name,
        "min_reject_rate": stream_min_reject_rate,
        "strict": stream_strict,
        "rounds": rounds,
        "max_runs": max_runs,
        "started": started,
        "elapsed_s": round(elapsed, 3),
        "budget_exhausted": bool(budget) and budget_hit,
        # recorded separately from a time exhaustion, because the two mean
        # different things about the image and must not be pooled
        "memory_cap_exceeded": mem_hit,
        "memory_cap_peak_bytes": memory_cap_exceeded() if mem_hit else 0,
        "signatures": sigs.counts,
        "files": results,
        "totals": {
            "png_signatures": len(sigs.png_signatures),
            "files_written": sum(1 for r in results if "output" in r),
            "files_complete": sum(1 for r in results if r["complete"]),
            "candidates_tested": sum(rr["candidates_tested"]
                                     for r in results for rr in r["repairs"]),
        },
    }
    if log_path:
        log_path = Path(log_path)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_path.write_text(json.dumps(summary, indent=2))
    return summary


def _self_check():
    """Covers the budget cursor's two abort guards.

    These were the one pair of checks nothing exercised: the memory cap used
    to be inlined here with module globals, and when that machinery moved to
    resync.py the names left behind still resolved at import time but raised
    NameError on the 1024th cursor step -- only on the few images whose repair
    search gets that far. Both guards are now driven directly.
    """
    class _Inner:
        def push(self, run, fresh_run=True):
            return "pushed"

        def try_complete(self, suffix):
            return "completed"

    STEP = 1024

    # cap disabled: the guard must be inert however many steps we take
    resync.set_memory_cap(0)
    c = _BudgetCursor(_Inner(), None)
    for _ in range(STEP):
        assert c.push(None) == "pushed"
    assert c.try_complete(b"") == "completed"

    # cap of 1 MB: peak RSS always exceeds it, so the step that lands on
    # the counter must abort. Checked on both methods.
    for meth in ("push", "try_complete"):
        resync.set_memory_cap(0)
        c = _BudgetCursor(_Inner(), None)
        for _ in range(STEP - 1):
            c.push(None)
        resync.set_memory_cap(1)
        try:
            getattr(c, meth)(None if meth == "push" else b"")
        except MemoryCapExceeded:
            pass
        else:
            raise AssertionError("%s did not honour the memory cap" % meth)
        assert resync.memory_cap_exceeded() > 0
    resync.set_memory_cap(0)

    # time deadline: expired deadline must abort on the counter step
    c = _BudgetCursor(_Inner(), time.perf_counter() - 1.0)
    for _ in range(STEP - 1):
        c.push(None)
    try:
        c.push(None)
    except BudgetExceeded:
        pass
    else:
        raise AssertionError("push did not honour the time budget")

    print("carve self-check: OK  (budget cursor: memory cap + time deadline)")


if __name__ == "__main__":
    _self_check()
