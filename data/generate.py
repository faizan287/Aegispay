"""Generate the synthetic AegisPay dataset.

Labels come from the SCENARIO that created a record, never from a detection rule.
Each fraud type has a legitimate look-alike, so rules cannot score 100% for free.
Labels go to ground_truth.csv ONLY; never join them into model features.

Usage: python data/generate.py [--seed 42]
"""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

START, END = pd.Timestamp("2025-01-01"), pd.Timestamp("2025-12-31")
LIMIT = 100_000
SCALE = 3          # 1 = about 7,000 payments, 3 = about 21,000
CATS = {"IT Hardware": "Laptop", "Office Supplies": "Stationery kit", "Logistics": "Freight load",
        "Facilities": "Service visit", "Consulting": "Consulting day", "Raw Material": "Material batch"}
W1 = "Apex Nova Zenith Orbit Crest Lotus Delta Prime Vertex Indus Coral Summit Falcon Maple Quartz".split()
W2 = "Tech Supplies Logistics Industries Services Traders Systems Solutions Enterprises Works".split()


class Gen:
    def __init__(self, seed):
        self.r = np.random.default_rng(seed)
        self.vendors, self.accounts, self.contacts, self.pos, self.inv = [], [], [], [], []

    def chance(self, p):
        return self.r.random() < p

    def days(self, lo, hi):
        return pd.Timedelta(seconds=int(self.r.uniform(lo, hi) * 86400))

    def when(self):
        return START + self.days(20, 360)

    def account(self, v, added, verified):
        a = dict(vendor=v["k"], account_number="".join(map(str, self.r.integers(0, 10, 12))),
                 ifsc=f"TEST0{self.r.integers(0, 10**6):06d}",  # deliberately not a real bank code
                 added_at=added, verified_at=verified)
        self.accounts.append(a)
        return a

    def contact(self, v, channel, added, verified):
        n = self.r.integers(0, 10**5)
        value = f"accounts{n:05d}@vendor.example" if channel == "EMAIL" else f"+91-00000-{n:05d}"  # fake on purpose
        self.contacts.append(dict(vendor=v["k"], channel=channel, value=value, added_at=added, verified_at=verified))

    def request_time(self, v, received, fraud):
        """Mostly office hours. Honest late work exists, and most fraud is also filed in office hours."""
        p = .10 if fraud == "duplicate" else .35 if fraud else .15 if v["category"] == "Logistics" else .03
        t = received + self.days(.2, 8)
        day = t.normalize()
        if self.chance(p):
            return max(day + pd.Timedelta(hours=self.r.uniform(21, 29)), received).floor("s")  # 9 PM to 5 AM
        while True:
            c = day + pd.Timedelta(hours=self.r.uniform(9, 18))
            if day.dayofweek < 5 and c >= received:
                return c.floor("s")
            day += pd.Timedelta(days=1)

    def vendor(self, registered, kyc=True, base=None):
        cat = self.r.choice(list(CATS))
        v = dict(k=len(self.vendors), vendor_name=f"{self.r.choice(W1)} {self.r.choice(W2)} {self.r.integers(10, 99)}",
                 category=cat, registered_at=registered, kyc_verified=kyc,
                 base=base or float(np.clip(self.r.lognormal(10.4, .7), 6000, 250000)),
                 spread=self.r.uniform(.1, .35), growth=self.r.choice([0, 0, 0, .5, 1.2]),
                 fixed=self.chance(.15), n=int(self.r.integers(100, 900)))
        self.vendors.append(v)
        v["account"] = self.account(v, registered, registered + self.days(0, 3) if kyc else None)
        for ch in ("PHONE", "EMAIL"):
            self.contact(v, ch, registered, registered + self.days(0, 3) if kyc else None)
        return v

    def amount(self, v, t):
        if v["fixed"]:
            return v["base"]
        drift = 1 + v["growth"] * (t - START).days / 365   # honest vendors grow; tests adaptivity
        return v["base"] * drift * self.r.lognormal(0, v["spread"])

    def po(self, v, t, amount, min_qty=1):
        q = int(self.r.integers(min_qty, 60))
        price = max(1, round(amount / q, 2))
        p = dict(k=len(self.pos), vendor=v["k"], item=CATS[v["category"]], quantity=q, unit_price=price,
                 approved_amount=round(q * price, 2), order_date=(t - self.days(5, 35)).normalize())
        self.pos.append(p)
        return p

    def invoice(self, v, t, q, price, po=None, scenario="normal", fraud=None, case=None,
                acct=None, number=None, date=None):
        if number is None:
            v["n"] += 1
            number = f"INV-{v['n']:05d}"
        date = date if date is not None else (t - self.days(0, 4)).normalize()
        i = dict(k=len(self.inv), invoice_number=number, vendor=v["k"], po=po["k"] if po else None,
                 quantity=int(q), unit_price=round(price, 2), amount=round(int(q) * round(price, 2), 2),
                 invoice_date=date, due_date=date + pd.Timedelta(days=30), received_at=t,
                 requested_at=self.request_time(v, t, fraud), acct=acct, scenario=scenario, fraud=fraud, case=case)
        self.inv.append(i)
        return i

    def account_at(self, v, t):
        """Latest legitimate account at time t."""
        return [a for a in self.accounts if a["vendor"] == v["k"] and not a.get("evil") and a["added_at"] <= t][-1]

    # ---------- legitimate activity, including look-alikes ----------
    def normal_history(self, v):
        t = max(START, v["registered_at"]) + self.days(1, 15)
        gap = self.r.uniform(6, 16)
        while t < END - pd.Timedelta(days=10):
            amt, u = self.amount(v, t), self.r.random()
            if u < .04:
                self.invoice(v, t, 1, amt, scenario="legit_no_po")
            elif u < .09:                                    # freight/tax rounding over PO
                p = self.po(v, t, amt)
                self.invoice(v, t, p["quantity"], p["unit_price"] * self.r.uniform(1.005, 1.03), p, "legit_small_overage")
            elif u < .097:                                   # genuine price rise, PO never updated
                p = self.po(v, t, amt)
                self.invoice(v, t, p["quantity"], p["unit_price"] * self.r.uniform(1.05, 1.2), p, "legit_price_rise")
            elif u < .107:                                   # seasonal bulk order
                p = self.po(v, t, amt * self.r.uniform(3, 7))
                self.invoice(v, t, p["quantity"], p["unit_price"], p, "legit_bulk_order")
            elif u < .15:                                    # partial deliveries of one PO
                p, tt = self.po(v, t, amt * self.r.uniform(1.5, 3)), t
                parts = int(min(self.r.integers(2, 4), p["quantity"]))
                for q in np.diff(np.linspace(0, p["quantity"], parts + 1).astype(int)):
                    self.invoice(v, tt, q, p["unit_price"], p, "legit_partial_delivery")
                    tt += self.days(.5, 10)
            else:
                p = self.po(v, t, amt)
                self.invoice(v, t, p["quantity"], p["unit_price"], p)
            t += self.days(gap * .5, gap * 1.5)

    # ---------- fraud ----------
    def pick(self, n, pool):
        return [pool[i] for i in self.r.choice(len(pool), n, replace=False)]

    def slow_rise(self, vendors, case):
        """Creep up a vendor's real invoices AND their POs, so each step looks small and matches its PO."""
        for v in vendors:
            case += 1
            mine = sorted((i for i in self.inv if i["vendor"] == v["k"] and i["scenario"] == "normal"),
                          key=lambda i: i["received_at"])
            n, rate = int(self.r.integers(8, 13)), self.r.uniform(.08, .14)
            start = int(self.r.integers(6, len(mine) - n + 1))
            for step, i in enumerate(mine[start:start + n], 1):
                p = self.pos[i["po"]]
                price = round(p["unit_price"] * min((1 + rate) ** step, 3.5), 2)
                amount = round(p["quantity"] * price, 2)
                p.update(unit_price=price, approved_amount=amount)
                i.update(unit_price=price, amount=amount, scenario="slow_rise", fraud="slow_inflation", case=case,
                         requested_at=self.request_time(v, i["received_at"], "slow_inflation"))
        return case

    def fraud(self, old):
        steady = [v for v in old if not v["fixed"] and v["growth"] == 0
                  and sum(i["vendor"] == v["k"] and i["scenario"] == "normal" for i in self.inv) >= 20]
        case = self.slow_rise(self.pick(10 * SCALE, steady), 0)
        normal = [i for i in self.inv if not i["fraud"]]
        for o in self.pick(65 * SCALE, [i for i in normal if i["received_at"] < END - pd.Timedelta(days=60)]):  # duplicate
            case += 1
            v, num = self.vendors[o["vendor"]], o["invoice_number"]
            style = self.r.choice(["exact", "typo", "renumbered"], p=[.45, .35, .2])
            if style == "typo":
                num = self.r.choice([num.replace("-", ""), num + "A", num.replace("0", "O", 1), num.replace("INV-", "INV-0")])
            t = o["requested_at"] + self.days(1, 45)
            self.invoice(v, t, o["quantity"], o["unit_price"], self.pos[o["po"]] if o["po"] is not None else None,
                         f"dup_{style}", "duplicate", case, number=None if style == "renumbered" else num,
                         date=o["invoice_date"] if style != "renumbered" else None)
        for v in self.pick(35 * SCALE, old):                         # bank account takeover
            case += 1
            t = self.when()
            verified = t + self.days(.1, .8) if self.chance(.15) else None   # reviewer was socially engineered
            a = self.account(v, t, verified)
            a["evil"] = True
            if self.chance(.65):                             # attacker also takes over the vendor's contacts
                for ch in ["EMAIL"] + (["PHONE"] if self.chance(.3) else []):
                    self.contact(v, ch, max(t - self.days(0, 5), v["registered_at"]), verified)
            for _ in range(self.r.integers(1, 4)):
                t += self.days(1, 6)
                p = self.po(v, t, self.amount(v, t))
                self.invoice(v, t, p["quantity"], p["unit_price"], p, "bank_takeover", "bank_change", case, acct=a)
        for v in self.pick(18 * SCALE, old):                         # splitting under the approval limit
            case += 1
            t, n = self.when(), int(self.r.integers(2, 5))
            total = LIMIT * self.r.uniform(1.15, .9 * n)
            if self.chance(.6):                              # against a real PO: share out its units at its price
                p = self.po(v, t, total, min_qty=20)
                most = int(.98 * LIMIT / p["unit_price"])    # units that still fit under the limit
                qty = np.minimum(self.r.multinomial(p["quantity"] - n, self.r.dirichlet([25] * n)) + 1, most)
                parts = [(q, p["unit_price"]) for q in qty]
            else:
                p, w = None, np.minimum(self.r.dirichlet([25] * n), .97 * LIMIT / total)
                parts = [(1, total * x) for x in w]
            for q, price in parts:
                self.invoice(v, t, q, price, p, "split", "invoice_split", case)
                t += self.days(.05, 3)
        for v in self.pick(55 * SCALE, old):                         # billed more than ordered
            case += 1
            t = self.when()
            p = self.po(v, t, self.amount(v, t))
            up = self.r.uniform(1.06, 1.6)
            by_qty = self.chance(.5)
            q = int(np.ceil(p["quantity"] * up)) if by_qty else p["quantity"]
            self.invoice(v, t, q, p["unit_price"] * (1 if by_qty else up), p,
                         "over_quantity" if by_qty else "over_price", "po_mismatch", case)
        for v in self.pick(40 * SCALE, old):                         # inflated payment
            case += 1
            t = self.when()
            amt = self.amount(v, t) * self.r.uniform(3, 11)
            p = self.po(v, t, amt) if self.chance(.5) else None  # insider also forged the PO
            self.invoice(v, t, p["quantity"] if p else 1, p["unit_price"] if p else amt, p,
                         "inflated_amount", "abnormal_amount", case)
        for v in self.pick(10 * SCALE, old):                         # burst of payments
            case += 1
            t = self.when()
            for _ in range(self.r.integers(4, 8)):
                p = self.po(v, t, self.amount(v, t)) if self.chance(.5) else None
                self.invoice(v, t, p["quantity"] if p else 1, p["unit_price"] if p else self.amount(v, t), p,
                             "burst", "abnormal_frequency", case)
                t += self.days(.05, .8)
        for _ in range(12 * SCALE):                                  # fake vendor: the cold-start loophole
            case += 1
            t = START + self.days(60, 330)
            v = self.vendor(t, kyc=self.chance(.4), base=self.r.uniform(30000, 95000))
            for _ in range(self.r.integers(2, 6)):
                t += self.days(1, 9)
                amt = self.amount(v, t)
                p = self.po(v, t, amt) if self.chance(.35) else None
                self.invoice(v, t, p["quantity"] if p else 1, p["unit_price"] if p else amt, p,
                             "ghost_vendor", "ghost_vendor", case)

    def run(self):
        for _ in range(170 * SCALE):
            self.vendor(START - self.days(60, 1500))
        for _ in range(40 * SCALE):                                  # honest newcomers, some with KYC pending
            self.vendor(START + self.days(30, 330), kyc=self.chance(.8))
        old = self.vendors[:170 * SCALE]
        for v in self.pick(30 * SCALE, old):                         # honest bank changes; some never verified
            t = self.when()
            self.account(v, t, t + self.days(.2, 4) if self.chance(.8) else None)
            if self.chance(.2):                              # honest office move: bank AND contact change
                self.contact(v, self.r.choice(["EMAIL", "PHONE"]), t - self.days(0, 5), t + self.days(.2, 4))
        for v in self.pick(40 * SCALE, old):                         # honest contact changes on their own
            t = self.when()
            self.contact(v, self.r.choice(["EMAIL", "PHONE"]), t, t + self.days(.2, 6) if self.chance(.8) else None)
        for v in list(self.vendors):
            self.normal_history(v)
        self.fraud(old)


