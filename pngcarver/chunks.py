"""PNG chunk-type tables, ordering constraints, and IHDR parsing.

The ordering-constraint maps are transcribed from the PNG 1.2 specification
(section 5.6, chunk ordering rules) and cross-checked against the baseline
carver's signatures.h (Hilgert et al. 2019, fkie-cad/png-carving) so that
anchor candidate filtering matches the published tool.

The baseline indexes the 18 registered PNG 1.2 chunk types; extension types
(oFFs, eXIf, ...) can be added to CHUNK_TYPES later without touching the
rest of the pipeline.
"""
from __future__ import annotations

import struct
from dataclasses import dataclass

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"

_PNG12_TYPES: tuple[bytes, ...] = (
    b"IHDR", b"IEND", b"PLTE", b"IDAT",
    b"tRNS", b"gAMA", b"cHRM", b"sRGB", b"iCCP",
    b"iTXt", b"tEXt", b"zTXt",
    b"bKGD", b"pHYs", b"sBIT", b"sPLT", b"hIST", b"tIME",
)

# PLTE knowledge states (mirrors the baseline's PLTEset enum; the baseline
# never transitions to "without PLTE", so neither do we).
PLTE_UNKNOWN = 0
PLTE_SEEN = 1

_AFTER_IDAT_TEXT = frozenset({b"tIME", b"iTXt", b"tEXt", b"zTXt"})

