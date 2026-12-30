import { UploadCloud } from "lucide-react";
import { useEffect, useState, type ReactNode } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api, type Bill, type Details, type Read, type Vendor, type VendorDetails } from "../api";
import { BillImage, ErrorNote, Face, Loading, money, Panel, Steps, useAction, useLoad } from "../ui";

const day = (plus = 0) => { const d = new Date(Date.now() + plus * 864e5); return new Date(d.getTime() - d.getTimezoneOffset() * 6e4).toISOString().slice(0, 10); };
const BLANK = { invoice_number: "", po_id: "", quantity: "1", unit_price: "", invoice_amount: "", payment_amount: "", invoice_date: day(), due_date: day(30), destination_account: "", destination_ifsc: "" };
type Form = typeof BLANK;
const STEPS = ["Upload the bill", "Compare the details", "See the decision"];

/** What was read from the bill, as form text. A field that was not found stays empty, so nobody trusts a guess. */
function fromBill(b: Bill): Form {
  const v = (f: string) => (b.fields[f]?.value == null ? "" : String(b.fields[f].value));
  const cash = (f: string) => (v(f) ? Number(v(f)).toFixed(2) : "");
  return { invoice_number: v("invoice_number"), po_id: v("po_id"), quantity: v("quantity"), unit_price: cash("unit_price"), invoice_amount: cash("invoice_amount"), payment_amount: cash("invoice_amount"),
    invoice_date: v("invoice_date"), due_date: v("due_date"), destination_account: v("destination_account"), destination_ifsc: v("destination_ifsc") };
}

export function NewPaymentPage() {
  const [bill, setBill] = useState<Bill | null>(null);
  const [byHand, setByHand] = useState(false);
  const [vendor, setVendor] = useState("");
  const { busy, error, run } = useAction();
  const upload = (f?: File) => f && run(async () => {
    if (f.size > 1e7) throw new Error("This file is over 10 MB.");
    const b = await api<Bill>("/bills?filename=" + encodeURIComponent(f.name.slice(-200)), f);
    setBill(b);
    setVendor(String(b.fields.vendor_id.value ?? ""));
  });
  const restart = () => { setBill(null); setByHand(false); setVendor(""); };

  if (!bill && !byHand) return (
    <>
      <div className="title"><div><h1>New payment</h1><p className="quiet">Upload the vendor's bill and AegisPay fills in the form. You check it, and AegisPay decides if it can be paid.</p></div></div>
      <Steps now={0} names={STEPS} />
      <Panel>
        <label className="drop" onDragOver={(e) => e.preventDefault()} onDrop={(e) => { e.preventDefault(); void upload(e.dataTransfer.files[0]); }}>
          <i aria-hidden><UploadCloud /></i>
          <b>{busy ? "Reading the bill…" : "Choose a photo or PDF, or drop it here"}</b>
          <span className="quiet">{busy ? "A photo can take several seconds." : "PDF, JPG, PNG or WebP, up to 10 MB"}</span>
          <input type="file" accept=".pdf,.jpg,.jpeg,.png,.webp" disabled={busy} onChange={(e) => { void upload(e.target.files?.[0]); e.target.value = ""; }} />
        </label>
        <ErrorNote>{error}</ErrorNote>
        <button className="plain" disabled={busy} onClick={() => setByHand(true)}>No file? Type it in yourself</button>
      </Panel>
    </>
  );
  return (
    <>
      <div className="title"><div><h1>{bill ? "Compare with the bill" : "New payment"}</h1>{bill && <p className="quiet">{bill.filename}: {bill.how === "ocr" ? "read from a picture, so mistakes are likely" : "read from a digital PDF"}.</p>}</div>
        <button className="second" onClick={restart}>Start again</button></div>
      <Steps now={vendor ? 1 : 0} names={STEPS} />
      {bill && bill.already_used_for.length > 0 && <p className="note bad">This exact file was already used for <Link to={"/payments/" + bill.already_used_for[0]}>{bill.already_used_for[0]}</Link>. Paying it again would pay the same bill twice.</p>}
      <div className={bill ? "two verify" : ""}>
        {bill && <Panel title="The bill" className="stay"><BillImage id={bill.document_id} /></Panel>}
        {vendor ? <Entry key={vendor} id={vendor} bill={bill} change={() => setVendor("")} /> : <PickVendor note={bill?.fields.vendor_id.note} pick={setVendor} />}
      </div>
    </>
  );
}

function PickVendor({ pick, note }: { pick: (id: string) => void; note?: string }) {
  const [search, setSearch] = useState("");
  const [query, setQuery] = useState("");
  const { data: found, error } = useLoad<Vendor[]>("/vendors?search=" + encodeURIComponent(query));
  useEffect(() => { const t = setTimeout(() => setQuery(search.trim()), 250); return () => clearTimeout(t); }, [search]);
  return (
    <Panel title="Which vendor sent it?">
      {note && <p className="note">{note}. Choose the vendor yourself. If they are not in the list, the manager must register them on the <Link to="/vendors">Vendors page</Link> before anything is paid.</p>}
      <input type="search" autoFocus aria-label="Search vendors" placeholder="Vendor name or ID" value={search} onChange={(e) => setSearch(e.target.value)} />
      <ErrorNote>{error}</ErrorNote>
      <ul className="choices">{found?.slice(0, 10).map((x) => <li key={x.vendor_id}><button className="plain" onClick={() => pick(x.vendor_id)}><Face name={x.vendor_name} /><span>{x.vendor_name}<small>{x.vendor_id}, {x.category}</small></span></button></li>)}</ul>
      {found?.length === 0 && <p className="quiet">No vendor matches.</p>}
    </Panel>
  );
}

