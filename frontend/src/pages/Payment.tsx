import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api, type Contact, type Details, type Policy, type Simulation, type User } from "../api";
import { AuditList } from "./Audit";
import { Badge, BillImage, date, ErrorNote, Loading, money, Panel, ruleName, time, useAction, useLoad } from "../ui";

export function PaymentPage({ user }: { user: User }) {
  const { id } = useParams();
  const { data: d, error, set } = useLoad<Details>("/payments/" + encodeURIComponent(id!));
  if (!d || error) return <Loading error={error} />;
  if (d.payment.payment_id !== id) return <Loading />;
  const p = d.payment, a = d.assessment, waiting = p.status === "HELD" || p.status === "BLOCKED";
  return (
    <>
      <div className="title">
        <div><h1>{money(p.amount)} to {p.vendor_name}</h1><p className="quiet">{p.payment_id} · invoice {p.invoice_number} · requested {time(p.requested_at)}{p.submitted_by_name && ` by ${p.submitted_by_name}`}</p></div>
        <Badge of={p.status} />
      </div>
      {!a ? <p className="note">This payment was made before AegisPay was installed, so it was never checked.</p> : (
        <>
          <Pay d={d} user={user} done={set} />
          <Score d={d} />
          <div className="two wide-left">
            <div>
              <Panel title="Evidence">
                <p className="quiet">Found by the rules. Anyone can check these on the documents.</p>
                {d.factors!.every((f) => f.rule.startsWith("model_")) && <p>No rule found a problem.</p>}
                <ul className="findings">
                  {d.factors!.filter((f) => !f.rule.startsWith("model_")).map((f) => <li key={f.rule}><span>{f.reason}</span><b>+{f.points}</b>{f.minimum_decision && <Badge of={f.minimum_decision} />}</li>)}
                </ul>
                {a.explanation.not_checked.length > 0 && <div className="note"><b>Not checked</b> (missing data, so not proven safe)<ul>{a.explanation.not_checked.map((t) => <li key={t}>{ruleName(t)}</li>)}</ul></div>}
                {a.low_confidence && <p className="note">New vendor with little history, so this score is less certain.</p>}
              </Panel>
              <Models a={a} holds={d.factors!.map((f) => f.rule)} />
            </div>
            <div>
              <Documents d={d} />
              {d.bill && <Panel title="The bill"><p className="quiet">{d.bill.filename}. Click it to see it full size.</p><div className="thumb"><BillImage id={d.bill.document_id} /></div></Panel>}
              <Panel title="Who to contact">
                <p className="quiet">Use only a safe contact to confirm a bank change. AegisPay does not call or email anyone.</p>
                <Contacts list={d.contacts} />
              </Panel>
            </div>
          </div>
          <div className="two">
            {/* The key clears both forms when another payment is opened. */}
            <WhatIf key={"w" + p.payment_id} d={d} />
            <Panel title="Decision">
              {waiting ? <Review key={"r" + p.payment_id} d={d} user={user} done={set} />
                : d.reviews!.length === 0 ? <p>Approved automatically. No review was needed.</p>
                : d.reviews!.map((r) => <p key={r.review_id}><b>{r.username}</b> {r.decision === "APPROVE" ? "released" : "rejected"} this payment on {time(r.reviewed_at)}:<br />“{r.comments}”</p>)}
            </Panel>
          </div>
        </>
      )}
      <div className="two">
        <Panel title="Earlier payments to this vendor">
          <div className="scroll short"><table><tbody>
            {d.history.filter((h) => h.payment_id !== p.payment_id).map((h) => (
              <tr key={h.payment_id}><td><Link to={"/payments/" + h.payment_id}>{h.payment_id}</Link></td><td>{date(h.requested_at)}</td><td className="num">{money(h.amount)}</td><td><Badge of={h.status} /></td></tr>
            ))}
          </tbody></table></div>
        </Panel>
        <Panel title="History of this payment"><AuditList items={d.audit} /></Panel>
      </div>
    </>
  );
}