def stamp(df, by, prefix, name):
    """Give IDs in time order, so an ID never reveals which rows are fraud."""
    df = df.sort_values([by, "k"], kind="stable").reset_index(drop=True)
    df[name] = [f"{prefix}{i:05d}" for i in range(1, len(df) + 1)]
    return df, dict(zip(df["k"], df[name]))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--out", type=Path, default=Path(__file__).parent / "generated")
    a = ap.parse_args()
    g = Gen(a.seed)
    g.run()

    ven, vid = stamp(pd.DataFrame(g.vendors), "registered_at", "V", "vendor_id")
    acc = pd.DataFrame([{**x, "k": i} for i, x in enumerate(g.accounts)])
    acc, _ = stamp(acc, "added_at", "A", "account_id")
    con = pd.DataFrame([{**x, "k": i} for i, x in enumerate(g.contacts)])
    con, _ = stamp(con, "added_at", "C", "contact_id")
    pos, pid = stamp(pd.DataFrame(g.pos), "order_date", "PO", "po_id")
    for i in g.inv:
        d = i["acct"] or g.account_at(g.vendors[i["vendor"]], i["requested_at"])
        i["destination_account"], i["destination_ifsc"] = d["account_number"], d["ifsc"]
    inv, _ = stamp(pd.DataFrame(g.inv), "received_at", "I", "invoice_id")
    for d in (acc, con, pos, inv):
        d["vendor_id"] = d["vendor"].map(vid)
    inv["po_id"] = inv["po"].map(pid)
    pay, _ = stamp(inv.copy(), "requested_at", "P", "payment_id")

    a.out.mkdir(parents=True, exist_ok=True)
    def save(df, name, cols):
        df[cols].to_csv(a.out / f"{name}.csv", index=False, date_format=None)
    save(ven, "vendors", ["vendor_id", "vendor_name", "category", "registered_at", "kyc_verified"])
    save(acc, "vendor_bank_accounts", ["account_id", "vendor_id", "account_number", "ifsc", "added_at", "verified_at"])
    save(con, "vendor_contacts", ["contact_id", "vendor_id", "channel", "value", "added_at", "verified_at"])
    save(pos, "purchase_orders", ["po_id", "vendor_id", "item", "quantity", "unit_price", "approved_amount", "order_date"])
    save(inv, "invoices", ["invoice_id", "invoice_number", "vendor_id", "po_id", "quantity", "unit_price", "amount",
                           "invoice_date", "due_date", "received_at"])
    save(pay, "payments", ["payment_id", "invoice_id", "amount", "destination_account", "destination_ifsc", "requested_at"])
    truth = pay.assign(is_fraud=pay["fraud"].notna().astype(int), fraud_type=pay["fraud"].fillna("none"),
                       case_id=pay["case"].astype("Int64"))
    save(truth, "ground_truth", ["payment_id", "is_fraud", "fraud_type", "scenario", "case_id"])
    print(f"{len(ven)} vendors, {len(pos)} POs, {len(pay)} payments, {truth.is_fraud.mean():.1%} fraud")
    print(truth.groupby(["is_fraud", "scenario"]).size().to_string())


if __name__ == "__main__":
    main()
