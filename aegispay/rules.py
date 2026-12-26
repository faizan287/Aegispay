"""Rule-based detection: known fraud patterns, checked in plain code.

Each topic function looks at one payment's facts and returns at most ONE finding, the most serious
that applies, so one problem is never counted twice. A finding has points, a reason a person can
read, and sometimes a minimum decision that no low score can override.

A blank fact (NaN) makes every comparison False, so a rule without data stays silent.
not_checked() reports those silent rules, because "not checked" must never look like "safe".

The points and limits are our judgement, set in POLICY so they can be changed, replayed and simulated.
"""
import math
from dataclasses import asdict, dataclass

MAX_POINTS = 60             # rules give up to 60 of the 100 points; the ML models give the other 40

POLICY = {
    "approval_limit": 100_000,
    "po_tolerance_pct": 5,        # freight and rounding put honest invoices a little over the PO
    "po_serious_pct": 25,
    "amount_high": 3,             # times the vendor's normal amount
    "amount_very_high": 6,
    "slow_rise": 1.7,             # recent payments, times the trusted normal (see baseline.py)
    "slow_rise_swings": 3,        # and this many times what the vendor's amounts normally jump around
    "busy_week": 3,               # times the vendor's normal week
    "new_vendor_payments": 3,     # fewer earlier payments than this = new vendor
    "new_vendor_large_share": 0.5,  # of the approval limit
    "recent_bank_days": 30,
}


@dataclass
class Finding:
    rule: str
    points: int
    reason: str
    minimum: str | None = None    # None, "HOLD" or "BLOCK"


def duplicate(f, p):
    if f["dup_exact"] == 1 and f["dup_same_bill"] == 1:
        return Finding("duplicate_exact", 60, "Same invoice number and same bill were already received", "BLOCK")
    if f["dup_similar"] == 1 and f["dup_same_bill"] == 1:
        return Finding("duplicate_edited", 45, "Same bill as an earlier invoice, with a slightly changed invoice number", "HOLD")
    if f["dup_same_bill"] == 1:
        return Finding("duplicate_renumbered", 35, "Same bill as an earlier invoice, under a different invoice number", "HOLD")
    if f["dup_exact"] == 1:                                # some vendors restart their numbering every year
        return Finding("duplicate_number", 25, "Invoice number was used before, but for a different bill", "HOLD")
    if f["dup_similar"] == 1:
        return Finding("similar_number", 10, "Invoice number is almost the same as an earlier one, but the bill is different")


def purchase_order(f, p):
    if f["po_wrong_vendor"] == 1:
        return Finding("po_wrong_vendor", 40, "Purchase order does not exist or belongs to another vendor", "HOLD")
    over = f["po_over_pct"]
    if over > p["po_tolerance_pct"]:
        why = f"Invoice is {over:.0f}% above its purchase order"
        if f["quantity_over_pct"] > p["po_tolerance_pct"]:
            why += f" (quantity {f['quantity_over_pct']:.0f}% higher than ordered)"
        elif f["price_over_pct"] > p["po_tolerance_pct"]:
            why += f" (unit price {f['price_over_pct']:.0f}% higher than agreed)"
        return Finding("po_mismatch", 35 if over > p["po_serious_pct"] else 20, why, "HOLD")
    if f["po_total_over_pct"] > p["po_tolerance_pct"] and f["dup_same_bill"] != 1:   # a duplicate explains it already
        return Finding("po_overbilled", 25, f"All invoices on this purchase order together are {f['po_total_over_pct']:.0f}% above it", "HOLD")
    if f["has_po"] == 0:
        return Finding("no_po", 10, "Invoice has no purchase order")


def splitting(f, p):
    if f["split_suspect"] == 1:
        return Finding("invoice_split", 30, f"{f['split_count']:.0f} invoices within 7 days are each under the approval limit "
                       f"but together {f['split_total_vs_limit']:.1f} times that limit", "HOLD")


