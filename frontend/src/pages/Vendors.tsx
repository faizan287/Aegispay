import { BadgeCheck, Building2, Plus, Search, UserRoundX } from "lucide-react";
import { useEffect, useState, type FormEvent } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api, type Dashboard, type User, type Vendor, type VendorDetails } from "../api";
import { count, date, ErrorNote, Loading, money, Named, Pager, Panel, TabLinks, Tile, useAction, useLoad } from "../ui";

const today = () => { const d = new Date(); return new Date(d.getTime() - d.getTimezoneOffset() * 6e4).toISOString().slice(0, 10); };
const values = (e: FormEvent<HTMLFormElement>) => { e.preventDefault(); return Object.fromEntries(new FormData(e.currentTarget)) as Record<string, string>; };

export function VendorsPage({ user }: { user: User }) {
  const [search, setSearch] = useState("");
  const [q, setQ] = useState({ search: "", identity: "", page: 1 });
  const { data: found, error } = useLoad<{ total: number; items: Vendor[] }>("/directory?" + new URLSearchParams({ ...q, page: String(q.page) }));
  useEffect(() => { if (search.trim() === q.search) return; const t = setTimeout(() => setQ({ ...q, search: search.trim(), page: 1 }), 250); return () => clearTimeout(t); }, [search]);
  const { data: d } = useLoad<Dashboard>("/dashboard");
  const manager = user.role === "MANAGER";
  return (
    <>
      <div className="title"><div><h1>Vendors</h1><p className="quiet">AegisPay pays only vendors registered here.{!manager && " Only the manager can register a new vendor."}</p></div>
        {manager && <Link className="button" to="/vendors/new"><Plus aria-hidden />Add vendor</Link>}</div>
      {d && <dl className="tiles three">
        <Tile icon={<Building2 />} name="Registered vendors" value={count(d.vendors)} />
        <Tile icon={<BadgeCheck />} tone="good" name="Identity verified" value={count(d.vendors - d.vendors_unverified)} />
        <Tile icon={<UserRoundX />} tone="warn" name="Identity not verified" value={count(d.vendors_unverified)} />
      </dl>}
      <Panel>
        <div className="filters">
          <label className="find wide"><Search aria-hidden /><input type="search" aria-label="Search vendors" placeholder="Vendor name or ID" value={search} onChange={(e) => setSearch(e.target.value)} /></label>
          <select aria-label="Identity" value={q.identity} onChange={(e) => setQ({ ...q, identity: e.target.value, page: 1 })}><option value="">All vendors</option><option value="yes">Identity verified</option><option value="no">Identity not verified</option></select>
        </div>
        <ErrorNote>{error}</ErrorNote>
        {found && found.items.length > 0 && <div className="scroll"><table className="grid"><thead><tr><th>Vendor</th><th>Supplies</th><th>Identity</th><th>Registered</th><th className="num">Payments waiting</th></tr></thead>
          <tbody>{found.items.map((v) => <tr key={v.vendor_id}><td><Named name={v.vendor_name}><Link to={"/vendors/" + v.vendor_id}>{v.vendor_name}</Link><small>{v.vendor_id}</small></Named></td><td>{v.category}</td>
            <td><Verified yes={v.kyc_verified} /></td><td className="when">{date(v.registered_at)}</td><td className="num">{v.waiting ? <b className="n warn">{v.waiting}</b> : 0}</td></tr>)}</tbody></table></div>}
        {found?.items.length === 0 && <p className="quiet">No vendor matches.</p>}
        {found && <Pager page={q.page} total={found.total} size={10} go={(page) => setQ({ ...q, page })} />}
      </Panel>
    </>
  );
}

export const NewVendorPage = ({ user }: { user: User }) => (
  <>
    <div className="title"><div><h1>Add a vendor</h1><p className="quiet">Take these details from the vendor's contract or registration papers, not from a bill. A fake bill carries the fraudster's details.</p></div></div>
    {user.role === "MANAGER" ? <Register /> : <p className="note">Only the manager can register a new vendor.</p>}
  </>
);

const Verified = ({ yes }: { yes: boolean }) => <span className={"badge " + (yes ? "good" : "warn")}><i aria-hidden>{yes ? "✓" : "!"}</i>{yes ? "Verified" : "Not verified"}</span>;

