"""The fairest test we have: new datasets, made with other random seeds, that no choice was ever based on.
For each one: train on January to August, test on September to December, with and without poison-safe learning.

Usage: python data/evaluate_fresh.py [seeds...]     (default 101 102 103 104)
Still synthetic: it shows the results are not luck, not that they hold in a real company."""
import os
import subprocess
import sys
import tempfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

os.environ["OMP_NUM_THREADS"] = "1"          # four datasets run side by side; more threads each would only fight for the CPU

import pandas as pd  # noqa: E402

HERE = Path(__file__).parent
sys.path[:0] = [str(HERE.parent), str(HERE)]


def one(seed):
    import aegispay.models as M
    from aegispay.features import build, load
    from aegispay.risk import assess_all
    from generate import Gen
    with tempfile.TemporaryDirectory() as d:
        subprocess.run([sys.executable, HERE / "generate.py", "--seed", str(seed), "--out", d], check=True, stdout=subprocess.DEVNULL)
        build(load(d)).to_csv(Path(d) / "features.csv")
        x, when, truth = M.load_training_data(d)
        inv = pd.read_csv(Path(d) / "payments.csv", index_col=0).join(pd.read_csv(Path(d) / "invoices.csv", index_col=0).vendor_id, on="invoice_id")
        ven = pd.read_csv(Path(d) / "vendors.csv")
    g = Gen(seed)
    g.run()
    growth = pd.Series({(v["vendor_name"], str(v["registered_at"])): v["growth"] for v in g.vendors})
    growth = pd.Series(growth.reindex(pd.MultiIndex.from_arrays([ven.vendor_name, ven.registered_at])).to_numpy(), ven.vendor_id)
    s = M.split_by_time(x, when, truth)
    learn, t = s["train"].union(s["validate"]), truth.loc[s["test"]]
    bad, slow, grower = t.is_fraud == 1, t.scenario == "slow_rise", inv.vendor_id.map(growth).loc[t.index] == 1.2
    facts, forest, rows = list(M.FEATURES), list(M.FOREST_FACTS), {}
    for name in ("without", "with"):
        drop = [] if name == "with" else ["amount_vs_trusted", "drift_vs_trusted"]
        M.FEATURES[:], M.FOREST_FACTS[:] = [f for f in facts if f not in drop], [f for f in forest if f not in drop]
        r = assess_all(x.loc[t.index], M.FraudModel().fit(x.loc[learn], truth.is_fraud[learn]), {} if name == "with" else {"slow_rise": 99})
        stop = r.decision != "APPROVE"
        rows[(name, seed)] = {"fraud stopped": stop[bad].mean(), "honest stopped": stop[~bad].mean(), "stopped that were fraud": bad[stop].mean(),
                              "honest blocked": (r.decision[~bad] == "BLOCK").mean(), "slow rise: invoices": stop[slow].mean(),
                              "slow rise: cases": stop[slow].groupby(t.case_id[slow]).any().mean(), "slow cases tested": t.case_id[slow].nunique(),
                              "fast-growing honest stopped": stop[~bad & grower].mean()}
    return rows


if __name__ == "__main__":
    seeds = [int(a) for a in sys.argv[1:]] or [101, 102, 103, 104]
    with ProcessPoolExecutor(4) as pool:
        out = pd.DataFrame({k: v for r in pool.map(one, seeds) for k, v in r.items()})
    print(out.sort_index(axis=1).round(3).to_string())
    print("\nAverage"); print(out.T.groupby(level=0).mean().T.round(3).to_string())
