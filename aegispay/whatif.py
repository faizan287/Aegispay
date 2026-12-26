"""What-If: how would the decision change if a check were done, or a policy were different?

It works on copies. The payment, its assessment and the audit log are never touched.
Only real checks can be simulated. There is deliberately no "lower the amount": that would teach
people how to slip a payment past the firewall.
"""
import math

import pandas as pd

from .risk import POLICY, assess

# check: (question for the reviewer, facts it settles, needs a safe contact)
CHECKS = {
    "bank_confirmed": ("The vendor confirmed the bank account",
                       dict(bank_unknown=0, bank_changed=0, bank_unverified=0, bank_first_use=0, contact_changed_near_bank=0), True),
    "identity_confirmed": ("The vendor's identity was verified", dict(vendor_kyc=1), False),
    "order_corrected": ("The difference with the purchase order was explained and approved",
                        dict(has_po=1, po_wrong_vendor=0, po_over_pct=0, po_total_over_pct=0, price_over_pct=0, quantity_over_pct=0), False),
    "not_a_duplicate": ("Confirmed as a separate bill", dict(dup_exact=0, dup_similar=0, dup_same_bill=0), False),
    "split_approved": ("The combined total was approved at the higher level", dict(split_suspect=0), False),
    "amount_confirmed": ("Someone other than the requester checked the amount against what was delivered", dict(amount_vs_recent=1, amount_vs_old=1, amount_vs_trusted=1, drift_vs_trusted=1, drift_vs_swing=0), False),
}


# What makes a check worth offering: a real doubt that it would settle.
DOUBT = {
    "bank_confirmed": lambda f: f["bank_unknown"] == 1 or f["bank_unverified"] == 1 or f["contact_changed_near_bank"] == 1,
    "identity_confirmed": lambda f: f["vendor_kyc"] == 0,
    "order_corrected": lambda f: f["has_po"] == 0 or f["po_wrong_vendor"] == 1 or max_known(f, "po_over_pct", "po_total_over_pct") > 0,
    "not_a_duplicate": lambda f: f["dup_exact"] == 1 or f["dup_similar"] == 1 or f["dup_same_bill"] == 1,
    "split_approved": lambda f: f["split_suspect"] == 1,
    "amount_confirmed": lambda f: max_known(f, "amount_vs_recent", "amount_vs_old", "drift_vs_trusted") > 1.5,
}


def max_known(f, *names):
    return max((f[n] for n in names if not math.isnan(f[n])), default=0)


def relevant(facts):
    """The checks that would settle a doubt about this payment."""
    return [c for c, doubt in DOUBT.items() if doubt(facts)]


def simulate(facts, model=None, checks=(), policy=None, base_policy=None, safe_contact=None, limit_facts=None):
    """facts: one row of features. Returns (before, after, what changed).
    policy: only the settings to change. safe_contact: the result of channels.confirm(), required for bank_confirmed.
    limit_facts: the facts from replay.with_limit(), required when the approval limit changes, because the limit
    decides which invoices count as split."""
    if unknown := set(checks) - set(CHECKS):
        raise ValueError(f"Unknown checks: {sorted(unknown)}")
    if unknown := set(policy or {}) - set(POLICY):
        raise ValueError(f"Unknown policy settings: {sorted(unknown)}")
    if any(CHECKS[c][2] for c in checks) and not (safe_contact and safe_contact.get("safe")):
        raise ValueError("The bank account can only be confirmed through a safe contact.")
    old_policy = POLICY | (base_policy or {})
    new_policy = old_policy | (policy or {})
    if new_policy["approval_limit"] != old_policy["approval_limit"] and limit_facts is None:
        raise ValueError("Changing the approval limit needs limit_facts from replay.with_limit().")
    base, new = dict(facts), dict(limit_facts or facts)
    for c in checks:
        new.update({k: float(v) for k, v in CHECKS[c][1].items() if c != "order_corrected" or not math.isnan(new[k]) or k == "has_po"})
        if c == "bank_confirmed" and not math.isnan(new["vendor_age_days"]):
            new["bank_age_days"] = new["vendor_age_days"]          # its newness is explained, so it no longer counts against the vendor
    before = run(base, model, old_policy)
    after = run(new, model, new_policy, before if checks else None)
    was, now = {f["reason"] for f in before["findings"]}, {f["reason"] for f in after["findings"]}
    return before, after, {"score_change": after["score"] - before["score"], "settled": sorted(was - now), "new": sorted(now - was)}


def run(facts, model, policy, before=None):
    prob = odd = None
    if model is not None:
        row = pd.DataFrame([facts])
        prob, odd = float(model.probability(row)[0]), float(model.anomaly(row)[0])
        if before:                                        # passing a check can never make a payment look stranger
            odd = min(odd, before["anomaly"])
    return assess(facts, prob, odd, policy).as_dict() | {"probability": prob, "anomaly": odd}