function Register() {
  const { busy, error, run } = useAction();
  const navigate = useNavigate();
  return (
    <form className="panel" onSubmit={(e) => {
      const f = values(e);
      void run(async () => {
        const v = await api<VendorDetails>("/vendors", { ...f, identity_checked: "identity_checked" in f, bank_checked: "bank_checked" in f });
        navigate(`/vendors/${v.vendor_id}/add-order`);
      });
    }}>
      <div className="fields">
        <label>Vendor name<input name="vendor_name" required minLength={3} maxLength={100} /><small className="mark">Exactly as printed on their bills</small></label>
        <label>What they supply<input name="category" required maxLength={64} placeholder="Stationery" /></label>
        <label>Bank account number<input name="account_number" required maxLength={30} inputMode="numeric" autoComplete="off" /></label>
        <label>IFSC code<input name="ifsc" required maxLength={20} autoComplete="off" placeholder="ABCD0123456" /></label>
        <label>Phone<input name="phone" type="tel" required maxLength={20} autoComplete="off" /></label>
        <label>Email (optional)<input name="email" type="email" maxLength={200} autoComplete="off" /></label>
      </div>
      <label className="tick"><input type="checkbox" name="identity_checked" />I checked the vendor's identity papers and contact details.</label>
      <label className="tick"><input type="checkbox" name="bank_checked" />I confirmed that the bank account belongs to this vendor.</label>
      <p className="quiet">Tick only what you really did. If the identity is not checked, the vendor's first payments are held for a person.</p>
      <ErrorNote>{error}</ErrorNote>
      <button disabled={busy}>{busy ? "Saving…" : "Register vendor"}</button>
    </form>
  );
}

export function VendorPage({ user }: { user: User }) {
  const { id = "", tab = "" } = useParams();
  const [saved, setSaved] = useState<VendorDetails | null>(null);
  const { data, error } = useLoad<VendorDetails>("/vendors/" + encodeURIComponent(id));
  const v = saved?.vendor_id === id ? saved : data;
  if (!v) return <Loading error={error} />;
  return (
    <>
      <div className="title"><div><h1>{v.vendor_name}</h1><p className="quiet">{v.vendor_id}, {v.category}. Registered {date(v.registered_at)}, identity {v.kyc_verified ? "verified" : "not verified"}.</p></div><Verified yes={v.kyc_verified} /></div>
      <TabLinks base={"/vendors/" + v.vendor_id} now={tab} tabs={[["", "Bank and contacts"], ["orders", "Purchase orders"], ...(user.role === "MANAGER" ? [["add-order", "Add an order"] as const] : [])]} label="Parts of this vendor" />
      {tab === "" && <div className="two">
        <Panel title="Bank accounts"><ul className="plainlist">{v.bank_accounts.map((b) => <li key={b.account_id} className="named"><div style={{ flex: 1 }}>{b.account_number} ({b.ifsc})<small>Added {date(b.added_at)}</small></div><Verified yes={!!b.verified_at} /></li>)}</ul></Panel>
        <Panel title="Contacts">{v.contacts.length === 0 ? <p className="quiet">None on record.</p> : <ul className="plainlist">{v.contacts.map((c) => <li key={c.contact_id} className="named"><div style={{ flex: 1 }}>{c.value}<small>Added {date(c.added_at)}</small></div><Verified yes={!!c.verified_at} /></li>)}</ul>}</Panel>
      </div>}
      {tab === "orders" && <Panel title="Purchase orders">
        {v.purchase_orders.length === 0 ? <p className="quiet">No orders yet. A bill without an order gets extra risk points.</p> : (
          <div className="scroll"><table className="grid"><thead><tr><th>Order</th><th>Item</th><th className="num">Quantity</th><th className="num">Unit price</th><th className="num">Total</th><th className="num">Already billed</th><th>Date</th></tr></thead>
            <tbody>{v.purchase_orders.map((o) => <tr key={o.po_id}><td>{o.po_id}</td><td>{o.item}</td><td className="num">{o.quantity}</td><td className="num">{money(o.unit_price)}</td><td className="num">{money(o.approved_amount)}</td><td className="num">{money(o.billed ?? 0)}</td><td>{date(o.order_date)}</td></tr>)}</tbody></table></div>)}
      </Panel>}
      {tab === "add-order" && user.role === "MANAGER" && <AddOrder id={v.vendor_id} done={setSaved} />}
    </>
  );
}

function AddOrder({ id, done }: { id: string; done: (v: VendorDetails) => void }) {
  const { busy, error, run } = useAction();
  const [ok, setOk] = useState("");
  return (
    <form className="panel" onSubmit={(e) => {
      const f = values(e), form = e.currentTarget;
      setOk("");
      void run(async () => {
        done(await api<VendorDetails>(`/vendors/${encodeURIComponent(id)}/orders`, { ...f, quantity: Number(f.quantity) }));
        setOk(`${f.po_id} was added. A clerk can now upload the bill.`);
        form.reset();
      });
    }}>
      <h2>Add a purchase order</h2>
      <p className="quiet">What the company agreed to buy, and at what price. AegisPay compares the bill with this.</p>
      <div className="fields">
        <label>Order number<input name="po_id" required maxLength={64} autoComplete="off" /></label>
        <label>Item<input name="item" required maxLength={100} /></label>
        <label>Quantity<input name="quantity" type="number" min={1} step={1} required /></label>
        <label>Unit price (₹)<input name="unit_price" type="number" min="0.01" step="0.01" required /></label>
        <label>Order date<input name="order_date" type="date" max={today()} defaultValue={today()} required /></label>
      </div>
      <ErrorNote>{error}</ErrorNote>
      {ok && <p className="note good" role="status">{ok}</p>}
      <button disabled={busy}>{busy ? "Saving…" : "Add order"}</button>
    </form>
  );
}
