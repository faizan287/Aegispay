"""Does poison-safe learning help, and does it punish honest vendors whose prices really grow?
Usage: python data/evaluate_poison.py [dev|test]   (dev = January to August)"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path[:0] = [str(Path(__file__).parents[1]), str(Path(__file__).parent)]
from generate import Gen  # noqa: E402
from aegispay.models import load_training_data  # noqa: E402

D = Path(__file__).parent / "generated"
x, when, truth = load_training_data(D)
g = Gen(42)
g.run()                                                    # rerun to learn which vendors were given honest growth
growth = pd.Series({(v["vendor_name"], str(v["registered_at"])): v["growth"] for v in g.vendors})
ven = pd.read_csv(D / "vendors.csv")
growth = pd.Series(growth.reindex(pd.MultiIndex.from_arrays([ven.vendor_name, ven.registered_at])).to_numpy(), ven.vendor_id)
assert growth.notna().all()
pay = pd.read_csv(D / "payments.csv", index_col=0).join(pd.read_csv(D / "invoices.csv", index_col=0).vendor_id, on="invoice_id")
grow = pay.vendor_id.map(growth).loc[x.index]
part = (when < "2025-09-01") if (sys.argv[1:] or ["dev"])[0] == "dev" else (when >= "2025-09-01")
slow, honest = part & (truth.scenario == "slow_rise"), part & (truth.is_fraud == 0)
rows = {}
for name, fact, cuts in (("learns from everything (last 10)", "amount_vs_recent", (1.5, 2, 2.5)), ("over 90 days ago", "amount_vs_old", (1.5, 2, 2.5)),
                         ("poison-safe: this payment", "amount_vs_trusted", (1.5, 2, 2.5)), ("poison-safe: recent trend", "drift_vs_trusted", (1.3, 1.4, 1.5, 1.6, 1.8))):
    for c in cuts:
        f = x[fact] > c
        rows[f"{name} > {c}"] = {"slow fraud caught": f[slow].mean(), "all honest flagged": f[honest].mean(),
                                 "honest, flat": f[honest & (grow == 0)].mean(), "honest, +50%/yr": f[honest & (grow == .5)].mean(),
                                 "honest, +120%/yr": f[honest & (grow == 1.2)].mean()}
print(pd.DataFrame(rows).T.mul(100).round(1).to_string())