function Mark({ read, edited }: { read?: Read; edited: boolean }): ReactNode {
  if (!read) return null;
  if (edited) return <small className="mark">✎ Changed by you</small>;
  if (read.status === "good") return <small className="mark">✓ Read from the bill</small>;
  return <small className="mark look">! {read.status === "check" ? "Please check" : "Not filled"}{read.note && `: ${read.note.toLowerCase()}`}</small>;
}

function Entry({ id, bill, change }: { id: string; bill: Bill | null; change: () => void }) {
  const { data: v, error: vendorError } = useLoad<VendorDetails>("/vendors/" + encodeURIComponent(id));
  const start = bill ? fromBill(bill) : BLANK;
  const [f, setF] = useState<Form>(start);
  const [verified, setVerified] = useState(false);
  const { busy, error, run } = useAction();
  const navigate = useNavigate();
  if (!v) return <Panel><Loading error={vendorError} /></Panel>;
  const set = (n: Form) => { setF(n); setVerified(false); };   // any edit asks for a new look
  const mark = (name: keyof Form) => <Mark read={bill?.fields[name === "payment_amount" ? "invoice_amount" : name]} edited={f[name] !== start[name]} />;

  const field = (name: keyof Form, label: string, more: object = {}) => (
    <label className={bill && f[name] === start[name] && bill.fields[name === "payment_amount" ? "invoice_amount" : name]?.status !== "good" ? "unsure" : ""}>{label}<input required value={f[name]} onChange={(e) => {
      const n = { ...f, [name]: e.target.value };
      if (!bill && (name === "quantity" || name === "unit_price")) {   // with a bill, its own total counts
        const total = Number(n.quantity) * Number(n.unit_price);
        n.invoice_amount = n.payment_amount = total > 0 ? total.toFixed(2) : "";
      }
      if (name === "invoice_amount") n.payment_amount = e.target.value;
      set(n);
    }} {...more} />{mark(name)}</label>
  );
  const known = v.purchase_orders.some((o) => o.po_id === f.po_id);
  const pickOrder = (po: string) => {
    const o = v.purchase_orders.find((x) => x.po_id === po);
    set({ ...f, po_id: po, ...(!bill && o && { quantity: String(o.quantity), unit_price: String(o.unit_price), invoice_amount: String(o.approved_amount), payment_amount: String(o.approved_amount) }) });
  };
  const cash = { type: "number", min: "0.01", step: "0.01" };
  const account = v.bank_accounts.find((b) => b.account_number === f.destination_account.trim());
  return (
    <form className="panel" onSubmit={(e) => {
      e.preventDefault();
      void run(async () => {
        const d = await api<Details>("/payments", { ...f, vendor_id: id, po_id: f.po_id || null, quantity: Number(f.quantity), document_id: bill?.document_id ?? null, verified });
        navigate("/payments/" + d.payment.payment_id);
      });
    }}>
      <header><h2>{v.vendor_name}</h2><button type="button" className="plain" onClick={change}>Change vendor</button></header>
      {bill && bill.fields.vendor_id.status !== "good" && <p className="note">Check that this is the vendor on the bill.</p>}
      <div className="fields">
        {field("invoice_number", "Invoice number", { maxLength: 64, autoFocus: !bill })}
        <label className={f.po_id && !known ? "unsure" : ""}>Purchase order<select value={f.po_id} onChange={(e) => pickOrder(e.target.value)}><option value="">No purchase order</option>
          {f.po_id && !known && <option value={f.po_id}>{f.po_id} (not an order for this vendor)</option>}
          {v.purchase_orders.map((o) => <option key={o.po_id} value={o.po_id}>{o.po_id}: {o.item}, {money(o.approved_amount)}{o.billed ? ` (${money(o.billed)} already billed)` : ""}</option>)}</select>{mark("po_id")}</label>
        {field("quantity", "Quantity", { type: "number", min: 1, step: 1 })}
        {field("unit_price", "Unit price (₹)", cash)}
        {field("invoice_amount", "Invoice total (₹)", cash)}
        {field("payment_amount", "Amount to pay (₹)", cash)}
        {field("invoice_date", "Invoice date", { type: "date" })}
        {field("due_date", "Due date", { type: "date", min: f.invoice_date })}
        {field("destination_account", "Pay to bank account", { maxLength: 64, autoComplete: "off" })}
        {field("destination_ifsc", "IFSC code", { maxLength: 64 })}
      </div>
      {f.destination_account.trim() && !account && <p className="note bad">This bank account is not on record for {v.vendor_name}. That is a common sign of fraud. Leave it as the bill shows it, and AegisPay will take it into account.</p>}
      {!bill && <div className="row">
        <span className="quiet">Accounts on record:</span>
        {v.bank_accounts.map((b) => <button type="button" key={b.account_id} className="chip" onClick={() => set({ ...f, destination_account: b.account_number, destination_ifsc: b.ifsc })}>{b.account_number}{!b.verified_at && " (not verified)"}</button>)}
      </div>}
      {bill && <label className="tick confirm"><input type="checkbox" required checked={verified} onChange={(e) => setVerified(e.target.checked)} />I compared every field with the bill, including the bank account number.</label>}
      <ErrorNote>{error}</ErrorNote>
      <button disabled={busy || (!!bill && !verified)}>{busy ? "Checking…" : "Check this payment"}</button>
    </form>
  );
}