def bank_account(f, p):
    contact = f["contact_changed_near_bank"] == 1
    age = f"{f['bank_age_days']:.0f} days ago" if not math.isnan(f["bank_age_days"]) else "recently"
    if f["bank_unknown"] == 1:
        return Finding("bank_unknown", 45, "Destination account is not registered for this vendor", "HOLD")
    if f["bank_shared"] == 1:
        return Finding("bank_shared", 40, "Destination account is also registered to another vendor", "HOLD")
    if f["bank_changed"] == 1 and f["bank_unverified"] == 1:
        if contact:
            return Finding("bank_takeover_pattern", 50, f"Bank account changed {age} and is not verified, "
                           "right after the vendor's phone or email changed", "HOLD")
        return Finding("bank_changed_unverified", 35, f"Bank account changed {age} and is not verified", "HOLD")
    if f["bank_changed"] == 1 and contact and f["bank_age_days"] < p["recent_bank_days"]:
        return Finding("bank_changed_with_contact", 20, f"Bank account changed {age}, right after the vendor's phone or email changed. "
                       "It is marked verified, but the check may have gone to the attacker", "HOLD")
    if f["bank_unverified"] == 1:
        return Finding("bank_never_verified", 10, "The vendor's bank account was never verified")


def amount(f, p):
    now, drift = f["amount_vs_recent"], f["drift_vs_trusted"]
    if now > p["amount_very_high"]:
        return Finding("amount_very_high", 25, f"Amount is {now:.1f} times this vendor's normal payment", "HOLD")
    if now > p["amount_high"]:
        return Finding("amount_high", 15, f"Amount is {now:.1f} times this vendor's normal payment")
    if drift > p["slow_rise"] and f["drift_vs_swing"] > p["slow_rise_swings"]:
        return Finding("slow_rise", 25, f"Payments have crept up: recent ones are {drift:.1f} times this vendor's trusted normal", "HOLD")


def paid_amount(f, p):
    if f["paid_vs_invoiced"] > 1.01:
        return Finding("paid_more_than_billed", 35, f"Payment is {100 * (f['paid_vs_invoiced'] - 1):.0f}% more than the invoice", "HOLD")


def frequency(f, p):
    if f["frequency_vs_normal"] > p["busy_week"] and f["payments_last_7d"] >= 3:
        return Finding("busy_week", 15, f"{f['payments_last_7d']:.0f} other payments for this vendor in 7 days, "
                       f"{f['frequency_vs_normal']:.1f} times its normal pace")


def timing(f, p):
    if f["odd_hour"] == 1:
        return Finding("odd_hour", 5, "Payment was requested between 9 PM and 5 AM")


def new_vendor(f, p):
    """Being new is not suspicious. Being new AND unverified, or new AND large, needs a person."""
    if f["history_count"] < p["new_vendor_payments"]:
        if f["vendor_kyc"] == 0:
            return Finding("new_vendor_unverified", 25, "New vendor whose identity is not verified", "HOLD")
        if f["amount"] > p["new_vendor_large_share"] * p["approval_limit"] and f["vendor_age_days"] < 90:
            return Finding("new_vendor_large", 15, "Large payment to a vendor registered less than 90 days ago", "HOLD")


# topic: (function, the facts it cannot work without)
TOPICS = {
    "duplicate invoice": (duplicate, ["dup_exact"]),
    "purchase order": (purchase_order, ["has_po"]),
    "invoice splitting": (splitting, ["split_suspect"]),
    "bank account": (bank_account, ["bank_unknown"]),
    "unusual amount": (amount, ["amount_vs_recent"]),
    "paid vs billed": (paid_amount, ["paid_vs_invoiced"]),
    "unusual frequency": (frequency, ["frequency_vs_normal"]),
    "unusual time": (timing, ["odd_hour"]),
    "new vendor": (new_vendor, ["vendor_kyc"]),
}


def run(facts, policy=None):
    """Findings for one payment (facts = one row of features.build), most serious first."""
    p = POLICY | (policy or {})
    found = [x for fn, _ in TOPICS.values() if (x := fn(facts, p))]
    return sorted(found, key=lambda x: ({"BLOCK": 0, "HOLD": 1, None: 2}[x.minimum], -x.points))


def not_checked(facts):
    """Topics that had no data for this payment. Never present these as passed."""
    return [t for t, (_, needs) in TOPICS.items() if any(math.isnan(facts[n]) for n in needs)]


def summary(findings):
    """Total points (capped) and the strictest minimum decision."""
    minimum = [x.minimum for x in findings]
    return min(sum(x.points for x in findings), MAX_POINTS), "BLOCK" if "BLOCK" in minimum else "HOLD" if "HOLD" in minimum else None


def run_all(features, policy=None):
    """Rule points and minimum decision for a whole feature table."""
    import pandas as pd
    rows = []
    for pid, f in zip(features.index, features.to_dict("records")):
        found = run(f, policy)
        points, minimum = summary(found)
        rows.append((pid, points, minimum, [asdict(x) for x in found]))
    return pd.DataFrame(rows, columns=["payment_id", "rule_points", "minimum", "findings"]).set_index("payment_id")
