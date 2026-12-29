import { ShieldCheck } from "lucide-react";
import { useState } from "react";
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

const AuditTable = ({ items }: { items: AuditEntry[] }) => (
  <div className="scroll"><table className="grid"><thead><tr><th>Time</th><th>Who</th><th>What happened</th><th>Payment</th><th>Result</th><th>Seal</th></tr></thead>
    <tbody>{items.map((e) => {
      const [tone, sign, words] = outcome(e), system = e.actor === "AegisPay";
      return (
        <tr key={e.audit_id}><td className="when">{time(e.created_at)}<small>Entry {e.audit_id}</small></td>
          <td><div className="named">{system ? <i className="face small t0" aria-hidden><ShieldCheck /></i> : <Face name={e.actor} kind="small round" />}<div>{e.actor}</div></div></td>
          <td className="why dark"><b>{EVENTS[e.event] ?? e.event}</b><small>{tell(e)}</small></td>
          <td>{e.payment_id ? <Link to={"/payments/" + e.payment_id}>{e.payment_id}</Link> : "–"}</td>
          <td><span className={"badge " + tone}><i aria-hidden>{sign}</i>{words}</span></td><td className="mono" title={e.row_hash}>{e.row_hash.slice(0, 8)}…</td></tr>
      );
    })}</tbody></table></div>
);

type Proof = { entries: number; intact: boolean; broken_entries: number[]; latest_hash: string };

export function AuditPage() {
  const [page, setPage] = useState(1);
  const { data, error } = useLoad<{ total: number; items: AuditEntry[] }>("/audit?page=" + page);
  const [proof, setProof] = useState<Proof | null>(null);
  const { busy, error: failed, run } = useAction();
  return (
    <>
      <div className="title"><div><h1>Audit log</h1><p className="quiet">Every entry is sealed with the one before it, so a later change can be detected.</p></div>
        <button disabled={busy} onClick={() => run(async () => setProof(await api("/audit/verify")))}>{busy ? "Checking…" : "Check for tampering"}</button></div>
      <ErrorNote>{failed}</ErrorNote>
      {proof && <p role="status" className={"note " + (proof.intact ? "good" : "bad")}>{proof.intact ? `All ${count(proof.entries)} entries are intact.` : `Tampering found. First broken entries: ${proof.broken_entries.slice(0, 10).join(", ")}.`}
        <small>Latest seal: {proof.latest_hash}. Keep a copy somewhere else: if someone rebuilds the whole log, this seal will no longer match.</small></p>}
      {!data ? <Loading error={error} /> : <Panel><AuditTable items={data.items} /><Pager page={page} total={data.total} size={50} go={setPage} /></Panel>}
    </>
  );
}
