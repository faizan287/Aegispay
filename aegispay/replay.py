"""Policy replay: try new rules on PAST payments before using them on real ones.

    python -m aegispay.replay approval_limit=75000 po_tolerance_pct=10

Uses payments the model was not trained on (September to December), otherwise the result would flatter the model.
"""
import pandas as pd

from .features import split_table
from .risk import POLICY, assess_all


def with_limit(features, tables, limit):
    """The same payments, with splitting judged against another approval limit."""
    new = split_table(tables, limit).reindex(features.index)
    return features.assign(**{c: new[c] for c in new})


def replay(features, model, change, tables=None, is_fraud=None, base=None):
    """Compare today's policy with a changed one. is_fraud (known outcomes) is optional: without it we can say
    how many payments change, but not whether that is good."""
    if unknown := set(change) - set(POLICY):
        raise ValueError(f"Unknown policy settings: {sorted(unknown)}")
    base = POLICY | (base or {})
    new = base | change
    x = features
    if new["approval_limit"] != base["approval_limit"]:
        if tables is None:
            raise ValueError("Changing the approval limit needs the invoice tables")
        x = with_limit(features, tables, new["approval_limit"])
    a, b = assess_all(features, model, base).decision, assess_all(x, model, new).decision
    out = {"old": describe(a, features.amount, is_fraud), "new": describe(b, features.amount, is_fraud)}
    rank = {"APPROVE": 0, "HOLD": 1, "BLOCK": 2}
    out["stricter"], out["looser"] = list(a.index[b.map(rank) > a.map(rank)]), list(a.index[b.map(rank) < a.map(rank)])
    return out


def describe(decision, amount, is_fraud):
    stop = decision != "APPROVE"
    d = {"payments": len(stop), "approved": int((~stop).sum()), "held": int((decision == "HOLD").sum()), "blocked": int((decision == "BLOCK").sum())}
    if is_fraud is not None:
        bad = is_fraud.loc[decision.index] == 1
        d |= {"fraud_stopped": int((stop & bad).sum()), "fraud_missed": int((~stop & bad).sum()), "honest_delayed": int((stop & (is_fraud.loc[decision.index] == 0)).sum()),
              "fraud_money_missed": float(amount[~stop & bad].sum())}
    return d


if __name__ == "__main__":
    import sys
    from .features import load
    from .models import load_model, load_training_data, split_by_time
    change = {k: float(v) for k, v in (a.split("=") for a in sys.argv[1:])} or {"approval_limit": 75000}
    x, when, truth = load_training_data("data/generated")
    x = x.loc[split_by_time(x, when, truth)["test"]]
    r = replay(x, load_model(), change, load("data/generated"), truth.is_fraud)
    print("Change:", change)
    print(pd.DataFrame({"today": r["old"], "new policy": r["new"]}).assign(change=lambda t: t["new policy"] - t["today"]).round(0).astype(int).to_string())