# Allowed types for the chunk *following* a chunk of the given type, before
# PLTE has been seen (baseline: plteUnknown map).
_NEXT_PLTE_UNKNOWN: dict[bytes, frozenset[bytes]] = {
    b"IHDR": frozenset({b"PLTE", b"IDAT", b"cHRM", b"gAMA", b"iCCP", b"sBIT",
                        b"sRGB", b"bKGD", b"hIST", b"tRNS", b"pHYs", b"sPLT",
                        b"tIME", b"iTXt", b"tEXt", b"zTXt"}),
    b"PLTE": frozenset({b"IDAT", b"bKGD", b"hIST", b"tRNS", b"pHYs", b"sPLT",
                        b"tIME", b"iTXt", b"tEXt", b"zTXt"}),
    b"IDAT": frozenset({b"IDAT", b"IEND"}) | _AFTER_IDAT_TEXT,
    b"IEND": frozenset(),
    b"cHRM": frozenset({b"PLTE", b"IDAT", b"gAMA", b"iCCP", b"sBIT", b"sRGB",
                        b"bKGD", b"hIST", b"tRNS", b"pHYs", b"sPLT", b"tIME",
                        b"iTXt", b"tEXt", b"zTXt"}),
    b"gAMA": frozenset({b"PLTE", b"IDAT", b"cHRM", b"iCCP", b"sBIT", b"sRGB",
                        b"bKGD", b"hIST", b"tRNS", b"pHYs", b"sPLT", b"tIME",
                        b"iTXt", b"tEXt", b"zTXt"}),
    b"iCCP": frozenset({b"PLTE", b"IDAT", b"cHRM", b"gAMA", b"sBIT", b"sRGB",
                        b"bKGD", b"hIST", b"tRNS", b"pHYs", b"sPLT", b"tIME",
                        b"iTXt", b"tEXt", b"zTXt"}),
    b"sBIT": frozenset({b"PLTE", b"IDAT", b"cHRM", b"gAMA", b"iCCP", b"sRGB",
                        b"bKGD", b"hIST", b"tRNS", b"pHYs", b"sPLT", b"tIME",
                        b"iTXt", b"tEXt", b"zTXt"}),
    b"sRGB": frozenset({b"PLTE", b"IDAT", b"cHRM", b"gAMA", b"iCCP", b"sBIT",
                        b"bKGD", b"hIST", b"tRNS", b"pHYs", b"sPLT", b"tIME",
                        b"iTXt", b"tEXt", b"zTXt"}),
    b"bKGD": frozenset({b"IDAT", b"cHRM", b"gAMA", b"iCCP", b"sBIT", b"sRGB",
                        b"hIST", b"tRNS", b"pHYs", b"sPLT", b"tIME", b"iTXt",
                        b"tEXt", b"zTXt"}),
    b"hIST": frozenset({b"IDAT", b"cHRM", b"gAMA", b"iCCP", b"sBIT", b"sRGB",
                        b"bKGD", b"tRNS", b"pHYs", b"sPLT", b"tIME", b"iTXt",
                        b"tEXt", b"zTXt"}),
    b"tRNS": frozenset({b"IDAT", b"cHRM", b"gAMA", b"iCCP", b"sBIT", b"sRGB",
                        b"bKGD", b"hIST", b"pHYs", b"sPLT", b"tIME", b"iTXt",
                        b"tEXt", b"zTXt"}),
    b"pHYs": frozenset({b"PLTE", b"IDAT", b"cHRM", b"gAMA", b"iCCP", b"sBIT",
                        b"sRGB", b"bKGD", b"hIST", b"tRNS", b"sPLT", b"tIME",
                        b"iTXt", b"tEXt", b"zTXt"}),
    b"sPLT": frozenset({b"PLTE", b"IDAT", b"cHRM", b"gAMA", b"iCCP", b"sBIT",
                        b"sRGB", b"bKGD", b"hIST", b"tRNS", b"pHYs", b"sPLT",
                        b"tIME", b"iTXt", b"tEXt", b"zTXt"}),
    b"tIME": frozenset({b"PLTE", b"IDAT", b"IEND", b"cHRM", b"gAMA", b"iCCP",
                        b"sBIT", b"sRGB", b"bKGD", b"hIST", b"tRNS", b"pHYs",
                        b"sPLT", b"iTXt", b"tEXt", b"zTXt"}),
    b"iTXt": frozenset({b"PLTE", b"IDAT", b"IEND", b"cHRM", b"gAMA", b"iCCP",
                        b"sBIT", b"sRGB", b"bKGD", b"hIST", b"tRNS", b"pHYs",
                        b"sPLT", b"tIME", b"iTXt", b"tEXt", b"zTXt"}),
    b"tEXt": frozenset({b"PLTE", b"IDAT", b"IEND", b"cHRM", b"gAMA", b"iCCP",
                        b"sBIT", b"sRGB", b"bKGD", b"hIST", b"tRNS", b"pHYs",
                        b"sPLT", b"tIME", b"iTXt", b"tEXt", b"zTXt"}),
    b"zTXt": frozenset({b"PLTE", b"IDAT", b"IEND", b"cHRM", b"gAMA", b"iCCP",
                        b"sBIT", b"sRGB", b"bKGD", b"hIST", b"tRNS", b"pHYs",
                        b"sPLT", b"tIME", b"iTXt", b"tEXt", b"zTXt"}),
}

