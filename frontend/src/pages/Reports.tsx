import { Link } from "react-router-dom";
import type { Reports } from "../api";
import { Bars, Columns, Loading, money, Panel, ruleName, useLoad } from "../ui";

const short = (n: number) => (n >= 1e7 ? `₹${(n / 1e7).toFixed(1)} Cr` : n >= 1e5 ? `₹${(n / 1e5).toFixed(1)} L` : money(Math.round(n)));

export function ReportsPage() {
  const { data: r, error } = useLoad<Reports>("/reports");
  if (!r) return <Loading error={error} />;
  const bands = Array.from({ length: 8 }, (_, i) => i + 2).map((b) => ({ label: b === 9 ? "90–100" : `${b * 10}–${b * 10 + 9}`, value: r.scores.find((x) => x.band === b)?.n ?? 0 }));
  return (
    <>
      <div className="title"><div><h1>Reports</h1><p className="quiet">What AegisPay has checked and stopped so far.</p></div></div>
      <div className="two level">
        <Panel title="Money requested per week"><p className="quiet">Week starting on. Weeks without payments are left out.</p>
          <Columns data={r.weeks.map((w) => ({ label: new Date(w.week).toLocaleDateString("en-IN", { day: "numeric", month: "short" }), value: w.money, show: short(w.money) }))} /></Panel>
        <Panel title="Risk scores of stopped payments"><p className="quiet">Number of payments in each score range</p><Columns data={bands.filter((b, i) => i > 0 || b.value > 0)} /></Panel>
        <Panel title="Why payments are stopped"><p className="quiet">One payment can have several reasons</p><Bars data={r.reasons.map((x) => ({ key: x.rule, label: ruleName(x.rule), value: x.n }))} /></Panel>
        <Panel title="Vendors with the most stopped payments"><p className="quiet">Stopped means held or blocked, not proven fraud</p><Bars data={r.vendors.map((v) => ({ key: v.vendor_id, label: <Link to={"/vendors/" + v.vendor_id}>{v.vendor_name}</Link>, value: v.n }))} /></Panel>
      </div>
    </>
  );
}
