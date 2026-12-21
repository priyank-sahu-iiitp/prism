"""Validator interface and implementations.

A validator decides whether a candidate interior block combination
completes a broken chunk. The contract:

  begin_fracture(file_prefix, ...)
      Called once per fracture with the reconstructed, CRC-validated file
      bytes from the PNG signature through the broken chunk's head. Lets
      stateful validators derive per-file context (zlib stream state,
      IHDR-derived bounds, head CRC).

  validate(ctx, blocks) -> None (accept) | Rejection
      Full-combination check on a yielded candidate. For CRCValidator this
      is the baseline oracle: recompute CRC32 over TYPE + DATA of the
      reassembled chunk — O(chunk size) per candidate, the cost E1/E2
      attack.

  prefix_filter(ctx) -> cursor | None
      Tree-search pruning interface. CRCValidator returns None (the
      baseline's blind enumeration). StreamValidator returns a push/pop
      cursor implementing the E1+E2 validation-cost framework:

      * E2 — an incremental CRC32 of the candidate runs with the cursor,
        plus crc32_combine-precomputed suffix/tail CRCs, gives an *exact*
        accept/reject screen for every completion in ~µs, independent of
        content.
      * E1 — candidate blocks are additionally fed through
        zlib.decompressobj snapshots; zlib errors, IHDR size-bound
        violations and invalid scanline filter bytes prune subtrees
        outright.

        E1 runs unconditionally by default. An earlier design disabled it
        after a fixed volume of inflations, on the premise that zero
        filler decodes as valid zero literals and defeats per-block
        rejection. Measurement contradicts that premise. On a 4-run
        repair (logo.png, 2 MB image):

            filler   E1    wall      E2 completion checks   reject rate
            random   on      196 ms                    56         78 %
            random   off  23,443 ms             2,942,964          -
            zero     on    7,376 ms               343,969       10.6 %
            zero     off   8,354 ms             1,156,598          -

        E1 is a 120x speedup on random filler and still marginally
        positive on zero filler; it is never harmful. The volume cap, by
        contrast, silently stopped pruning mid-search on a 64 MB image
        after 65,159 inflations, left 44.3M unpruned nodes, and lost a
        file the same search recovers in 83 s with pruning left on.

        The cost is therefore asymmetric: keeping E1 on when it is not
        paying costs ~13 %; switching it off when it is paying costs the
        carve. `min_reject_rate` defaults to 0.0 (never disable) and is
        retained as an escape hatch for pathological content -- filler
        that is itself valid DEFLATE, which inflates cleanly and would
        make inflation pure overhead -- and as the E1 ablation switch
        (set to 1.0 to disable E1 outright).

      Acceptance authority never moves: a candidate is only accepted by
      validate() via the chunk CRC32 — identical to the baseline oracle,
      preserving its zero-false-positive property. Stream/E2 checks only
      reorder and prune work.
"""
from __future__ import annotations

import struct
import zlib
from collections import deque
from dataclasses import dataclass
from typing import Optional, Sequence

from .chunks import IHDR, parse_ihdr
from .crcmath import crc32_combine
from .generators import to_runs


@dataclass(frozen=True)
class Rejection:
    reason: str
    at_byte: int | None = None  # candidate bytes consumed before rejection


@dataclass
class RepairContext:
    """Geometry of one broken-chunk repair attempt against one end anchor."""
    data: object            # bytes-like (mmap)
    blocksize: int
    chunk_offset: int       # offset of the broken chunk's LENGTH field
    chunk_length: int       # declared data length
    chunk_type: bytes
    front_size: int         # head bytes [chunk_offset, chunk_offset+front_size)
    back_size: int          # tail bytes [next_chunk_start-back_size, next_chunk_start)
    next_chunk_start: int   # anchor - 4
    stored_crc: int         # CRC32 field at next_chunk_start - 4
    anchor_type: bytes = b""  # chunk type at the anchor (b"IDAT", b"IEND", ...)


