"""Explain a decision in words a finance employee can check.

Three kinds of statement, kept apart because they are worth different amounts:
* evidence  - rule findings. Facts anyone can check on the documents.
* fraud     - which facts pushed XGBoost's estimate up or down (TreeSHAP values).
* unusual   - which facts make the payment strange to the Isolation Forest.

The last two explain what the MODELS did. They are not proof of fraud.
"""
import math

import numpy as np
import pandas as pd
import xgboost as xgb

from .models import FOREST_FACTS

yes_no = lambda yes, no: lambda v: yes if v == 1 else no
over = lambda what: lambda v: f"{what} is {abs(v):.0f}% {'above' if v > 0 else 'below'} the order" if abs(v) >= .5 else f"{what} matches the order"
times = lambda what: lambda v: f"Amount is {v:.1f} times {what}"
plural = lambda n, word: f"{n:.0f} {word}{'' if round(n) == 1 else 's'}"

SAY = {
    "amount": lambda v: f"Payment amount is {v:,.0f}",
    "amount_vs_recent": times("the vendor's recent normal"),
    "amount_vs_old": times("the vendor's normal from over 90 days ago"),
    "amount_vs_trusted": times("the vendor's trusted normal"),
    "drift_vs_trusted": lambda v: f"Recent payments are {v:.1f} times the vendor's trusted normal",
    "drift_vs_swing": lambda v: f"The rise is {max(v, 0):.1f} times what this vendor's amounts normally jump around",
    "paid_vs_invoiced": lambda v: "Payment equals the invoice" if abs(v - 1) < .005 else f"Payment is {v:.0%} of the invoice",
    "history_count": lambda v: f"Vendor has {plural(v, 'earlier payment')}",
    "vendor_age_days": lambda v: f"Vendor was registered {plural(v, 'day')} ago",
    "vendor_kyc": yes_no("Vendor identity is verified", "Vendor identity is not verified"),
    "payments_last_7d": lambda v: f"{plural(v, 'other payment')} for this vendor in the last 7 days",
    "frequency_vs_normal": lambda v: f"Payment pace is {v:.1f} times the vendor's normal",
    "has_po": yes_no("Invoice has a purchase order", "Invoice has no purchase order"),
    "po_over_pct": over("Invoice"),
    "po_total_over_pct": over("Total billed so far on this order"),
    "price_over_pct": over("Unit price"),
    "quantity_over_pct": over("Quantity"),
    "po_wrong_vendor": yes_no("Order is missing or belongs to another vendor", "Order belongs to this vendor"),
    "dup_exact": yes_no("Invoice number was already used", "Invoice number was not used before"),
    "dup_similar": yes_no("Invoice number is almost the same as an earlier one", "No similar invoice number"),
    "dup_same_bill": yes_no("The same bill was already received", "This bill was not received before"),
    "split_total_vs_limit": lambda v: f"This invoice and any related ones add up to {v:.0%} of the approval limit",
    "split_count": lambda v: "No related invoices nearby" if v <= 1 else f"{v:.0f} related invoices within 7 days",
    "split_suspect": yes_no("Related invoices are each under the approval limit but together over it", "No sign of splitting"),
    "bank_unknown": yes_no("Bank account is not registered for this vendor", "Bank account is registered for this vendor"),
    "bank_changed": yes_no("Bank account is not the vendor's original one", "Bank account is the vendor's original one"),
    "bank_age_days": lambda v: f"Bank account was added {plural(v, 'day')} ago",
    "bank_unverified": yes_no("Bank account is not verified", "Bank account is verified"),
    "bank_first_use": yes_no("First payment to this bank account", "Bank account was paid before"),
    "bank_shared": yes_no("Bank account is also registered to another vendor", "Bank account belongs to one vendor only"),
    "contact_changed_near_bank": yes_no("Phone or email changed just before the bank account", "No contact change just before a bank change"),
    "trusted_channels": lambda v: "No trusted phone or email to confirm with" if v == 0 else f"{plural(v, 'trusted contact')} to confirm with",
    "odd_hour": yes_no("Requested between 9 PM and 5 AM", "Requested at a normal hour"),
    "weekend": yes_no("Requested on a weekend", "Requested on a weekday"),
    "days_since_received": lambda v: f"Payment requested {plural(v, 'day')} after the invoice arrived",
}


