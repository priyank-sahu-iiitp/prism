r"""Code names to plain words, in one place, for every table generator.

A first-year engineering student has to be able to read the tables, so a
scenario called `2_frags_1st_missing_end_2nd_missing_start` has to appear as
"2 pieces; end of piece 1 and start of piece 2 overwritten". The code, the
file names and the record fields keep their own names; only the printed text
changes, and it changes here so that two tables cannot disagree about the
same scenario.

Scenario pattern: "[number] pieces; [what is overwritten]; [order]", with the
order clause dropped where the pieces are in order, since that is the
unremarkable case.

Self-check: python tools/plainwords.py --self-check
"""
import re
import sys

# Scenario code name -> plain description. Every destructive reference
# scenario the campaign carved is listed; an unknown name is a hard error
# rather than a silent passthrough, so a new scenario cannot reach a table
# still wearing its code name.
SCENARIOS = {
    "2_frags_1st_missing_end_2nd_missing_start":
        "2 pieces; end of piece 1 and start of piece 2 overwritten",
    "2_frags_1st_missing_end_2nd_missing_start_with_filler":
        "2 pieces; end of piece 1 and start of piece 2 overwritten; "
        "filler between",
    "2_frags_1st_missing_end_2nd_non_sequential":
        "2 pieces; end of piece 1 overwritten; shuffled",
    "2_frags_1st_missing_end_with_filler":
        "2 pieces; end of piece 1 overwritten; filler between",
    "2_frags_2nd_missing_start_in_between_1st":
        "2 pieces; start of piece 2 overwritten; piece 2 sits inside piece 1",
    "2_frags_intertwined_2nd_end_missing":
        "2 pieces; end of piece 2 overwritten; pieces interleaved",
    "2_frags_missing_end":
        "2 pieces; end overwritten",
    "3_frags_missing_end":
        "3 pieces; end overwritten",
    "3_frags_missing_end_non_sequential":
        "3 pieces; end overwritten; shuffled",
    "3_frags_missing_middle":
        "3 pieces; middle overwritten",
    "3_frags_missing_middle_non_sequential":
        "3 pieces; middle overwritten; shuffled",
    # derived corpus
    "3frag_missing_end": "3 pieces; end overwritten",
    "3frag_missing_middle": "3 pieces; middle overwritten",
    "4frag_reorder": "shuffled into 4 pieces",
    "3frag_missing_middle_reorder": "3 pieces; middle overwritten; shuffled",
}

# Corpus code name -> the one plain name every table uses, T1 and A1
# included, so no table shows a code name and no two tables disagree.
CORPORA = {
    "reference-reorder": "Reference set, shuffled",
    "reference-destructive": "Reference set, overwritten",
    "derived-reorder": "Real PNGs, shuffled",
    "derived-destructive": "Real PNGs, overwritten",
    "extension": "Extended set (4--6 pieces)",
    "chunkcount": "Block-count test set (held out)",
    "real": "Real PNGs, in order with filler",
    "alloc-512": "Cluster-size test, 512 B",
    "alloc-4096": "Cluster-size test, 4 KiB",
    "alloc-8192": "Cluster-size test, 8 KiB",
    "alloc-16384": "Cluster-size test, 16 KiB",
    "alloc-32768": "Cluster-size test, 32 KiB",
    "alloc-65536": "Cluster-size test, 64 KiB",
}

# What each set is for, in plain words, for T1's last column.
PURPOSE = {
    "reference-reorder": "every byte is still on the disk, only out of order",
    "reference-destructive": "part of each file has been overwritten",
    "extension": "does recovery hold when a file is in more pieces?",
    "derived-reorder": "the same question on files real software wrote",
    "derived-destructive": "overwritten data in files real software wrote",
    "chunkcount": "held back while the rule was built, never used to fit it",
    "real": "real PNGs end to end, in order, with filler between the pieces",
    "alloc-512": "does the filesystem block size change the result?",
    "alloc-4096": "does the filesystem block size change the result?",
    "alloc-8192": "does the filesystem block size change the result?",
    "alloc-16384": "does the filesystem block size change the result?",
    "alloc-32768": "does the filesystem block size change the result?",
    "alloc-65536": "does the filesystem block size change the result?",
}


def purpose(name):
    """Why a corpus exists, in plain words; unknown names stop the build."""
    if name in PURPOSE:
        return PURPOSE[name]
    raise KeyError("no plain purpose for corpus %r -- add it to "
                   "tools/plainwords.py" % name)


def corpus(name):
    """Plain name of a corpus; unknown names stop the build."""
    if name in CORPORA:
        return CORPORA[name]
    raise KeyError("no plain name for corpus %r -- add it to "
                   "tools/plainwords.py" % name)