class Validator:
    name = "abstract"
    supports_pruning = False

    def begin_fracture(self, file_prefix: bytes, *, front_size: int,
                       chunk_type: bytes, chunk_length: int) -> None:
        pass

    def validate(self, ctx: RepairContext,
                 blocks: Sequence[int]) -> Optional[Rejection]:
        raise NotImplementedError

    def prefix_filter(self, ctx: RepairContext):
        return None


def crc_check(ctx: RepairContext, blocks: Sequence[int]) -> Optional[Rejection]:
    """Baseline oracle: CRC32 over TYPE+DATA of the reassembled chunk."""
    d, bs = ctx.data, ctx.blocksize
    c = ctx.chunk_offset
    crc = zlib.crc32(d[c + 4:c + ctx.front_size])
    for start, count in to_runs(blocks):
        crc = zlib.crc32(d[start * bs:(start + count) * bs], crc)
    tail_start = ctx.next_chunk_start - ctx.back_size
    crc = zlib.crc32(d[tail_start:ctx.next_chunk_start - 4], crc)
    if crc == ctx.stored_crc:
        return None
    return Rejection("crc-mismatch")


class CRCValidator(Validator):
    """Baseline: full CRC32 recompute per candidate, no pruning."""
    name = "crc"

    def validate(self, ctx: RepairContext,
                 blocks: Sequence[int]) -> Optional[Rejection]:
        return crc_check(ctx, blocks)


# ---------------------------------------------------------------------- #
# E1 + E2: stream-aware validation
# ---------------------------------------------------------------------- #

class _Node:
    """One position in the per-fracture candidate tree.

    The tree persists across all candidates and anchors of a fracture.
    `crc` is the incremental CRC32 of head + candidate bytes up to here
    (E2). `decomp` is the zlib state snapshot (E1); it is None for lazy
    nodes (E1 switched off: counted, not inflated) and for nodes whose
    snapshot was evicted to bound memory.

    `children` and `bad_next` are allocated lazily. The tree runs to
    millions of nodes on a deep repair and most of them are leaves that
    never gain either; two eagerly-created empty dicts cost 128 bytes
    apiece, which dominated peak RSS."""
    __slots__ = ("parent", "block", "depth", "run_depth", "crc", "decomp",
                 "out_pos", "checked", "dead", "children", "bad_next")

    def __init__(self, parent, block, run_depth: int, crc: int) -> None:
        self.parent = parent
        self.block = block
        self.depth = 0 if parent is None else parent.depth + 1
        self.run_depth = run_depth
        self.crc = crc
        self.decomp = None
        self.out_pos = -1           # decompressed offset; -1 = unknown (lazy)
        self.checked = False        # stream-checked within horizon
        self.dead = False           # ancestor chain known stream-invalid
        self.children = None        # block number -> _Node   (lazy)
        self.bad_next = None        # block number -> Rejection (lazy memo)


def _parse_prefix(buf: bytes, front_size: int):
    """Walk the (already CRC-validated) file prefix; return the IHDR and
    the concatenable IDAT payload slices, including the broken chunk's
    head payload."""
    view = memoryview(buf)
    broken_start = len(buf) - front_size
    ihdr: IHDR | None = None
    payloads = []
    off = 8
    while off + 8 <= broken_start:
        length = struct.unpack(">I", view[off:off + 4])[0]
        ctype = bytes(view[off + 4:off + 8])
        if ctype == b"IHDR":
            ihdr = parse_ihdr(bytes(view[off + 8:off + 8 + length]))
        elif ctype == b"IDAT":
            payloads.append(view[off + 8:off + 8 + length])
        off += 12 + length
    if off != broken_start:
        return None, []  # prefix does not line up with the broken chunk
    head_payload = view[broken_start + 8:]
    if len(head_payload):
        payloads.append(head_payload)
    return ihdr, payloads


def _bad_filter_byte(out: bytes, out_start: int, stride: int) -> bool:
    """True if any scanline filter byte (output offsets = k*stride) in
    `out` (which begins at absolute output offset `out_start`) is > 4."""
    first = -out_start % stride
    if first >= len(out):
        return False
    return max(out[first::stride]) > 4