def sentence(fact, value):
    return f"Not known: {fact.replace('_', ' ')}" if math.isnan(value) else SAY[fact](value)


def fraud_pushes(model, facts):
    """TreeSHAP: how far each fact moved the fraud estimate, in log-odds. base + all pushes = the model's exact output."""
    x = model.inputs(facts)
    v = model.booster.get_booster().predict(xgb.DMatrix(x), pred_contribs=True)
    return pd.DataFrame(v[:, :-1], facts.index, x.columns), v[:, -1]


def unusual_facts(model, row, top=3):
    """Replace one fact at a time by its typical value. The facts whose replacement makes the payment look
    more normal are the ones that made it strange."""
    now = row[FOREST_FACTS].fillna(model.middle)
    trial = pd.concat([now] * (len(FOREST_FACTS) + 1), ignore_index=True)
    for n, fact in enumerate(FOREST_FACTS, 1):
        trial.loc[n, fact] = model.middle[fact]
    raw = -model.forest.score_samples(trial)
    drop = pd.Series(raw[0] - raw[1:], FOREST_FACTS).sort_values(ascending=False)
    known = row[FOREST_FACTS].iloc[0].notna()
    return [f for f in drop.index if drop[f] > .003 and known[f]][:top]


def explain(row, model, assessment, top=4, probability=None, anomaly=None):
    """row: one payment as a one-line feature table. assessment: the result of risk.assess for it.
    probability and anomaly save time when they are already known."""
    values = row.iloc[0]
    out = {"decision": assessment.decision, "score": assessment.score,
           "evidence": [f.reason for f in assessment.findings if not f.rule.startswith("model_")],
           "not_checked": assessment.not_checked, "low_confidence": assessment.low_confidence}
    if model is not None:
        pushes, base = fraud_pushes(model, row)
        push = pushes.iloc[0].sort_values(key=np.abs, ascending=False)
        out["fraud"] = {
            "probability": float(model.probability(row)[0]) if probability is None else probability, "base": float(base[0]),
            "raises": [say(f, values[f], v) for f, v in push.items() if v >= .1][:top],
            "lowers": [say(f, values[f], v) for f, v in push.items() if v <= -.1][:top]}
        odd = float(model.anomaly(row)[0]) if anomaly is None else anomaly
        out["unusual"] = {"score": odd, "because": [sentence(f, values[f]) for f in unusual_facts(model, row)] if odd >= 90 else []}
    out["summary"] = summarise(out)
    return out


def say(fact, value, push):
    return {"fact": fact, "text": sentence(fact, value), "push": round(float(push), 2)}


def summarise(e):
    lead = {"APPROVE": "Approved", "HOLD": "Held for a person to check", "BLOCK": "Blocked"}[e["decision"]]
    if e["evidence"]:
        why = e["evidence"][0]
    elif e["decision"] == "APPROVE":
        why = "no serious problem was found in the checks that could run"
    elif e.get("fraud", {}).get("raises"):
        why = "the models find it suspicious, mainly because: " + e["fraud"]["raises"][0]["text"]
    else:
        why = "the payment is very unusual"
    more = len(e["evidence"]) - 1
    return f"{lead} ({e['score']}/100): {why}" + (f", and {plural(more, 'more problem')}" if more > 0 else "") + "."


if __name__ == "__main__":
    import json
    import sys
    from .models import load_model, load_training_data
    from .risk import assess
    x, m = load_training_data("data/generated")[0], load_model()
    for pid in sys.argv[1:] or ["P21610"]:
        row = x.loc[[pid]]
        a = assess(row.iloc[0].to_dict(), float(m.probability(row)[0]), float(m.anomaly(row)[0]))
        print(pid, json.dumps(explain(row, m, a), indent=2, ensure_ascii=False))
