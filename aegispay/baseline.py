"""Poison-safe learning: what is a normal payment for this vendor?

A system that learns from everything can be taught that fraud is normal: raise the invoices a little each time
and "normal" follows. So the trusted normal obeys three rules:

1. Only trusted payments teach it. Refused ones, and extreme ones, are ignored.
2. It moves slowly: at most MAX_MOVE per 30 days, however many payments arrive.
3. It starts from the vendor's first payments, so a fast climb leaves a gap that keeps growing.

Honest vendors whose prices grow more slowly than MAX_MOVE are followed and stay unflagged.
"""
import numpy as np

START = 5               # the first payments set the starting point (at least 3 are needed)
RECENT_FEW = 3          # typical = the middle one of the last 3, so one odd payment changes nothing
MAX_MOVE = .10          # 10% per 30 days
MAX_GAP_DAYS = 60       # a long silence does not earn a big jump
EXTREME = 2.5           # payments above this many times normal never teach


def usual_swing(paid):
    """How much this vendor's typical amount moves by chance (standard deviation, in logs).

    Measured on the jumps between consecutive payments. A slow rise makes only small jumps, so a fraudster
    cannot widen the allowance by raising invoices a little each time."""
    paid = paid[paid > 0]
    if len(paid) < 5:
        return np.nan
    one = np.median(np.abs(np.diff(np.log(paid)))) / .954   # .954 = typical jump between two draws of spread 1
    return max(.67 * one, .05)                              # the middle one of 3 payments swings .67 as much as one


def trusted_normal(paid, when, refused=None):
    """The trusted normal AFTER each payment (payments in time order). NaN until there are 3 payments to learn from."""
    out, learned, normal, last = np.full(len(paid), np.nan), [], np.nan, None
    for i, amount in enumerate(paid):
        if np.isnat(when[i]):                             # an invoice nobody has asked to pay yet
            break
        usable = amount > 0 and not (refused is not None and refused[i])
        if usable and (np.isnan(normal) or amount <= EXTREME * normal):
            learned.append(amount)
            if len(learned) <= START:
                if len(learned) >= 3:
                    normal = float(np.median(learned))
            else:
                days = min((when[i] - last) / np.timedelta64(1, "D"), MAX_GAP_DAYS)
                step = (1 + MAX_MOVE) ** (days / 30)
                normal = float(np.clip(np.median(learned[-RECENT_FEW:]), normal / step, normal * step))
            last = when[i]
        out[i] = normal
    return out
