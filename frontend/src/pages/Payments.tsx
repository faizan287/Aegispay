import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import type { Row } from "../api";
import { Badge, count, Loading, money, Named, Pager, Panel, Risk, time, useLoad } from "../ui";

export function PaymentTable({ rows, empty }: { rows: Row[]; empty: string }) {
  if (!rows.length) return <p className="quiet">{empty}</p>;
  return (
    <div className="scroll">
      <table className="grid">
        <thead><tr><th>Vendor</th><th>Payment</th><th className="num">Amount</th><th>Risk</th><th>Status</th><th>Main reason</th></tr></thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.payment_id}>
              <td><Named name={r.vendor_name}>{r.vendor_name}<small>{r.invoice_number}</small></Named></td>
              <td><Link to={"/payments/" + r.payment_id}>{r.payment_id}</Link><small className="at">{time(r.requested_at)}</small></td>
              <td className="num">{money(r.amount)}</td>
              <td><Risk score={r.risk_score} decision={r.decision} /></td>
              <td><Badge of={r.status} /></td>
              <td className="why">{r.summary?.replace(/^[^:]*: /, "") ?? ""}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

const TABS = [["WAITING", "Waiting"], ["HELD", "Held"], ["BLOCKED", "Blocked"], ["RELEASED", "Ready to pay"], ["PAID", "Paid"], ["REJECTED", "Rejected"], ["", "All"]];

export function PaymentsPage() {
  const [q, setQ] = useSearchParams();
  const status = q.get("status") ?? "WAITING", search = q.get("search") ?? "", page = Number(q.get("page") ?? 1) || 1;
  const [typed, setTyped] = useState(search);
  const go = (p: Record<string, string>) => setQ({ status, search, ...p });
  useEffect(() => {
    if (typed.trim() === search) return;
    const t = setTimeout(() => go({ search: typed.trim(), page: "1" }), 300);
    return () => clearTimeout(t);
  }, [typed]);
  useEffect(() => { if (typed.trim() !== search) setTyped(search); }, [search]);          // the search box at the top can change it too
  const { data, error } = useLoad<{ total: number; items: Row[] }>(`/payments?${new URLSearchParams({ status, search, page: String(page) })}`);
  return (
    <>
      <div className="title"><h1>Payments</h1><input type="search" aria-label="Search payments" placeholder="Payment, invoice or vendor" value={typed} onChange={(e) => setTyped(e.target.value)} /></div>
      <div className="tabs" role="group" aria-label="Status">
        {TABS.map(([id, name]) => <button key={id} aria-pressed={status === id} onClick={() => go({ status: id, page: "1" })}>{name}</button>)}
      </div>
      {!data || error ? <Loading error={error} /> : (
        <Panel>
          <p className="quiet">{count(data.total)} payments{status === "WAITING" && ", highest risk first"}</p>
          <PaymentTable rows={data.items} empty="No payments match. Try another status or a shorter search." />
          {data.total > 25 && <Pager page={page} total={data.total} size={25} go={(p) => go({ page: String(p) })} />}
        </Panel>
      )}
    </>
  );
}
