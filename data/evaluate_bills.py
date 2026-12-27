"""How often does the bill reader get a field right? Usage: python data/evaluate_bills.py [bills per group]
The designs are ours, so real bills will do worse. The number that matters most is 'wrong but marked good':
those are the mistakes a clerk is least likely to notice."""
import random
import sys
from collections import Counter
from datetime import timedelta
from pathlib import Path

import pandas as pd

sys.path[:0] = [str(Path(__file__).parents[1]), str(Path(__file__).parent)]
from make_bills import pdf, photo  # noqa: E402
from aegispay import bills  # noqa: E402

D = Path(__file__).parent / "generated"
n = int(sys.argv[1]) if len(sys.argv) > 1 else 40
v, inv, po = (pd.read_csv(D / f"{f}.csv", dtype=str) for f in ("vendors", "invoices", "purchase_orders"))
bank = pd.read_csv(D / "vendor_bank_accounts.csv", dtype=str)
names = list(zip(v.vendor_id, v.vendor_name))
r = random.Random(7)
rows = inv[inv.po_id.notna()].sample(n, random_state=7).merge(v[["vendor_id", "vendor_name"]], on="vendor_id").merge(po[["po_id", "item"]], on="po_id")
result = {}
for kind in ("digital PDF", "photo", "bad photo"):
    c, wrong = Counter(), Counter()
    for k, i in enumerate(rows.itertuples()):
        a = bank[bank.vendor_id == i.vendor_id].iloc[0]
        day = pd.Timestamp(i.invoice_date)
        qty, price = int(i.quantity), float(i.unit_price)
        b = dict(vendor=i.vendor_name, invoice_number=i.invoice_number, po_id=i.po_id, item=i.item, quantity=qty, unit_price=price, invoice_amount=round(qty * price, 2),
                 invoice_date=day, due_date=day + timedelta(days=30), account=a.account_number, ifsc=a.ifsc)
        data = pdf(b, k % 4)
        if kind != "digital PDF":
            data = photo(data, k, 1 if kind == "photo" else 1.8)
        try:
            got = bills.suggest(bills.read(data)[0], names)
        except bills.UnreadableBill:
            c["missing"] += 10
            continue
        want = {f: b.get(f) for f in bills.FIELDS} | dict(vendor_id=i.vendor_id, invoice_date=str(day.date()), due_date=str((day + timedelta(days=30)).date()),
                                                          destination_account=a.account_number, destination_ifsc=a.ifsc)
        if v.vendor_name.eq(i.vendor_name).sum() > 1:
            want["vendor_id"] = got["vendor_id"]["value"]  # two vendors share this name; the reader marks it 'check'
        for f in bills.FIELDS:
            g = got[f]
            if g["value"] is None:
                c["missing"] += 1; wrong[f"{f} missing (design {k % 4})"] += 1
            elif str(g["value"]) == str(want[f]) or (isinstance(want[f], float) and abs(float(g["value"]) - want[f]) < .005):
                c["right, " + g["status"]] += 1
            else:
                c["WRONG, " + g["status"]] += 1; wrong[f"{f} {g['status']}: {g['value']} for {want[f]} (design {k % 4})"] += 1
    result[kind] = pd.Series(c) / (10 * n)
    print(kind, "- problems:", wrong.most_common(6), "| wrong values:", [w for w in wrong if " for " in w])
print(); print((pd.DataFrame(result).fillna(0) * 100).round(1).to_string())
