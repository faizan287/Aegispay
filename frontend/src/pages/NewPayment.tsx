import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api, type Details, type Vendor, type VendorDetails } from "../api";
import { ErrorNote, money, Panel, useAction, useLoad } from "../ui";

const day = (plus = 0) => { const d = new Date(Date.now() + plus * 864e5); return new Date(d.getTime() - d.getTimezoneOffset() * 6e4).toISOString().slice(0, 10); };
const BLANK = { invoice_number: "", po_id: "", quantity: "1", unit_price: "", invoice_amount: "", payment_amount: "", invoice_date: day(), due_date: day(30), destination_account: "", destination_ifsc: "" };

export function NewPaymentPage() {
  const [search, setSearch] = useState("");
  const [query, setQuery] = useState("");
  const [vendorId, setVendor] = useState("");
  const [f, setF] = useState(BLANK);
  const { data: found, error: searchError } = useLoad<Vendor[]>(vendorId ? null : "/vendors?search=" + encodeURIComponent(query));
  const { data: v, error: vendorError } = useLoad<VendorDetails>(vendorId ? "/vendors/" + encodeURIComponent(vendorId) : null);
  const { busy, error, run } = useAction();
  const navigate = useNavigate();
  useEffect(() => { const t = setTimeout(() => setQuery(search.trim()), 250); return () => clearTimeout(t); }, [search]);

  const field = (name: keyof typeof BLANK, label: string, more: object = {}) => (
    <label>{label}<input required value={f[name]} onChange={(e) => {
      const n = { ...f, [name]: e.target.value };
      if (name === "quantity" || name === "unit_price") {   // the usual case; both totals can still be typed over
        const total = Number(n.quantity) * Number(n.unit_price);
        n.invoice_amount = n.payment_amount = total > 0 ? total.toFixed(2) : "";
      }
      if (name === "invoice_amount") n.payment_amount = e.target.value;
      setF(n);
    }} {...more} /></label>
  );
  const pickOrder = (id: string) => {
    const o = v!.purchase_orders.find((x) => x.po_id === id);
    setF({ ...f, po_id: id, ...(o && { quantity: String(o.quantity), unit_price: String(o.unit_price), invoice_amount: String(o.approved_amount), payment_amount: String(o.approved_amount) }) });
  };
  const cash = { type: "number", min: "0.01", step: "0.01" };

  return (
    <>
      <div className="title"><div><h1>Check an invoice</h1><p className="quiet">Enter an invoice and its payment request. AegisPay decides at once.</p></div></div>
      {!vendorId || !v ? (
        <Panel title="Which vendor sent it?">
          <input type="search" autoFocus aria-label="Search vendors" placeholder="Vendor name or ID" value={search} onChange={(e) => setSearch(e.target.value)} />
          <ErrorNote>{searchError ?? vendorError}</ErrorNote>
          <ul className="choices">{found?.map((x) => <li key={x.vendor_id}><button className="plain" onClick={() => { setVendor(x.vendor_id); setF(BLANK); }}>{x.vendor_name}<small>{x.vendor_id}, {x.category}</small></button></li>)}</ul>
          {found?.length === 0 && <p className="quiet">No vendor matches.</p>}
        </Panel>
      ) : (
        <form className="panel" onSubmit={(e) => {
          e.preventDefault();
          void run(async () => {
            const d = await api<Details>("/payments", { ...f, vendor_id: vendorId, po_id: f.po_id || null, quantity: Number(f.quantity) });
            navigate("/payments/" + d.payment.payment_id);
          });
        }}>
          <header><h2>{v.vendor_name}</h2><button type="button" className="plain" onClick={() => setVendor("")}>Change vendor</button></header>
          <div className="fields">
            {field("invoice_number", "Invoice number", { maxLength: 64, autoFocus: true })}
            <label>Purchase order<select value={f.po_id} onChange={(e) => pickOrder(e.target.value)}><option value="">No purchase order</option>
              {v.purchase_orders.map((o) => <option key={o.po_id} value={o.po_id}>{o.po_id}: {o.item}, {money(o.approved_amount)}{o.billed ? ` (${money(o.billed)} already billed)` : ""}</option>)}</select></label>
            {field("quantity", "Quantity", { type: "number", min: 1, step: 1 })}
            {field("unit_price", "Unit price (₹)", cash)}
            {field("invoice_amount", "Invoice total (₹)", cash)}
            {field("payment_amount", "Amount to pay (₹)", cash)}
            {field("invoice_date", "Invoice date", { type: "date" })}
            {field("due_date", "Due date", { type: "date", min: f.invoice_date })}
            {field("destination_account", "Pay to bank account", { list: "accounts", maxLength: 64, autoComplete: "off" })}
            {field("destination_ifsc", "IFSC code", { maxLength: 64 })}
          </div>
          <div className="row">
            <span className="quiet">Accounts on record:</span>
            {v.bank_accounts.map((b) => <button type="button" key={b.account_id} className="chip" onClick={() => setF({ ...f, destination_account: b.account_number, destination_ifsc: b.ifsc })}>{b.account_number}{!b.verified_at && " (not verified)"}</button>)}
          </div>
          <ErrorNote>{error}</ErrorNote>
          <button disabled={busy}>{busy ? "Checking…" : "Check this payment"}</button>
        </form>
      )}
    </>
  );
}
