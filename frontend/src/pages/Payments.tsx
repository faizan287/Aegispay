import { Search } from "lucide-react";
import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import type { Row } from "../api";
import { Badge, date, Loading, money, Named, Pager, Panel, Risk, useLoad } from "../ui";

const STATUS = [["", "All statuses"], ["WAITING", "Waiting for review"], ["HELD", "Held"], ["BLOCKED", "Blocked"], ["RELEASED", "Ready to pay"], ["PAID", "Paid"], ["REJECTED", "Rejected"]];

export function PaymentTable({ rows, empty }: { rows: Row[]; empty: string }) {
  if (!rows.length) return <p className="quiet">{empty}</p>;
  return (
    <div className="scroll"><table className="grid">
      <thead><tr><th>Payment</th><th>Vendor</th><th className="num">Amount</th><th>Risk</th><th>Status</th><th>Main reason</th></tr></thead>
      <tbody>{rows.map((r) => (
        <tr key={r.payment_id}><td><Link to={"/payments/" + r.payment_id}>{r.payment_id}</Link><small className="at">{date(r.requested_at)}</small></td><td><Named name={r.vendor_name}>{r.vendor_name}<small>{r.invoice_number}</small></Named></td>
          <td className="num strong">{money(r.amount)}</td><td><Risk score={r.risk_score} decision={r.decision} /></td><td><Badge of={r.status} /></td><td className="why">{r.summary?.replace(/^[^:]*: /, "") ?? ""}</td></tr>
      ))}</tbody>
    </table></div>
  );
}

export function PaymentsPage() {
  const [q, setQ] = useSearchParams();
  const status = q.get("status") ?? "", search = q.get("search") ?? "", page = Number(q.get("page") ?? 1) || 1;
  const [typed, setTyped] = useState(search);
  const go = (p: Record<string, string>) => setQ({ status, search, ...p });
  useEffect(() => {
    if (typed.trim() === search) return;
    const t = setTimeout(() => go({ search: typed.trim(), page: "1" }), 300);
    return () => clearTimeout(t);
  }, [typed]);
  useEffect(() => { if (typed.trim() !== search) setTyped(search); }, [search]);          // the search box at the top can change it too
  const { data, error } = useLoad<{ total: number; items: Row[] }>(`/payments?${new URLSearchParams({ status, search, page: String(page), size: "10" })}`);
  return (
    <>
      <div className="title"><div><h1>Payments</h1><p className="quiet">Every payment AegisPay has checked. Click one to see it.</p></div></div>
      <Panel>
        <div className="filters">
          <label className="find wide"><Search aria-hidden /><input type="search" aria-label="Search payments" placeholder="Payment, invoice or vendor" value={typed} onChange={(e) => setTyped(e.target.value)} /></label>
          <select aria-label="Status" value={status} onChange={(e) => go({ status: e.target.value, page: "1" })}>{STATUS.map(([id, name]) => <option key={id} value={id}>{name}</option>)}</select>
        </div>
        {!data || error ? <Loading error={error} /> : <PaymentTable rows={data.items} empty="No payments match. Try another status or a shorter search." />}
        {data && <Pager page={page} total={data.total} size={10} go={(p) => go({ page: String(p) })} />}
      </Panel>
    </>
  );
}
