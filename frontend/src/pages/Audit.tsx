import { Search, ShieldCheck } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { api, type AuditEntry } from "../api";
import { count, ErrorNote, Face, Loading, Pager, Panel, time, useAction, useLoad } from "../ui";

const EVENTS: Record<string, string> = { ASSESSED: "Checked", REVIEWED: "Reviewed", SUBMITTED: "Submitted", POLICY_CHANGED: "Policy changed", INSTALLED: "Installed", PAID: "Paid", VENDOR_ADDED: "Vendor registered", ORDER_ADDED: "Purchase order added", PAY_REFUSED: "Payment refused" };

function tell({ event, details: d }: AuditEntry): string {
  if (event === "ASSESSED") return `Score ${d.score}, ${String(d.decision).toLowerCase()}. ${(d.reasons as string[]).join(". ")}`;
  if (event === "REVIEWED") return `${d.decision === "APPROVE" ? "Released" : "Rejected"}: “${d.comments}”${d.contact_used ? ` Confirmed through ${d.contact_used}.` : ""}`;
  if (event === "SUBMITTED") {
    const diff = Object.entries((d.changed_from_bill ?? {}) as Record<string, [string, string | null]>).map(([k, [a, b]]) => `${k.replaceAll("_", " ")} ${a} → ${b ?? "empty"}`);
    return `Invoice ${d.invoice_number}, ₹${d.payment_amount} to account ${d.destination_account}.` + (d.bill ? ` Read from ${d.bill}, checked by the clerk. ${diff.length ? "The clerk changed: " + diff.join(", ") : "Nothing was changed"}.` : " Typed by hand.");
  }
  if (event === "PAID") return `₹${d.amount} sent to account ${d.account}, transfer ${d.transfer_id}`;
  if (event === "VENDOR_ADDED") return `${d.vendor_name} (${d.vendor_id}), account ${d.account_number}. Identity ${d.identity_checked ? "checked" : "not checked"}, bank account ${d.bank_checked ? "confirmed" : "not confirmed"}.`;
  if (event === "ORDER_ADDED") return `${d.po_id} for ${d.vendor_id}: ${d.quantity} × ${d.item}, ₹${d.approved_amount}`;
  if (event === "PAY_REFUSED") return String(d.reason);
  if (event === "POLICY_CHANGED") return `${Object.entries(d.changed as Record<string, number[]>).map(([k, [a, b]]) => `${k.replaceAll("_", " ")} ${a} → ${b}`).join(", ")}. “${d.reason}”`;
  if (event === "INSTALLED") return `${d.imported_payments} older payments imported`;
  return JSON.stringify(d);
}

export const AuditList = ({ items }: { items: AuditEntry[] }) => items.length === 0 ? <p className="quiet">Nothing is recorded.</p> : (
  <ol className="audit">{items.map((e) => (
    <li key={e.audit_id}><b>{EVENTS[e.event] ?? e.event}</b> by {e.actor}{e.payment_id && <> · <Link to={"/payments/" + e.payment_id}>{e.payment_id}</Link></>}
      <span>{tell(e)}</span><small>{time(e.created_at)} · entry {e.audit_id} · {e.row_hash.slice(0, 12)}…</small></li>
  ))}</ol>
);

/** The outcome of an entry: [colour, sign, words]. */
function outcome({ event, details: d }: AuditEntry): [string, string, string] {
  if (event === "ASSESSED") return d.decision === "BLOCK" ? ["bad", "✕", "Blocked"] : d.decision === "HOLD" ? ["warn", "‖", "Held"] : ["good", "✓", "Approved"];
  if (event === "REVIEWED") return d.decision === "APPROVE" ? ["good", "✓", "Released"] : ["off", "–", "Rejected"];
  if (event === "PAY_REFUSED") return ["bad", "✕", "Refused"];
  return event === "PAID" ? ["good", "₹", "Paid"] : ["off", "✓", "Saved"];
}

type Proof = { entries: number; intact: boolean; broken_entries: number[]; latest_hash: string };

