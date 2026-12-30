import { ArrowRight, Building2, Clock, Landmark, ShieldAlert } from "lucide-react";
import { useRef, useState } from "react";
import { Link } from "react-router-dom";
import type { Details, Row, User } from "../api";
import { Badge, Loading, money, Named, Pager, Panel, Risk, ruleName, time, useLoad } from "../ui";

const TABS = [["MINE", "For you"], ["HELD", "Held"], ["BLOCKED", "Blocked"], ["WAITING", "All"]] as const;

/** The to-do list: pick a stopped payment on the left, see why on the right. */
export function ReviewPage({ user }: { user: User }) {
  const [status, setStatus] = useState<string>("MINE");
  const [page, setPage] = useState(1);
  const [picked, pick] = useState("");
  const side = useRef<HTMLDivElement>(null);
  const { data, error } = useLoad<{ total: number; items: Row[] }>(`/payments?status=${status}&page=${page}&size=8`);
  const chosen = data?.items.find((r) => r.payment_id === picked) ?? data?.items[0];
  const show = (s: string, p: number) => { setStatus(s); setPage(p); pick(""); };
  return (
    <>
      <div className="title"><div><h1>Review</h1><p className="quiet">{user.role === "MANAGER" ? "You can settle held and blocked payments, except your own." : "You can settle held payments, except your own. Only the manager can release a blocked one."}</p></div></div>
      {!data ? <Loading error={error} /> : (
        <div className="two review">
          <Panel title="Stopped payments" side={<div className="tabs" role="group" aria-label="Status">{TABS.map(([id, name]) => <button key={id} aria-pressed={status === id} onClick={() => show(id, 1)}>{name}</button>)}</div>}>
            {data.items.length === 0 ? <p className="quiet">Nothing is waiting here.</p> : (
              <div className="scroll"><table className="grid pick">
                <thead><tr><th>Vendor</th><th>Risk</th><th>Status</th><th className="num">Amount</th></tr></thead>
                <tbody>{data.items.map((r) => (
                  <tr key={r.payment_id} className={r === chosen ? "on" : ""} onClick={() => { pick(r.payment_id); if (window.innerWidth <= 1100) side.current?.scrollIntoView({ block: "start" }); }}>
                    <td><Named name={r.vendor_name}><button className="plain" aria-pressed={r === chosen}>{r.vendor_name}</button><small>{r.payment_id}</small></Named></td>
                    <td><Risk score={r.risk_score} decision={r.decision} /></td><td><Badge of={r.status} /></td><td className="num strong">{money(r.amount)}</td></tr>
                ))}</tbody>
              </table></div>
            )}
            <Pager page={page} total={data.total} size={8} go={(p) => show(status, p)} />
          </Panel>
          <div ref={side}>{chosen && <Preview row={chosen} />}</div>
        </div>
      )}
    </>
  );
}

function Preview({ row }: { row: Row }) {
  const { data, error } = useLoad<Details>("/payments/" + row.payment_id);
  const d = data?.payment.payment_id === row.payment_id ? data : null, a = d?.assessment;
  const bank = d?.bank_accounts.find((b) => b.account_number === d.payment.destination_account);
  return (
    <Panel className="preview">
      <h2><ShieldAlert aria-hidden />Why it was stopped</h2>
      <div className={"gauge " + row.decision}><p>Risk score<strong>{row.risk_score}<small>/100</small></strong></p><i><b style={{ width: (row.risk_score ?? 0) + "%" }} /></i><span>{row.summary?.replace(/^[^:]*: /, "")}</span></div>
      <dl className="pair"><div><dt>Payment</dt><dd>{row.payment_id}</dd></div><div><dt>Amount</dt><dd>{money(row.amount)}</dd></div></dl>
      {!d || !a ? <Loading error={error} /> : (
        <>
          <ul className="cards">
            <li><Building2 aria-hidden /><div>{d.payment.vendor_name}<small>{d.payment.category}</small></div></li>
            <li><Landmark aria-hidden /><div>{d.payment.destination_account}<small>{!bank ? "Not on record for this vendor" : bank.verified_at ? "Verified account" : "Account not verified"}</small></div></li>
            <li><Clock aria-hidden /><div>{time(row.requested_at)}<small>Requested{d.payment.submitted_by_name && ` by ${d.payment.submitted_by_name}`}</small></div></li>
          </ul>
          <h3>Risk factors</h3>
          <p className="chips">{d.factors!.map((f) => <span key={f.rule}>{ruleName(f.rule)}</span>)}</p>
        </>
      )}
      <Link className="button" to={"/payments/" + row.payment_id}>{row.status === "HELD" || row.status === "BLOCKED" ? "Review this payment" : "Open this payment"}<ArrowRight aria-hidden /></Link>
    </Panel>
  );
}