# Column heading and cell term -> plain wording.
TERMS = {
    "ground-truth files": "original files",
    "ground truth files": "original files",
    "disk images": "test disks",
    "scanline": "image row",
    "Files with rows": "Files partly recovered",
    "Mean scan.": "Avg. rows recovered (\\%)",
    "Median scan.": "Median rows recovered (\\%)",
    "False pos.": "Wrong outputs",
    "cmpl.": "Fully recovered",
    "Complete": "Fully recovered",
    "Cap stops": "Stopped: memory limit",
    "Budget stops": "Stopped: time limit",
    "ran to completion": "finished normally",
    "stopped at the time budget": "stopped: time limit",
    "stopped at the memory cap": "stopped: memory limit",
    "Images": "Test disks",
    "Images with FP": "Disks with wrong outputs",
    "FP outputs": "Wrong outputs",
    "FP per image": "Wrong outputs per disk",
    "FP recorded": "Wrong outputs: actual",
    "FP kept": "Wrong outputs: if withheld",
    "FP removed": "Wrong outputs: removed",
    "Complete lost": "Full recoveries lost",
    "Partial lost": "Partial recoveries lost",
    "Images withheld": "Disks affected",
    "False positives": "Wrong outputs",
    "Emission": "Rule",
    "% exact": "% correct",
    "pixel-exact": "correct",
    "All six units": "All six cluster sizes",
    "Correct sync": "Restart at the right point",
    "False sync": "Restart at a wrong point",
    "Emits": "Gives rows",
    "Abstains": "Gives nothing",
    "Rows emitted": "Rows output",
    "Inexact": "Wrong rows",
    "Restarts that emit": "Restarts that gave rows",
    "Data chunks": "Data blocks (IDAT) in the file",
    "End gone": "End overwritten",
    "Middle gone": "Middle overwritten",
    "Unit": "Cluster size",
    "Slice": "Test set",
    "Cand.": "Orderings tried",
    "Screens": "Quick checks",
    "Reached": "Reached the damage",
    "Accepted": "Restart found",
    "Budget spent": "Ran out of time",
    "Hole": "Middle overwritten",
    "Header": "Start (header) overwritten",
}

# Emission rule code name -> what the rule actually does.
RULES = {
    "legacy": "Old rule (all rows)",
    "runs": "PRISM rule (all clean rows)",
    "suffix": "Strict rule (clean rows at the end only)",
}

# Oracle configuration label -> plain wording.
ORACLE = {
    "Checksum oracle, 3 fragments allowed":
        "Check by CRC only (prior method), up to 3 pieces",
    "Checksum oracle, 4 fragments allowed":
        "Check by CRC only (prior method), up to 4 pieces",
    "Stream oracle, acceptance screening only":
        "PRISM without early rejection",
    "Stream oracle, with early rejection":
        "PRISM: decompress while building, reject early",
}


def scenario(name):
    """Plain description of a scenario, or a hard error if unknown."""
    if name in SCENARIOS:
        return SCENARIOS[name]
    raise KeyError("no plain wording for scenario %r -- add it to "
                   "tools/plainwords.py rather than printing the code name"
                   % name)


def term(name):
    """Plain wording for a column heading or cell term; strict on purpose.

    A generator asking for a term it has not registered is a table about to
    print jargon, so this raises rather than passing the jargon through.
    """
    if name in TERMS:
        return TERMS[name]
    raise KeyError("no plain wording for term %r -- add it to "
                   "tools/plainwords.py" % name)


def rule(name):
    return RULES.get(name, name)


def oracle(label):
    return ORACLE.get(label, label)


def grp(n):
    """Thousands separators, LaTeX-safe. 1315 -> 1{,}315."""
    return "{:,}".format(int(n)).replace(",", "{,}")


def pct1(x):
    """One decimal, half up, for a value already in per cent."""
    from decimal import Decimal, ROUND_HALF_UP
    return str(Decimal(repr(float(x))).quantize(Decimal("0.1"),
                                                rounding=ROUND_HALF_UP))


def plural(n, one, many=None):
    """'1 disk' rather than '1 disks'."""
    return "%s %s" % (grp(n), one if int(n) == 1 else (many or one + "s"))


def self_check():
    assert scenario("3_frags_missing_middle_non_sequential") == \
        "3 pieces; middle overwritten; shuffled"
    # a scenario in order does not carry an order clause
    assert "shuffled" not in scenario("3_frags_missing_middle")
    assert "; " in scenario("2_frags_missing_end")
    # an unknown scenario must stop the build, not leak a code name
    try:
        scenario("9_frags_something_new")
    except KeyError:
        pass
    else:
        raise AssertionError("unknown scenario passed through")
    assert rule("runs").startswith("PRISM rule")
    assert rule("legacy") == "Old rule (all rows)"
    assert grp(1315) == "1{,}315" and grp(7) == "7"
    # half up, not Python's half even
    assert pct1(70.65) == "70.7", pct1(70.65)
    assert pct1(0.05) == "0.1", pct1(0.05)
    assert term("ran to completion") == "finished normally"
    try:
        term("not-a-term")
    except KeyError:
        pass
    else:
        raise AssertionError("unregistered term passed through")
    assert plural(1, "disk") == "1 disk"
    assert plural(24, "disk") == "24 disks"
    assert oracle("Stream oracle, with early rejection").startswith("PRISM:")
    assert corpus("alloc-512") == "Cluster-size test, 512 B"
    try:
        corpus("not-a-corpus")
    except KeyError:
        pass
    else:
        raise AssertionError("unknown corpus passed through")
    # every corpus with a plain name also has a plain purpose, so T1 cannot
    # print a name with an empty reason beside it
    assert set(PURPOSE) == set(CORPORA), set(CORPORA) ^ set(PURPOSE)
    try:
        purpose("not-a-corpus")
    except KeyError:
        pass
    else:
        raise AssertionError("unknown purpose passed through")
    print("self-check OK: a scenario in order carries no order clause, an "
          "unknown scenario stops the build instead of printing its code "
          "name, rounding is half up, and one disk is not one disks")
    return 0


if __name__ == "__main__":
    if "--self-check" in sys.argv:
        sys.exit(self_check())
    for k in sorted(SCENARIOS):
        print("%-52s %s" % (k, SCENARIOS[k]))