/** The firewall in one line: may this money leave, and if not, who can change that? */
function Pay({ d, user, done }: { d: Details; user: User; done: (d: Details) => void }) {
  const { busy, error, run } = useAction();
  const p = d.payment, own = p.submitted_by === user.user_id;
  const released = d.reviews?.find((r) => r.decision === "APPROVE")?.username;
  const payer = p.submitted_by ? own : released !== user.username;      // the same rule as in the backend
  const open = p.status === "RELEASED" && payer;
  const text = {
    RELEASED: open ? (released ? `Released by ${released}. You can pay it now.` : "AegisPay allows this payment. You can send it now.") : p.submitted_by ? `Ready. Waiting for ${p.submitted_by_name} to pay it, because they requested it.` : "You released this payment, so someone else must pay it.",
    HELD: own ? "Sent for review. Another clerk or the manager must release it, then you can pay it." : `Paused. Release or reject it below.${p.submitted_by_name ? ` If you release it, ${p.submitted_by_name} pays it.` : ""}`,
    BLOCKED: "Blocked. Only the manager can release it.",
    REJECTED: "Rejected. This payment will not be paid.",
    PENDING: "Not checked yet.",
    PAID: d.transfer ? `Paid on ${time(d.transfer.paid_at)}. Transfer ${d.transfer.transfer_id}.` : "Paid.",
  }[p.status];
  return (
    <section className={"paybar " + ({ RELEASED: "good", PAID: "good", HELD: "warn", BLOCKED: "bad" } as Record<string, string>)[p.status]}>
      <p>{text}</p>
      {p.status !== "PAID" && p.status !== "REJECTED" && <button disabled={!open || busy} onClick={() => run(async () => done(await api(`/payments/${p.payment_id}/pay`, {})))}>{busy ? "Paying…" : `Pay ${money(p.amount)}`}</button>}
      <ErrorNote>{error}</ErrorNote>
    </section>
  );
}

function Score({ d }: { d: Details }) {
  const a = d.assessment!, hold = d.policy!.hold_from, block = d.policy!.block_above;
  const parts = [["Rules", a.rule_points, 60, "s1"], ["XGBoost: looks like past fraud", a.fraud_points, 30, "s2"], ["Isolation Forest: unusual", a.unusual_points, 10, "s3"]] as const;
  const sum = Math.round(a.rule_points + a.fraud_points + a.unusual_points);
  return (
    <section className="panel score">
      <div className="big"><strong>{a.risk_score}</strong><span>out of 100</span></div>
      <div className="grow">
        <p className="summary">{a.explanation.summary}</p>
        <div className="track" role="img" aria-label={`Risk score ${a.risk_score}. Hold starts at ${hold}, block above ${block}.`}>
          {parts.map(([name, v, , c]) => v > 0 && <i key={name} className={c} style={{ width: v + "%" }} />)}
          <u style={{ left: hold + "%" }}><span>Hold from {hold}</span></u><u style={{ left: block + "%" }}><span>Block above {block}</span></u>
        </div>
        <p className="legend">{parts.map(([name, v, max, c]) => <span key={name}><i className={c} />{name} <b>{Math.round(v * 10) / 10}</b> of {max}</span>)}</p>
        {sum !== a.risk_score && Math.abs(sum - a.risk_score) > 1 && <p className="quiet">The parts add up to {sum}, but a finding below requires at least this decision, so the score was moved to {a.risk_score}.</p>}
      </div>
    </section>
  );
}

function Models({ a, holds }: { a: NonNullable<Details["assessment"]>; holds: string[] }) {
  const f = a.explanation.fraud, u = a.explanation.unusual;
  if (!f || !u) return <Panel title="What the models think"><p>The models were not used, so this score comes from the rules only.</p></Panel>;
  const all = [...f.raises, ...f.lowers], most = Math.max(0.5, ...all.map((x) => Math.abs(x.push)));
  return (
    <Panel title="What the models think">
      <p className="quiet">An opinion based on past payments, not proof.</p>
      <h3>Looks like past fraud: {pct(f.probability)} {holds.includes("model_fraud") && <Badge of="HOLD" />}</h3>
      <ul className="pushes">
        <li className="heads"><span>Fact</span><span>Lowers</span><span>Raises</span></li>
        {all.map((x) => (
          <li key={x.fact}><span>{x.text}</span>
            <div className="low">{x.push < 0 && <><em>{x.push.toFixed(2).replace("-", "−")}</em><b style={{ width: `${(-x.push / most) * 60}%` }} /></>}</div>
            <div className="high">{x.push > 0 && <><b style={{ width: `${(x.push / most) * 60}%` }} /><em>+{x.push.toFixed(2)}</em></>}</div></li>
        ))}
      </ul>
      <h3>More unusual than {Math.min(99.9, Math.floor(u.score * 10) / 10)}% of past payments {holds.includes("model_unusual") && <Badge of="HOLD" />}</h3>
      {u.because.length > 0 && <ul>{u.because.map((t) => <li key={t}>{t}</li>)}</ul>}
    </Panel>
  );
}
const pct = (p: number) => (p > 0.99 ? "over 99%" : p < 0.01 ? "under 1%" : Math.round(p * 100) + "%");