# Allowed next types once PLTE has been seen (baseline: withPLTE map).
_NEXT_WITH_PLTE: dict[bytes, frozenset[bytes]] = {
    b"IHDR": frozenset({b"PLTE", b"cHRM", b"gAMA", b"iCCP", b"sBIT", b"sRGB",
                        b"pHYs", b"sPLT", b"tIME", b"iTXt", b"tEXt", b"zTXt"}),
    b"PLTE": frozenset({b"IDAT", b"bKGD", b"hIST", b"tRNS", b"pHYs", b"sPLT",
                        b"tIME", b"iTXt", b"tEXt", b"zTXt"}),
    b"IDAT": frozenset({b"IDAT", b"IEND"}) | _AFTER_IDAT_TEXT,
    b"IEND": frozenset(),
    b"cHRM": frozenset({b"PLTE", b"gAMA", b"iCCP", b"sBIT", b"sRGB", b"pHYs",
                        b"sPLT", b"tIME", b"iTXt", b"tEXt", b"zTXt"}),
    b"gAMA": frozenset({b"PLTE", b"cHRM", b"iCCP", b"sBIT", b"sRGB", b"pHYs",
                        b"sPLT", b"tIME", b"iTXt", b"tEXt", b"zTXt"}),
    b"iCCP": frozenset({b"PLTE", b"cHRM", b"gAMA", b"sBIT", b"sRGB", b"pHYs",
                        b"sPLT", b"tIME", b"iTXt", b"tEXt", b"zTXt"}),
    b"sBIT": frozenset({b"PLTE", b"cHRM", b"gAMA", b"iCCP", b"sRGB", b"pHYs",
                        b"sPLT", b"tIME", b"iTXt", b"tEXt", b"zTXt"}),
    b"sRGB": frozenset({b"PLTE", b"cHRM", b"gAMA", b"iCCP", b"sBIT", b"pHYs",
                        b"sPLT", b"tIME", b"iTXt", b"tEXt", b"zTXt"}),
    b"bKGD": frozenset({b"IDAT", b"hIST", b"tRNS", b"pHYs", b"sPLT", b"tIME",
                        b"iTXt", b"tEXt", b"zTXt"}),
    b"hIST": frozenset({b"IDAT", b"bKGD", b"tRNS", b"pHYs", b"sPLT", b"tIME",
                        b"iTXt", b"tEXt", b"zTXt"}),
    b"tRNS": frozenset({b"IDAT", b"bKGD", b"hIST", b"pHYs", b"sPLT", b"tIME",
                        b"iTXt", b"tEXt", b"zTXt"}),
    b"pHYs": frozenset({b"PLTE", b"IDAT", b"cHRM", b"gAMA", b"iCCP", b"sBIT",
                        b"sRGB", b"bKGD", b"hIST", b"tRNS", b"sPLT", b"tIME",
                        b"iTXt", b"tEXt", b"zTXt"}),
    b"sPLT": frozenset({b"PLTE", b"IDAT", b"cHRM", b"gAMA", b"iCCP", b"sBIT",
                        b"sRGB", b"bKGD", b"hIST", b"tRNS", b"pHYs", b"sPLT",
                        b"tIME", b"iTXt", b"tEXt", b"zTXt"}),
    b"tIME": frozenset({b"PLTE", b"IDAT", b"IEND", b"cHRM", b"gAMA", b"iCCP",
                        b"sBIT", b"sRGB", b"bKGD", b"hIST", b"tRNS", b"pHYs",
                        b"sPLT", b"iTXt", b"tEXt", b"zTXt"}),
    b"iTXt": frozenset({b"PLTE", b"IDAT", b"IEND", b"cHRM", b"gAMA", b"iCCP",
                        b"sBIT", b"sRGB", b"bKGD", b"hIST", b"tRNS", b"pHYs",
                        b"sPLT", b"tIME", b"iTXt", b"tEXt", b"zTXt"}),
    b"tEXt": frozenset({b"PLTE", b"IDAT", b"IEND", b"cHRM", b"gAMA", b"iCCP",
                        b"sBIT", b"sRGB", b"bKGD", b"hIST", b"tRNS", b"pHYs",
                        b"sPLT", b"tIME", b"iTXt", b"tEXt", b"zTXt"}),
    b"zTXt": frozenset({b"PLTE", b"IDAT", b"IEND", b"cHRM", b"gAMA", b"iCCP",
                        b"sBIT", b"sRGB", b"bKGD", b"hIST", b"tRNS", b"pHYs",
                        b"sPLT", b"tIME", b"iTXt", b"tEXt", b"zTXt"}),
}


