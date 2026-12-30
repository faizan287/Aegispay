import { ArrowLeft, ArrowRight, ArrowUpRight } from "lucide-react";
import { Fragment, useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { api, type Decision, type Status } from "./api";

export const money = (n: number) => "₹" + n.toLocaleString("en-IN", { minimumFractionDigits: Number.isInteger(n) ? 0 : 2, maximumFractionDigits: 2 });
export const date = (s: string) => new Date(s).toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" });
export const time = (s: string) => new Date(s).toLocaleString("en-IN", { day: "numeric", month: "short", year: "numeric", hour: "numeric", minute: "2-digit" });
export const count = (n: number) => n.toLocaleString("en-IN");

/** Loads data for a page, and says so when it cannot. */
export function useLoad<T>(path: string | null) {
  const [state, set] = useState<{ data?: T; error?: string }>({});
  const [turn, again] = useState(0);
  useEffect(() => {
    if (!path) return set({});
    let stale = false;                                     // an old, slow answer must not replace a newer one
    api<T>(path).then((data) => stale || set({ data }), (e: Error) => stale || set({ error: e.message }));
    return () => { stale = true; };
  }, [path, turn]);
  return { ...state, set: useCallback((data: T) => set({ data }), []), reload: useCallback(() => again((n) => n + 1), []) };
}

/** Runs one action at a time, so a double click cannot send it twice. */
export function useAction() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const run = async (job: () => Promise<void>) => {
    if (busy) return;
    setBusy(true);
    setError("");
    try { await job(); } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  };
  return { busy, error, run };
}

const LOOK: Record<string, [string, string, string]> = {   // colour, sign, words: never colour alone
  APPROVE: ["good", "✓", "Approve"], HOLD: ["warn", "‖", "Hold"], BLOCK: ["bad", "✕", "Block"],
  RELEASED: ["good", "✓", "Ready to pay"], PAID: ["good", "₹", "Paid"], HELD: ["warn", "‖", "Held"], BLOCKED: ["bad", "✕", "Blocked"],
  REJECTED: ["off", "–", "Rejected"], PENDING: ["off", "…", "Pending"],
};
export function Badge({ of }: { of: Status | Decision }) {
  const [tone, sign, words] = LOOK[of];
  return <span className={"badge " + tone}><i aria-hidden>{sign}</i>{words}</span>;
}

export const ErrorNote = ({ children }: { children?: ReactNode }) => (children ? <p className="note bad" role="alert">{children}</p> : null);
export const Loading = ({ error }: { error?: string }) => (error ? <ErrorNote>{error}</ErrorNote> : <p className="quiet">Loading…</p>);

/** Two letters on a colour that always belongs to the same name. */
export function Face({ name, kind = "" }: { name: string; kind?: string }) {
  const words = name.split(/[\s._-]+/).filter((w) => /^[a-z]/i.test(w));
  const letters = ((words[0]?.[0] ?? "?") + (words[1]?.[0] ?? name.match(/\d/)?.[0] ?? "")).toUpperCase();
  const tone = [...name].reduce((n, c) => (n * 31 + c.charCodeAt(0)) % 997, 7) % 6;
  return <i className={`face t${tone} ${kind}`} style={{ fontStyle: "normal" }} aria-hidden>{letters}</i>;
}
export const Named = ({ name, children }: { name: string; children: ReactNode }) => <div className="named"><Face name={name} /><div>{children}</div></div>;

export function Tile({ icon, tone = "", name, to, value, children }: { icon: ReactNode; tone?: string; name: string; to?: string; value: string; children?: ReactNode }) {
  return <div className={"tile " + tone}><dt><i aria-hidden>{icon}</i>{to ? <><Link to={to}>{name}</Link><u aria-hidden><ArrowUpRight /></u></> : name}</dt><dd>{value}</dd>{children && <small>{children}</small>}</div>;
}

/** The score, with a bar in the colour of the decision. */
export const Risk = ({ score, decision }: { score: number | null; decision: Decision | null }) => score === null ? <>–</> : <div className="risk"><span>{score}</span><i aria-hidden><b className={decision ?? ""} style={{ width: score + "%" }} /></i></div>;

export function Panel({ title, side, children, className = "" }: { title?: string; side?: ReactNode; children: ReactNode; className?: string }) {
  return (
    <section className={"panel " + className}>
      {title && <header><h2>{title}</h2>{side}</header>}
      {children}
    </section>
  );
}