function Documents({ d }: { d: Details }) {
  const p = d.payment, o = d.purchase_order;
  const bank = d.bank_accounts.find((b) => b.account_number === p.destination_account);
  const line = (name: string, inv: string, po: string | null, differs = false) => <tr key={name}><th>{name}</th><td className="num">{inv}</td><td className={"num" + (differs ? " differs" : "")}>{po ?? "–"}{differs && <small>different</small>}</td></tr>;
  return (
    <Panel title="Documents">
      <table className="compare">
        <thead><tr><td /><th className="num">Invoice</th><th className="num">{o ? `Order ${o.po_id}` : "No order"}</th></tr></thead>
        <tbody>
          {line("Quantity", String(p.quantity), o && String(o.quantity), !!o && o.quantity !== p.quantity)}
          {line("Unit price", money(p.unit_price), o && money(o.unit_price), !!o && o.unit_price !== p.unit_price)}
          {line("Total", money(p.invoice_amount), o && money(o.approved_amount), !!o && o.approved_amount !== p.invoice_amount)}
          {line("Date", date(p.invoice_date), o && date(o.order_date))}
        </tbody>
      </table>
      <dl className="facts">
        {o && <><dt>Item</dt><dd>{o.item}</dd></>}
        <dt>Paying to</dt><dd>{p.destination_account} ({p.destination_ifsc})<small>{!bank ? "Not on record for this vendor" : `Added ${date(bank.added_at)}, ${bank.verified_at ? "verified" : "not verified"}`}</small></dd>
        <dt>Vendor</dt><dd>{p.vendor_id}, {p.category}<small>Registered {date(p.registered_at)}, identity {p.kyc_verified ? "verified" : "not verified"}</small></dd>
      </dl>
    </Panel>
  );
}

function Contacts({ list, pick, picked }: { list: Contact[]; pick?: (id: string) => void; picked?: string }) {
  if (!list.length) return <p>No contacts on record. Keep this payment on hold until the vendor is verified another way.</p>;
  return (
    <ul className="contacts">
      {list.map((c) => {
        const body = <><span>{c.value}<small>{c.current ? "Current" : "Earlier"} {c.channel.toLowerCase()}: {c.reason}</small></span><em className={"badge " + (c.safe ? "good" : "bad")}><i aria-hidden>{c.safe ? "✓" : "✕"}</i>{c.safe ? "Safe" : "Do not use"}</em></>;
        return <li key={c.contact_id}>{pick ? <label><input type="radio" checked={picked === c.contact_id} disabled={!c.safe} onChange={() => pick(c.contact_id)} />{body}</label> : body}</li>;
      })}
    </ul>
  );
}

/** Ticks for checks, plus the contact when the bank account is one of them. */
function CheckList({ d, checks, setChecks, contact, setContact }: { d: Details; checks: string[]; setChecks: (c: string[]) => void; contact: string; setContact: (c: string) => void }) {
  const useful = d.checks!.filter((c) => c.relevant);
  if (!useful.length) return <p className="quiet">No single check would settle this payment. Compare the documents yourself.</p>;
  return (
    <>
      {useful.map((c) => (
        <label key={c.id} className="tick"><input type="checkbox" checked={checks.includes(c.id)} onChange={(e) => setChecks(e.target.checked ? [...checks, c.id] : checks.filter((x) => x !== c.id))} />{c.label}</label>
      ))}
      {checks.includes("bank_confirmed") && <fieldset><legend>Confirmed through</legend><Contacts list={d.contacts} pick={setContact} picked={contact} /></fieldset>}
    </>
  );
}

