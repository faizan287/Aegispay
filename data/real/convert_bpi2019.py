"""Turn the real BPI Challenge 2019 event log into one row per recorded invoice.

Source: van Dongen, B. (2019), BPI Challenge 2019, 4TU.ResearchData, CC BY 4.0.
        https://doi.org/10.4121/uuid:d06aff4b-79f0-45e6-8ec8-e19730c248f1
Usage:  python data/real/convert_bpi2019.py BPI_Challenge_2019.xes

The source's own column names are kept on purpose: they differ from AegisPay's,
which makes this file the test for column mapping.

LIMITS (do not work around these):
* No fraud labels, invoice numbers, bank accounts or phone/email data.
* "Cumulative net worth" is the value of the PO ITEM, not of the invoice. Items with several
  invoices repeat the full value on each one, so only single-invoice items are kept, where it
  is a fair stand-in for the invoice amount. It can NOT be used to test PO mismatch.
"""
import mmap
import sys
import xml.etree.ElementTree as ET
from multiprocessing import Pool
from pathlib import Path

import pandas as pd

KEEP = ["Purchasing Document", "Item", "Vendor", "Name", "Company", "Item Category", "Spend area text"]


def parse(job):
    path, start, end = job
    rows = []
    with open(path, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as m:
        while (a := m.find(b"<trace>", start, end)) != -1:
            start = m.find(b"</trace>", a) + 8
            trace = ET.fromstring(m[a:start])
            info = {e.get("key"): e.get("value") for e in trace if e.tag != "event"}
            events = [{x.get("key"): x.get("value") for x in e} for e in trace.iter("event")]
            created = next((e for e in events if e["concept:name"] == "Create Purchase Order Item"), None)
            cleared = [e["time:timestamp"] for e in events if e["concept:name"] == "Clear Invoice"]
            for e in events:
                if e["concept:name"] == "Record Invoice Receipt":
                    rows.append({**{k: info.get(k) for k in KEEP},
                                 "PO Created": created and created["time:timestamp"],
                                 "Invoice Recorded": e["time:timestamp"],
                                 "Cumulative net worth (EUR)": e["Cumulative net worth (EUR)"],
                                 "Invoice Cleared": next((c for c in cleared if c >= e["time:timestamp"]), None)})
    return rows


def convert(path, workers=4):
    size, n = Path(path).stat().st_size, workers * 8
    cuts = [0]
    with open(path, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as m:
        for i in range(1, n):                       # cut only where a trace begins
            c = m.find(b"<trace>", size * i // n)
            if c > cuts[-1]:
                cuts.append(c)
    with Pool(workers) as pool:
        parts = pool.map(parse, [(path, a, b) for a, b in zip(cuts, cuts[1:] + [size])], chunksize=1)
    df = pd.DataFrame([r for p in parts for r in p])
    df["Cumulative net worth (EUR)"] = pd.to_numeric(df["Cumulative net worth (EUR)"])
    return df


def sample(df, rows=15000, seed=42):
    """Random vendors with their whole history, because the system judges a vendor against its past."""
    df = df[~df.duplicated(["Purchasing Document", "Item"], keep=False) & (df["Cumulative net worth (EUR)"] > 0)]
    size = df.groupby("Vendor").size().sample(frac=1, random_state=seed)
    size = size[size <= rows // 10]                 # no single vendor may dominate the sample
    chosen = size[size.cumsum() <= rows].index
    return df[df["Vendor"].isin(chosen)].sort_values(["Invoice Recorded", "Purchasing Document", "Item"])


if __name__ == "__main__":
    out = sample(convert(sys.argv[1]))
    out.to_csv(Path(__file__).parent / "bpi2019_sample.csv", index=False)
    print(f"{len(out)} invoices, {out['Vendor'].nunique()} vendors")
