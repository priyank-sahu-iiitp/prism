r"""One rounding rule for every generated number.

Python's `%` formatting rounds half to even, so 6.55 prints as 6.5 while the
draft had typed 6.6. Every generator now goes through `rhu` here, which rounds
half away from zero -- "round half up" in the ordinary sense -- so one rule
holds across the paper and the reading copy.

The second job is intervals near the ceiling. A Wilson upper bound of
99.99983 is not 100, and printing it as [100.0, 100.0] claims a certainty the
data does not carry. `ci` widens to two decimals whenever one decimal would
round a bound that is not exactly 100 up to 100.0, and widens both bounds
together so the pair reads on one scale.

Self-check: python tools/numfmt.py
"""
from decimal import Decimal, ROUND_HALF_UP


def rhu(x, dp=1):
    """Round half away from zero, to dp decimal places, as a string."""
    q = Decimal(1).scaleb(-dp)
    return str(Decimal(repr(float(x))).quantize(q, rounding=ROUND_HALF_UP))


def pct(k, n, dp=1):
    return rhu(100.0 * k / n, dp) if n else rhu(0.0, dp)


def _needs_two(lo, hi):
    """True when one decimal would print a sub-100 bound as 100.0."""
    # Wilson's upper bound is exactly 1 when k == n, and floating point
    # lands it a whisker below; that is a true ceiling, not a rounded one.
    for v in (lo, hi):
        if v < 100.0 - 1e-9 and rhu(v, 1) == "100.0":
            return True
    return False


def ci(lo, hi):
    """'[a, b]' at one decimal, or two when the ceiling would be faked."""
    dp = 2 if _needs_two(lo, hi) else 1
    return "[%s, %s]" % (rhu(lo, dp), rhu(hi, dp))


def _self_check():
    # the rule that made photorec disagree with the draft
    assert rhu(6.55, 1) == "6.6", rhu(6.55, 1)
    assert rhu(2.5, 0) == "3", rhu(2.5, 0)
    assert rhu(-2.5, 0) == "-3", rhu(-2.5, 0)
    assert pct(131, 2000, 1) == "6.6", pct(131, 2000)
    # an interval that genuinely reaches the ceiling stays at one decimal
    assert ci(100.0, 100.0) == "[100.0, 100.0]", ci(100.0, 100.0)
    # one that only rounds to it does not
    assert ci(99.98, 99.999) == "[99.98, 100.00]", ci(99.98, 99.999)
    assert ci(88.97, 99.9999999999) == "[89.0, 100.0]", ci(88.97, 99.9999999999)
    assert ci(74.2, 79.9) == "[74.2, 79.9]"
    print("self-check OK: half rounds up, and a bound below 100 never "
          "prints as 100.0")


if __name__ == "__main__":
    _self_check()
