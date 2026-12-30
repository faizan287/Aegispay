import { ArrowUpRight, Landmark, Send } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router-dom";
import { api, type Bank, type Details } from "../api";
import { count, ErrorNote, Loading, money, Named, Pager, Panel, Tile, time, useAction, useLoad } from "../ui";

export function BankPage() {
  const [page, setPage] = useState(1);
  const { data: b, error, reload } = useLoad<Bank>("/bank?page=" + page);
  const [tab, setTab] = useState("Send a payment");
  const [id, setId] = useState("");
  const [sent, setSent] = useState("");
  const { busy, error: refused, run } = useAction();
  if (!b) return <Loading error={error} />;
  return (
    <>
      <div className="title"><div><h1>Demo bank</h1><p className="quiet">This stands in for the company's real bank. It pays only what AegisPay has released. No real money moves.</p></div></div>
      <dl className="tiles three">
        <Tile icon={<Landmark />} name="Company balance" value={money(b.balance)} />
        <Tile icon={<ArrowUpRight />} tone="good" name="Paid to vendors" value={money(b.paid)} />
        <Tile icon={<Send />} tone="warn" name="Transfers" value={count(b.total)} />
      </dl>
      <div className="tabs" role="group" aria-label="Demo bank">{["Send a payment", "Transfers", "Refused"].map((n) => <button key={n} aria-pressed={tab === n} onClick={() => setTab(n)}>{n}</button>)}</div>
      {tab === "Send a payment" && <Panel title="Send a payment">
        <form onSubmit={(e) => {
          e.preventDefault();
          setSent("");
          void run(async () => {
            try {
              const d = await api<Details>(`/payments/${encodeURIComponent(id.trim().toUpperCase())}/pay`, {});
              setSent(`${money(d.payment.amount)} sent to ${d.payment.vendor_name}. Transfer ${d.transfer!.transfer_id}.`);
              setId("");
            } finally { reload(); }
          });
        }}>
          <p className="quiet">Try a payment that is on hold or blocked: the bank asks AegisPay first and refuses.</p>
          <div className="row"><input aria-label="Payment number" placeholder="Payment number, for example P21804" required value={id} onChange={(e) => setId(e.target.value)} /><button disabled={busy}>Pay</button></div>
          {refused && <ErrorNote><b>Refused.</b> {refused}</ErrorNote>}
          {sent && <p className="note good" role="status">{sent}</p>}
        </form>
      </Panel>}
      {tab === "Refused" && <Panel title="Refused payments">
        {b.refused.length === 0 && <p className="quiet">The bank has not refused any payment yet.</p>}
        <div className="scroll"><table className="grid"><thead><tr><th>When</th><th>Payment</th><th>Tried by</th><th>Why it was refused</th></tr></thead>
          <tbody>{b.refused.map((r) => <tr key={r.audit_id}><td>{time(r.created_at)}</td><td><Link to={"/payments/" + r.payment_id}>{r.payment_id}</Link></td><td>{r.actor}</td><td className="why">{r.details.reason}</td></tr>)}</tbody></table></div>
      </Panel>}
      {tab === "Transfers" && <Panel title="Transfers">
        <div className="scroll"><table className="grid"><thead><tr><th>Transfer</th><th>Payment</th><th>To</th><th className="num">Amount</th><th>Paid by</th></tr></thead>
          <tbody>{b.transfers.map((t) => <tr key={t.transfer_id}><td>{t.transfer_id}<small>{time(t.paid_at)}</small></td><td><Link to={"/payments/" + t.payment_id}>{t.payment_id}</Link></td>
            <td><Named name={t.vendor_name}>{t.vendor_name}<small>{t.account_number} ({t.ifsc})</small></Named></td><td className="num">{money(t.amount)}</td><td>{t.username ?? "Before the demo"}</td></tr>)}</tbody></table></div>
        <Pager page={page} total={b.total} size={10} go={setPage} />
      </Panel>}
    </>
  );
}