class StreamValidator(Validator):
    """E1+E2 fused validator. See module docstring for the framework."""
    name = "stream"
    supports_pruning = True

    _LATENCY_SAMPLE_CAP = 1000
    _DECOMP_CACHE_CAP = 2048  # live decompressobj snapshots (memory bound)

    def __init__(self, feed_budget: int = 65536,
                 min_reject_rate: float = 0.0,
                 strict: bool = False) -> None:
        # `feed_budget` sizes the probe window: after this many inflations
        # the rejection rate is reviewed. It is not a ceiling.
        self.probe_window = feed_budget
        # 0.0 = never auto-disable E1 (default; see class docstring).
        # 1.0 = disable E1 outright (E2-only ablation).
        self.min_reject_rate = min_reject_rate
        # strict: promote the end-to-end stream verification from an anomaly
        # counter to a second acceptance gate. See `validate`.
        self.strict = strict
        self.enabled = False
        self.stats: dict = {}
        self._root: _Node | None = None
        self._decomp_lru: deque[_Node] = deque()
        self._expected: int | None = None
        self._stride: int | None = None
        self._e1_active = False
        self._probe_fed = 0
        self._probe_rejects = 0

    # -- lifecycle ------------------------------------------------------ #

    def begin_fracture(self, file_prefix: bytes, *, front_size: int,
                       chunk_type: bytes, chunk_length: int) -> None:
        self.enabled = False
        self._root = None
        self._decomp_lru = deque()
        self._expected = None
        self._stride = None
        # min_reject_rate >= 1.0 disables E1 outright (E2-only ablation):
        # no rejection rate can ever reach it, so never pay for inflation.
        self._e1_active = self.min_reject_rate < 1.0
        self._probe_fed = 0
        self._probe_rejects = 0
        self.stats = {
            "pushes": 0,
            "blocks_fed": 0,
            "blocks_lazy": 0,
            "blocks_refed": 0,
            "stream_rejects": 0,
            "complete_checks": 0,
            "crc_screen_rejects": 0,
            "stream_anomalies": 0,
            "reject_bytes_sum": 0,
            "reject_bytes_max": 0,
            "reject_count": 0,
            "probe_windows": 0,
            "last_probe_reject_rate": None,
            "e1_disabled_after": None,
            "strict_rejects": 0,
            "latency_sample": [],
        }
        if chunk_type != b"IDAT":
            return
        try:
            ihdr, payloads = _parse_prefix(file_prefix, front_size)
        except Exception:
            return
        if ihdr is None or ihdr.compression != 0:
            return
        decomp = zlib.decompressobj()
        out_pos = 0
        try:
            for p in payloads:
                out_pos += len(decomp.decompress(p))
        except zlib.error:
            return  # validated prefix should inflate; if not, fall back
        if decomp.unused_data:
            return  # stream already ended before the fracture
        if ihdr.interlace == 0:
            self._expected = ihdr.expected_raw_size
            self._stride = ihdr.stride
        # head CRC seed: TYPE + DATA prefix of the broken chunk (E2)
        head_crc = zlib.crc32(
            file_prefix[len(file_prefix) - front_size + 4:])
        root = _Node(None, None, run_depth=-1, crc=head_crc)
        root.decomp = decomp
        root.out_pos = out_pos
        root.checked = True
        self._root = root
        self.enabled = True

    # -- candidate checks ------------------------------------------------ #

    def prefix_filter(self, ctx: RepairContext):
        if not self.enabled or ctx.chunk_type != b"IDAT":
            return None
        return _Cursor(self, ctx)

    def validate(self, ctx: RepairContext,
                 blocks: Sequence[int]) -> Optional[Rejection]:
        """Acceptance oracle for yielded candidates: chunk CRC32 (baseline
        semantics).

        CRC32 is a 32-bit test, so a search of N candidates carries a
        false-accept probability of ~N/2^32 — negligible per image (1e-3 at
        N=4.5M) but ~0.69 across a 5e9-candidate corpus. `strict` closes
        that by requiring the candidate to *also* verify end-to-end as a
        DEFLATE stream: a CRC collision would additionally have to inflate
        cleanly, stay within the IHDR-declared size, carry a valid filter
        byte on every end-anchored scanline, and terminate exactly at the
        stream end. The joint probability is effectively zero.

        `strict` is off by default because the second gate could in
        principle reject a spec-malformed file the baseline oracle accepts,
        which would break the property that our recovery set is a superset
        of the baseline's (tools/soundness_check.py). Measured on the
        bundled corpus: 0 anomalies over 3,665,700 completion screens, so
        the gate costs nothing there — but that is 15 images, not a proof.
        """
        rej = crc_check(ctx, blocks)
        if rej is not None:
            return rej
        if self.enabled and ctx.chunk_type == b"IDAT":
            srej = self._full_stream_check(ctx, blocks)
            if srej is not None:
                self.stats["stream_anomalies"] += 1
                if self.strict:
                    self.stats["strict_rejects"] += 1
                    return srej
        return None

    # -- internals -------------------------------------------------------- #

    def _advance(self, ctx: RepairContext, node: _Node, block: int,
                 fresh_run: bool):
        """Extend `node` by one candidate block. Returns (child, None) or
        (None, Rejection).

        Adaptive E1 policy: stream-check every extension for as long as
        inflation keeps rejecting. Every `probe_window` inflations the
        observed rejection rate is reviewed; if it has fallen below
        `min_reject_rate` the content is one where inflation cannot
        discriminate (zero filler decodes as valid zero literals), E1 is
        switched off for this fracture, and the exact E2 screen carries
        the search alone. A node whose stream state was checked only
        partially can never wrongly reject: lazy extensions skip checks,
        they never fail them."""
        st = self.stats
        if node.bad_next is not None:
            rej = node.bad_next.get(block)
            if rej is not None:
                st["stream_rejects"] += 1
                return None, rej
        if node.children is not None:
            child = node.children.get(block)
            if child is not None:
                return child, None
        if node.dead:
            return None, Rejection("ancestor-stream-dead")
        bs = ctx.blocksize
        raw = ctx.data[block * bs:(block + 1) * bs]
        run_depth = 0 if fresh_run else node.run_depth + 1
        child = _Node(node, block, run_depth,
                      zlib.crc32(raw, node.crc))
        if node.checked and self._e1_active:
            fed_before = st["blocks_fed"]
            rej = self._stream_extend(ctx, node, child, raw)
            if st["blocks_fed"] > fed_before:  # an inflation actually ran
                self._probe_fed += 1
                if rej is not None:
                    self._probe_rejects += 1
                if self._probe_fed >= self.probe_window:
                    self._review_e1()
            if rej is not None:
                if node.bad_next is None:
                    node.bad_next = {}
                node.bad_next[block] = rej
                st["stream_rejects"] += 1
                return None, rej
        else:
            st["blocks_lazy"] += 1
        if node.children is None:
            node.children = {}
        node.children[block] = child
        return child, None

    def _review_e1(self) -> None:
        """Decide whether E1 is still discriminating. Called once per probe
        window of actual inflations."""
        st = self.stats
        rate = self._probe_rejects / self._probe_fed
        st["probe_windows"] += 1
        st["last_probe_reject_rate"] = round(rate, 6)
        if rate < self.min_reject_rate:
            self._e1_active = False
            st["e1_disabled_after"] = st["blocks_fed"] + st["blocks_refed"]
        self._probe_fed = 0
        self._probe_rejects = 0

    def _stream_extend(self, ctx: RepairContext, node: _Node, child: _Node,
                       raw) -> Optional[Rejection]:
        """E1: inflate `raw` on a snapshot of `node`'s stream state and run
        the spec checks. Attaches the new state to `child` on success."""
        base = self._node_decomp(ctx, node)
        if base is None:
            return None  # ancestor lazy/garbled state unusable: skip check
        depth = node.depth * ctx.blocksize
        self.stats["blocks_fed"] += 1
        decomp = base.copy()
        try:
            out = decomp.decompress(raw)
        except zlib.error:
            at = depth + _bisect_error(base, raw)
            return self._reject("zlib-error", at)
        pos = node.out_pos + len(out)
        if self._expected is not None and pos > self._expected:
            return self._reject("size-exceeded", depth + len(raw))
        if self._stride is not None and out and \
                _bad_filter_byte(out, node.out_pos, self._stride):
            return self._reject("bad-filter-byte", depth + len(raw))
        if decomp.unused_data:
            return self._reject("data-after-stream-end", depth + len(raw))
        if decomp.eof and self._expected is not None and pos < self._expected:
            return self._reject("stream-ends-early", depth + len(raw))
        child.out_pos = pos
        child.checked = True
        self._attach_decomp(child, decomp)
        return None

    def _node_decomp(self, ctx: RepairContext, node: _Node):
        """Return the node's decompressor, rebuilding from the nearest
        snapshotted ancestor when evicted or lazy. Returns None if the
        chain inflates with an error (the path is then marked dead)."""
        if node.decomp is not None:
            return node.decomp
        path = []
        anc = node
        while anc.decomp is None:
            path.append(anc)
            anc = anc.parent
        decomp = anc.decomp.copy()
        pos = anc.out_pos
        bs = ctx.blocksize
        for nd in reversed(path):
            b = nd.block
            try:
                pos += len(decomp.decompress(
                    ctx.data[b * bs:(b + 1) * bs]))
            except zlib.error:
                nd.dead = True
                return None
            self.stats["blocks_refed"] += 1
            nd.out_pos = pos
        self._attach_decomp(node, decomp)
        return decomp

    def _attach_decomp(self, node: _Node, decomp) -> None:
        node.decomp = decomp
        lru = self._decomp_lru
        lru.append(node)
        if len(lru) > self._DECOMP_CACHE_CAP:
            old = lru.popleft()
            if old is not self._root:
                old.decomp = None

    def _full_stream_check(self, ctx: RepairContext,
                           blocks: Sequence[int]) -> Optional[Rejection]:
        """One clean inflate of head-state + interior + tail with all spec
        checks, including stream termination when the anchor proves this is
        the last IDAT. Run only on CRC-screened candidates."""
        bs = ctx.blocksize
        decomp = self._root.decomp.copy()
        pos = self._root.out_pos
        stride, expected = self._stride, self._expected
        fed = 0
        chunks_in = [ctx.data[s * bs:(s + c) * bs]
                     for s, c in to_runs(blocks)]
        chunks_in.append(ctx.data[ctx.next_chunk_start - ctx.back_size:
                                  ctx.next_chunk_start - 4])
        for raw in chunks_in:
            try:
                out = decomp.decompress(raw)
            except zlib.error:
                return Rejection("zlib-error", fed)
            row_start = pos
            pos += len(out)
            fed += len(raw)
            if expected is not None and pos > expected:
                return Rejection("size-exceeded", fed)
            if stride is not None and out and \
                    _bad_filter_byte(out, row_start, stride):
                return Rejection("bad-filter-byte", fed)
            if decomp.unused_data:
                return Rejection("data-after-stream-end", fed)
        if ctx.anchor_type and ctx.anchor_type != b"IDAT":
            # last IDAT: the stream must terminate exactly here
            if not decomp.eof:
                return Rejection("stream-not-terminated", fed)
            if expected is not None and pos != expected:
                return Rejection("wrong-final-size", fed)
        return None

    def _reject(self, reason: str, at_byte: int) -> Rejection:
        st = self.stats
        st["reject_count"] += 1
        st["reject_bytes_sum"] += at_byte
        if at_byte > st["reject_bytes_max"]:
            st["reject_bytes_max"] = at_byte
        if len(st["latency_sample"]) < self._LATENCY_SAMPLE_CAP:
            st["latency_sample"].append(at_byte)
        return Rejection(reason, at_byte)