export function AuditPage() {
  const [q, setQ] = useState({ search: "", actor: "", event: "", page: 1 });
  const [typed, setTyped] = useState("");
  const [picked, pick] = useState(0);
  const record = useRef<HTMLDivElement>(null);
  useEffect(() => { if (typed.trim() === q.search) return; const t = setTimeout(() => setQ({ ...q, search: typed.trim(), page: 1 }), 300); return () => clearTimeout(t); }, [typed]);
  const { data, error } = useLoad<{ total: number; actors: string[]; items: AuditEntry[] }>("/audit?" + new URLSearchParams({ ...q, page: String(q.page) }));
  const [proof, setProof] = useState<Proof | null>(null);
  const { busy, error: failed, run } = useAction();
  const e = data?.items.find((x) => x.audit_id === picked) ?? data?.items[0];
  return (
    <>
      <div className="title"><div><h1>Audit log</h1><p className="quiet">Who did what, and when. Select an entry to read its full record.</p></div>
        <button disabled={busy} onClick={() => run(async () => setProof(await api("/audit/verify")))}><ShieldCheck aria-hidden />{busy ? "Checking…" : "Check for tampering"}</button></div>
      <ErrorNote>{failed}</ErrorNote>
      {proof && <p role="status" className={"note " + (proof.intact ? "good" : "bad")}>{proof.intact ? `All ${count(proof.entries)} entries are intact.` : `Tampering found. First broken entries: ${proof.broken_entries.slice(0, 10).join(", ")}.`}
        <small>Latest seal: {proof.latest_hash}. Keep a copy somewhere else: if someone rebuilds the whole log, this seal will no longer match.</small></p>}
      {!data ? <Loading error={error} /> : <>
        <Panel>
          <div className="filters">
            <label className="find wide"><Search aria-hidden /><input type="search" aria-label="Search by payment number" placeholder="Payment number" value={typed} onChange={(x) => setTyped(x.target.value)} /></label>
            <select aria-label="Who" value={q.actor} onChange={(x) => setQ({ ...q, actor: x.target.value, page: 1 })}><option value="">Everyone</option>{data.actors.map((a) => <option key={a}>{a}</option>)}</select>
            <select aria-label="Action" value={q.event} onChange={(x) => setQ({ ...q, event: x.target.value, page: 1 })}><option value="">All actions</option>{Object.entries(EVENTS).map(([id, name]) => <option key={id} value={id}>{name}</option>)}</select>
          </div>
          {data.items.length === 0 ? <p className="quiet">No entry matches.</p> : (
            <div className="scroll"><table className="grid pick"><thead><tr><th>Time</th><th>Who</th><th>Action</th><th>Payment</th><th>Result</th></tr></thead>
              <tbody>{data.items.map((x) => (
                <tr key={x.audit_id} className={x === e ? "on" : ""} onClick={() => { pick(x.audit_id); requestAnimationFrame(() => record.current?.scrollIntoView({ block: "nearest" })); }}><td className="when">{time(x.created_at)}</td><td><Who name={x.actor} /></td>
                  <td><button className="plain" aria-pressed={x === e}>{EVENTS[x.event] ?? x.event}</button></td><td>{x.payment_id ?? "–"}</td><td><Outcome e={x} /></td></tr>
              ))}</tbody></table></div>
          )}
          <Pager page={q.page} total={data.total} size={10} go={(page) => setQ({ ...q, page })} />
        </Panel>
        <div ref={record}>{e && <Panel title="Full record" side={<span className="quiet">Entry {e.audit_id}</span>}>
          <dl className="record">
            <dt>What happened</dt><dd>{EVENTS[e.event] ?? e.event} by {e.actor}</dd><dt>Details</dt><dd>{tell(e)}</dd><dt>Time</dt><dd>{time(e.created_at)}</dd>
            {e.payment_id && <><dt>Payment</dt><dd><Link to={"/payments/" + e.payment_id}>{e.payment_id}</Link></dd></>}
            <dt>Seal</dt><dd><code>{e.row_hash}</code><small>Made from this entry and the one before it, so a later change can be detected.</small></dd>
          </dl>
        </Panel>}</div>
      </>}
    </>
  );
}

const Outcome = ({ e }: { e: AuditEntry }) => { const [tone, sign, words] = outcome(e); return <span className={"badge " + tone}><i aria-hidden>{sign}</i>{words}</span>; };
const Who = ({ name }: { name: string }) => <div className="named">{name === "AegisPay" ? <i className="face small t0" aria-hidden><ShieldCheck /></i> : <Face name={name} kind="small round" />}<div>{name}</div></div>;
