"""Pluggable candidate enumerators for repairing a broken chunk.

Each generator enumerates ways to fill the broken chunk's interior with
`n` blocks drawn from `avail` — the ordered pool of available (unused)
block numbers lying between the chunk head and the candidate end anchor.
Candidates are yielded as lists of block numbers in logical (file) order.

The three generators mirror the baseline's escalating rounds:

  bifragment        SimpleBlockGenerator: k blocks from the front of the
                    pool + (n-k) from the back — a single cut inside the
                    chunk (round 1).
  displaced_middle  AdvancedSlidingWindowBlockGenerator: front f + a window
                    of w consecutive pool blocks sliding in between + back b
                    — one displaced middle fragment (round 2).
  multirun          generalization of the brute-force round: the interior is
                    any in-order composition of up to `max_runs` runs of
                    consecutive pool blocks (round 3).

Generators enumerate, validators decide: `multirun` accepts an optional
`prefix_filter` callback invoked after each appended run; returning a
rejection prunes the whole subtree. The CRC validator has no prefix power
(returns None), reproducing the baseline's blind search; the Phase-2 stream
validator will prune here.
"""
from __future__ import annotations

from typing import Callable, Iterator, Optional, Sequence

PrefixFilter = Callable[[Sequence[int]], Optional[object]]


def to_runs(blocks: Sequence[int]) -> list[tuple[int, int]]:
    """Merge a block-number list into (start_block, count) runs."""
    runs: list[tuple[int, int]] = []
    for b in blocks:
        if runs and runs[-1][0] + runs[-1][1] == b:
            runs[-1] = (runs[-1][0], runs[-1][1] + 1)
        else:
            runs.append((b, 1))
    return runs


def iter_bifragment(avail: Sequence[int], n: int, **_) -> Iterator[list[int]]:
    """k pool-front blocks + (n-k) pool-back blocks, k = n..0."""
    if n == 0:
        yield []
        return
    size = len(avail)
    if n > size:
        return
    avail = list(avail)
    for k in range(min(n, size), -1, -1):
        m = n - k
        if k + m > size:
            continue  # front and back slices would overlap
        yield avail[:k] + (avail[size - m:] if m else [])


def iter_displaced_middle(avail: Sequence[int], n: int, **_) -> Iterator[list[int]]:
    """front f + sliding window w + back b with f + w + b = n, w = n..1."""
    if n == 0:
        yield []
        return
    size = len(avail)
    if n > size:
        return
    avail = list(avail)
    for w in range(n, 0, -1):
        rem = n - w
        for f in range(0, rem + 1):
            b = rem - f
            mid = avail[f:size - b]
            front = avail[:f]
            back = avail[size - b:] if b else []
            for i in range(0, len(mid) - w + 1):
                yield front + mid[i:i + w] + back


def iter_multirun(avail: Sequence[int], n: int, *, max_runs: int = 3,
                  prefix_filter: PrefixFilter | None = None,
                  **_) -> Iterator[list[int]]:
    """Prefix run + up to (max_runs - 2) free runs + suffix run.

    The baseline's physical fragmentation model, generalized: the chunk
    head continues into the pool prefix (the blocks physically following
    the head), the anchor tail is preceded by the pool suffix, and any
    displaced middle fragments are free runs in between. Runs are separated
    by at least one skipped pool element (canonical form).

    `prefix_filter` (E1) is a push/pop cursor; free runs are extended one
    block per push so the cursor advances incrementally, and a rejected
    push prunes every longer extension of that run. The suffix length is
    always `remaining` at completion time — it is derived, not enumerated.
    """
    if n == 0:
        yield []
        return
    size = len(avail)
    if n > size:
        return
    avail = list(avail)
    cursor = prefix_filter
    max_free = max(max_runs - 2, 0)
    prefix: list[int] = []

    def free_runs(lo: int, remaining: int,
                  runs_left: int) -> Iterator[list[int]]:
        """Place a free run starting at pool index >= lo; complete the
        composition with the forced pool-suffix (or further free runs)."""
        for s in range(lo, size):
            if size - s < remaining:
                break
            pushed = 0
            max_len = min(remaining, size - s)
            for run_len in range(1, max_len + 1):
                b = avail[s + run_len - 1]
                if cursor is not None and \
                        cursor.push((b,), run_len == 1) is not None:
                    break
                pushed += 1
                prefix.append(b)
                rest = remaining - run_len
                if rest == 0:
                    if cursor is None or cursor.try_complete(()) is None:
                        yield list(prefix)
                    break  # run consumed everything; longer is impossible
                end = s + run_len - 1
                if size - rest >= end + 2:
                    # complete with the forced suffix (gap of >= 1 element)
                    suffix = avail[size - rest:]
                    if cursor is None or cursor.try_complete(suffix) is None:
                        yield prefix + suffix
                if runs_left > 1:
                    yield from free_runs(end + 2, rest, runs_left - 1)
            if pushed:
                del prefix[len(prefix) - pushed:]
                if cursor is not None:
                    for _ in range(pushed):
                        cursor.pop()

    for f in range(min(n, size), -1, -1):
        head = avail[:f]
        if cursor is not None and f and cursor.push(head) is not None:
            continue
        prefix[:] = head
        try:
            rem = n - f
            if rem == 0:
                if cursor is None or cursor.try_complete(()) is None:
                    yield list(head)
                continue
            if size - rem >= f + 1:
                # bifragment-style: prefix + forced suffix, no free runs
                suffix = avail[size - rem:]
                if cursor is None or cursor.try_complete(suffix) is None:
                    yield head + suffix
            if max_free:
                yield from free_runs(f + 1, rem, max_free)
        finally:
            if cursor is not None and f:
                cursor.pop()


GENERATORS = {
    "bifragment": iter_bifragment,
    "displaced_middle": iter_displaced_middle,
    "multirun": iter_multirun,
}

# Generator escalation per repair round, mirroring the baseline:
# round 1 = SimpleBlockGenerator; round 2 adds the sliding window; round 3
# adds the brute-force composition search.
ROUND_PLAN: dict[int, tuple[str, ...]] = {
    0: (),
    1: ("bifragment",),
    2: ("bifragment", "displaced_middle"),
    3: ("bifragment", "displaced_middle", "multirun"),
}