export function Pager({ page, total, size, go }: { page: number; total: number; size: number; go: (p: number) => void }) {
  const last = Math.max(1, Math.ceil(total / size));
  if (last === 1) return null;
  const shown = [...new Set([1, page - 1, page, page + 1, last])].filter((n) => n >= 1 && n <= last);
  return (
    <nav className="pager" aria-label="Pages">
      <span>{count((page - 1) * size + 1)}–{count(Math.min(page * size, total))} of {count(total)}</span>
      <div>
        <button aria-label="Previous page" disabled={page <= 1} onClick={() => go(page - 1)}><ArrowLeft aria-hidden /></button>
        {shown.map((n, i) => <Fragment key={n}>{i > 0 && n - shown[i - 1] > 1 && <span aria-hidden>…</span>}<button aria-label={"Page " + n} aria-current={n === page ? "page" : undefined} onClick={() => go(n)}>{count(n)}</button></Fragment>)}
        <button aria-label="Next page" disabled={page >= last} onClick={() => go(page + 1)}><ArrowRight aria-hidden /></button>
      </div>
    </nav>
  );
}

/** Tabs that are real addresses, so Back and links work. */
export function TabLinks({ base, now, tabs, label }: { base: string; now: string; tabs: readonly (readonly [string, string])[]; label: string }) {
  const bar = useRef<HTMLElement>(null);
  useEffect(() => { bar.current?.querySelector("[aria-current]")?.scrollIntoView({ block: "nearest", inline: "center" }); }, [now]);   // on a phone the tabs scroll sideways
  return <nav ref={bar} className="subnav" aria-label={label}>{tabs.map(([id, name]) => <Link key={id} to={base + (id && "/" + id)} aria-current={id === now ? "page" : undefined}>{name}</Link>)}</nav>;
}

export function Steps({ now, names }: { now: number; names: string[] }) {
  useEffect(() => { window.scrollTo(0, 0); }, [now]);           // each step starts at the top
  return <ol className="steps">{names.map((n, i) => <li key={n} className={i < now ? "done" : i === now ? "now" : ""} aria-current={i === now ? "step" : undefined}><i aria-hidden>{i < now ? "✓" : i + 1}</i>{n}</li>)}</ol>;
}

/** Upright bars, each with its own number. */
export function Columns({ data, tall }: { data: { label: string; value: number; show?: string }[]; tall?: number }) {
  const most = Math.max(1, ...data.map((d) => d.value));
  return <div className="columns" style={{ height: tall ?? 230 }}>{data.map((d) => <div key={d.label}><p><em style={{ bottom: `${(d.value / most) * 100}%` }}>{d.show ?? count(d.value)}</em><b style={{ height: `${(d.value / most) * 100}%` }} /></p><span>{d.label}</span></div>)}</div>;
}

export function Bars({ data }: { data: { key: string; label: ReactNode; value: number }[] }) {
  const most = Math.max(1, ...data.map((d) => d.value));
  return <ul className="bars">{data.map((d) => <li key={d.key}><span>{d.label}</span><div><i><b style={{ width: `${(d.value / most) * 100}%` }} /></i><em>{count(d.value)}</em></div></li>)}</ul>;
}

/** The uploaded bill as a picture. It needs the login, so a plain <img src> would not work. */
export function BillImage({ id }: { id: number }) {
  const { data, error } = useLoad<Blob>(`/bills/${id}/image`);
  const [url, setUrl] = useState("");
  useEffect(() => {
    if (!data) return;
    const u = URL.createObjectURL(data);
    setUrl(u);
    return () => URL.revokeObjectURL(u);
  }, [data]);
  if (!url) return <Loading error={error} />;
  return <a className="bill" href={url} target="_blank" rel="noreferrer" title="Open full size"><img src={url} alt="The uploaded bill" /></a>;
}

const RULES: Record<string, string> = {
  model_fraud: "Resembles past fraud (XGBoost)", model_unusual: "Very unusual payment (Isolation Forest)", bank_changed_unverified: "Bank account changed, not verified",
  bank_takeover_pattern: "Bank and contact both changed", invoice_split: "Possible invoice splitting", slow_rise: "Payments creeping up", po_mismatch: "Above the purchase order",
  duplicate_exact: "Exact duplicate", duplicate_edited: "Duplicate, number edited", duplicate_renumbered: "Same bill, new number", amount_very_high: "Amount far above normal",
};
export const ruleName = (r: string) => RULES[r] ?? (r[0].toUpperCase() + r.slice(1)).replaceAll("_", " ");