# --------------------------------------------------------------------------
# PNG Third Edition additions.
#
# The eighteen types above are those PNG 1.2 defines, which is what the
# baseline implements. The Third Edition defines seven more, all ancillary:
# eXIf, cICP, mDCV and cLLI carry colour and metadata, and acTL, fcTL and fdAT
# carry APNG animation.
#
# These tables do one job: they list the types whose surviving chunks are worth
# trying as anchors after a fracture. Every candidate they produce is then
# checked by the validator, so listing a type too freely costs only a failed
# attempt, while leaving one out loses recovery outright. The extension is
# therefore deliberately permissive rather than a faithful grammar: it places
# the four metadata chunks wherever the pre-IDAT ancillary group is already
# allowed, and allows the animation chunks and eXIf to follow image data.
#
# APNG sequence numbering is NOT modelled, and the frame-ordering rules are
# not enforced. That is out of scope in this version, with Adam7, and both are
# listed as follow-on work. Nothing here enforces correctness of the recovered
# file; the validator does that.
THIRD_EDITION_NEW: tuple[bytes, ...] = (
    b"eXIf", b"cICP", b"mDCV", b"cLLI", b"acTL", b"fcTL", b"fdAT",
)

_PRE_IDAT_NEW = frozenset({b"eXIf", b"cICP", b"mDCV", b"cLLI", b"acTL",
                           b"fcTL"})
_POST_IDAT_NEW = frozenset({b"eXIf", b"fcTL", b"fdAT"})

# The index the carver treats as "known": the twenty-five types the current
# specification defines. anchors.py takes its known set from here, so adding a
# type removes it from the unregistered-ancillary path of anchor_mode="any".
CHUNK_TYPES: tuple[bytes, ...] = _PNG12_TYPES + THIRD_EDITION_NEW


def _extend_for_third_edition() -> None:
    for table in (_NEXT_PLTE_UNKNOWN, _NEXT_WITH_PLTE):
        for key, allowed in list(table.items()):
            if key == b"IEND":
                continue                       # nothing may follow IEND
            extra = _POST_IDAT_NEW if key in (b"IDAT", b"fdAT") \
                else _PRE_IDAT_NEW | _POST_IDAT_NEW
            table[key] = allowed | extra
        # the new types as keys. A metadata chunk may be followed by whatever
        # may follow pHYs, which sits in the same zone; an animation chunk by
        # whatever may follow IDAT.
        pre_template = table.get(b"pHYs", frozenset())
        post_template = table.get(b"IDAT", frozenset())
        for t in THIRD_EDITION_NEW:
            if t in (b"fdAT",):
                table[t] = post_template | _POST_IDAT_NEW
            else:
                table[t] = (pre_template | _PRE_IDAT_NEW | _POST_IDAT_NEW
                            | {b"IEND"})


_extend_for_third_edition()


def allowed_next(chunk_type: bytes, plte_state: int) -> frozenset[bytes]:
    """Allowed types for the chunk following one of `chunk_type`."""
    table = _NEXT_WITH_PLTE if plte_state == PLTE_SEEN else _NEXT_PLTE_UNKNOWN
    return table.get(chunk_type, frozenset())


def is_valid_type(t: bytes) -> bool:
    return len(t) == 4 and all(65 <= b <= 90 or 97 <= b <= 122 for b in t)


# IHDR color types -> channel count
_CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}


@dataclass(frozen=True)
class IHDR:
    width: int
    height: int
    bit_depth: int
    color_type: int
    compression: int
    filter_method: int
    interlace: int

    @property
    def channels(self) -> int:
        return _CHANNELS[self.color_type]

    @property
    def stride(self) -> int:
        """Bytes per scanline including the leading filter byte."""
        return 1 + (self.width * self.channels * self.bit_depth + 7) // 8

    @property
    def expected_raw_size(self) -> int:
        """Exact decompressed IDAT stream size (non-interlaced)."""
        return self.height * self.stride


def parse_ihdr(payload: bytes) -> IHDR:
    if len(payload) != 13:
        raise ValueError(f"IHDR payload must be 13 bytes, got {len(payload)}")
    w, h, bd, ct, cm, fm, il = struct.unpack(">IIBBBBB", payload)
    if ct not in _CHANNELS:
        raise ValueError(f"invalid color type {ct}")
    return IHDR(w, h, bd, ct, cm, fm, il)
