"""CRC32 combination over GF(2) (E2).

crc32_combine(crc1, crc2, len2) returns the CRC of the concatenation of two
byte sequences given their individual CRCs, in O(log len2) — the classic
zlib trick. We additionally cache the combination operator per len2, since
the carver combines against a small set of suffix lengths millions of
times: after the first call for a given len2, combining costs one 32-step
matrix application (~µs).
"""
from __future__ import annotations

_POLY = 0xEDB88320


def _matrix_times(mat: list[int], vec: int) -> int:
    s = 0
    i = 0
    while vec:
        if vec & 1:
            s ^= mat[i]
        vec >>= 1
        i += 1
    return s


def _matrix_square(mat: list[int]) -> list[int]:
    return [_matrix_times(mat, mat[i]) for i in range(32)]


def _power_matrices() -> list[list[int]]:
    """ops[k] = CRC operator for appending 2^k zero *bytes*."""
    odd = [0] * 32
    odd[0] = _POLY
    row = 1
    for i in range(1, 32):
        odd[i] = row
        row <<= 1
    even = _matrix_square(odd)   # 2 zero bits
    odd2 = _matrix_square(even)  # 4 zero bits
    one_byte = _matrix_square(odd2)  # 8 zero bits = 1 zero byte
    ops = [one_byte]
    for _ in range(1, 64):
        ops.append(_matrix_square(ops[-1]))
    return ops


_OPS = _power_matrices()
_LEN_CACHE: dict[int, list[int]] = {}


def _operator_for(len2: int) -> list[int]:
    mat = _LEN_CACHE.get(len2)
    if mat is not None:
        return mat
    # identity
    mat = [1 << i for i in range(32)]
    n, k = len2, 0
    while n:
        if n & 1:
            mat = [_matrix_times(_OPS[k], mat[i]) for i in range(32)]
        n >>= 1
        k += 1
    _LEN_CACHE[len2] = mat
    return mat


def crc32_combine(crc1: int, crc2: int, len2: int) -> int:
    """CRC32 of A+B given crc1=CRC(A), crc2=CRC(B), len2=len(B)."""
    if len2 == 0:
        return crc1
    return _matrix_times(_operator_for(len2), crc1) ^ crc2