const SETTINGS: [string, string][] = [["hold_from", "Hold from score"], ["block_above", "Block above score"], ["po_tolerance_pct", "Allowed above order (%)"], ["approval_limit", "Approval limit (₹)"]];

function WhatIf({ d }: { d: Details }) {
  const [checks, setChecks] = useState<string[]>([]);
  const [contact, setContact] = useState("");
  const [typed, setTyped] = useState<Record<string, string>>({});
  const [r, setR] = useState<Simulation | null>(null);
  const { busy, error, run } = useAction();
  const policy: Policy = Object.fromEntries(Object.entries(typed).filter(([k, v]) => v.trim() !== "" && Number(v) !== d.policy![k]).map(([k, v]) => [k, Number(v)]));
  const change = <T,>(f: (v: T) => void) => (v: T) => { setR(null); f(v); };
  return (
    <Panel title="What if…">
      <p className="quiet">A simulation. The real payment does not change.</p>
      <CheckList d={d} checks={checks} setChecks={change(setChecks)} contact={contact} setContact={change(setContact)} />
      <details><summary>Try different policy settings</summary><div className="fields">
        {SETTINGS.map(([k, name]) => <label key={k}>{name}<input type="number" min="1" step="any" placeholder={String(d.policy![k])} value={typed[k] ?? ""} onChange={(e) => change(setTyped)({ ...typed, [k]: e.target.value })} /></label>)}
      </div></details>
      <ErrorNote>{error}</ErrorNote>
      <button className="second" disabled={busy || (!checks.length && !Object.keys(policy).length) || (checks.includes("bank_confirmed") && !contact)}
        onClick={() => { setR(null); void run(async () => setR(await api(`/payments/${d.payment.payment_id}/what-if`, { checks, policy, contact_id: contact || null }))); }}>Simulate</button>
      {r && (
        <div className="result" role="status">
          <p className="change"><strong>{r.before.score}</strong><Badge of={r.before.decision} /><span aria-label="becomes">→</span><strong>{r.after.score}</strong><Badge of={r.after.decision} /></p>
          {r.diff.settled.length > 0 && <><b>Settled</b><ul>{r.diff.settled.map((t) => <li key={t}>{t}</li>)}</ul></>}
          {r.diff.new.length > 0 && <><b>New or changed</b><ul>{r.diff.new.map((t) => <li key={t}>{t}</li>)}</ul></>}
          {!r.diff.settled.length && !r.diff.new.length && <p>None of the reasons change.</p>}
        </div>
      )}
    </Panel>
  );
}

function Review({ d, user, done }: { d: Details; user: User; done: (d: Details) => void }) {
  const [checks, setChecks] = useState<string[]>([]);
  const [contact, setContact] = useState("");
  const [comments, setComments] = useState("");
  const { busy, error, run } = useAction();
  const p = d.payment;
  if (p.submitted_by === user.user_id) return <p className="note">You submitted this payment, so someone else must review it.</p>;
  const adminOnly = p.status === "BLOCKED" && user.role !== "MANAGER";
  const bankOpen = d.checks!.some((c) => c.id === "bank_confirmed" && c.relevant) && !(checks.includes("bank_confirmed") && contact);
  const send = (decision: string) => run(async () => done(await api(`/payments/${p.payment_id}/review`, { decision, comments, checks, contact_id: contact || null })));
  const written = comments.trim().length >= 5;
  return (
    <>
      <p className="quiet">Tick only the checks you really did. Your name and comment go into the audit log.</p>
      <CheckList d={d} checks={checks} setChecks={setChecks} contact={contact} setContact={setContact} />
      <label>Comment<textarea rows={3} maxLength={1000} placeholder="What did you check, and what did you find?" value={comments} onChange={(e) => setComments(e.target.value)} /></label>
      {adminOnly ? <p className="note">This payment is blocked. You can reject it, but only the manager can release it.</p>
        : bankOpen && <p className="note">To release it, first confirm the bank account through a safe contact.</p>}
      <ErrorNote>{error}</ErrorNote>
      <div className="row">
        <button disabled={busy || !written || adminOnly || bankOpen} onClick={() => send("APPROVE")}>Release for payment</button>
        <button className="danger" disabled={busy || !written} onClick={() => send("REJECT")}>Reject payment</button>
      </div>
    </>
  );
}