class _Cursor:
    """Push/pop tree-search interface bound to one (fracture, anchor).

    push(run, fresh_run) extends the current position by candidate blocks;
    a rejection leaves the cursor unchanged, success must be balanced by
    pop(). try_complete(suffix) screens the completed candidate exactly via
    E2 combined CRC, then (rarely) verifies the stream end-to-end.
    """

    def __init__(self, validator: StreamValidator, ctx: RepairContext) -> None:
        self._v = validator
        self._ctx = ctx
        self._node = validator._root
        self._marks: list[_Node] = []
        # E2 precomputation: CRC and length of (pool-suffix + tail-data),
        # keyed by suffix length in blocks; built incrementally on demand
        self._suftail_crc: dict[int, int] = {}
        self._suftail_len: dict[int, int] = {}
        self._pool_suffix: list[int] | None = None

    # E2 tables ---------------------------------------------------------- #

    def _suffix_tables(self, suffix: Sequence[int], rest: int):
        ctx = self._ctx
        crcs, lens = self._suftail_crc, self._suftail_len
        if rest in crcs:
            return crcs[rest], lens[rest]
        bs = ctx.blocksize
        if 0 not in crcs:
            tail = ctx.data[ctx.next_chunk_start - ctx.back_size:
                            ctx.next_chunk_start - 4]
            crcs[0] = zlib.crc32(tail)
            lens[0] = len(tail)
        # build upward: prepend one block at a time
        known = max(k for k in crcs if k <= rest)
        for k in range(known + 1, rest + 1):
            b = suffix[len(suffix) - k]  # k-th block from the end
            raw = ctx.data[b * bs:(b + 1) * bs]
            crcs[k] = crc32_combine(zlib.crc32(raw), crcs[k - 1], lens[k - 1])
            lens[k] = lens[k - 1] + len(raw)
        return crcs[rest], lens[rest]

    # protocol ------------------------------------------------------------ #

    def push(self, run: Sequence[int],
             fresh_run: bool = True) -> Optional[Rejection]:
        v = self._v
        v.stats["pushes"] += 1
        node = self._node
        fresh = fresh_run
        for b in run:
            node, rej = v._advance(self._ctx, node, b, fresh)
            if rej is not None:
                return rej
            fresh = False
        self._marks.append(self._node)
        self._node = node
        return None

    def pop(self) -> None:
        self._node = self._marks.pop()

    def try_complete(self, suffix: Sequence[int]) -> Optional[Rejection]:
        """Exact completion screen from the current position."""
        v = self._v
        st = v.stats
        st["complete_checks"] += 1
        node = self._node
        rest = len(suffix)
        suf_crc, suf_len = self._suffix_tables(suffix, rest)
        total = crc32_combine(node.crc, suf_crc, suf_len)
        if total != self._ctx.stored_crc:
            st["crc_screen_rejects"] += 1
            return Rejection("crc-mismatch", None)
        # CRC-exact: verify the stream end-to-end (cheap at this rarity).
        # Under `strict` this is a second acceptance gate and the candidate
        # is pruned here rather than yielded; otherwise it is only counted.
        blocks = []
        n = node
        while n.block is not None:
            blocks.append(n.block)
            n = n.parent
        blocks.reverse()
        blocks.extend(suffix)
        rej = v._full_stream_check(self._ctx, blocks)
        if rej is not None:
            st["stream_anomalies"] += 1
            if v.strict:
                st["strict_rejects"] += 1
                return rej
        return None


def _bisect_error(base_decomp, raw: bytes) -> int:
    """Exact rejection latency: smallest prefix of `raw` that makes inflate
    fail when fed from a copy of `base_decomp`."""
    lo, hi = 1, len(raw)
    while lo < hi:
        mid = (lo + hi) // 2
        d = base_decomp.copy()
        try:
            d.decompress(raw[:mid])
        except zlib.error:
            hi = mid
        else:
            lo = mid + 1
    return lo


def make_validator(name: str, *, feed_budget: int = 65536,
                   min_reject_rate: float = 0.0,
                   strict: bool = False) -> Validator:
    if name == "crc":
        return CRCValidator()
    if name == "stream":
        return StreamValidator(feed_budget=feed_budget,
                               min_reject_rate=min_reject_rate,
                               strict=strict)
    raise ValueError(f"unknown validator {name!r}")


def read_be32(data, offset: int) -> int:
    return struct.unpack(">I", data[offset:offset + 4])[0]
