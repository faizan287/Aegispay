import { FileSpreadsheet } from "lucide-react";
import { useState } from "react";
import { api, type Decision, type ImportResult, type Suggestion } from "../api";
import { Badge, count, ErrorNote, Pager, Panel, Risk, Steps, useAction } from "../ui";

type Suggested = { rows: number; columns: string[]; suggestions: Suggestion[] };
const FIELD: Record<string, string> = {
  vendor_id: "Vendor", amount: "Invoice amount", invoice_date: "Invoice date", invoice_id: "Row ID", invoice_number: "Invoice number", vendor_name: "Vendor name", po_id: "Purchase order number",
  po_amount: "Purchase order amount", quantity: "Quantity", unit_price: "Unit price", due_date: "Due date", received_at: "Received on",
};
const nameOf = (f: string) => FIELD[f] ?? (f[0].toUpperCase() + f.slice(1)).replaceAll("_", " ");
const SAY = { confident: ["good", "✓", "Good match"], review: ["warn", "!", "Please check"], missing: ["off", "–", "Not found"] } as const;

export function ImportPage() {
  const [file, setFile] = useState<{ name: string; text: string } | null>(null);
  const [s, setS] = useState<Suggested | null>(null);
  const [map, setMap] = useState<Record<string, string>>({});
  const [order, setOrder] = useState("");
  const [r, setR] = useState<ImportResult | null>(null);
  const { busy, error, run } = useAction();
  const open = (f?: File) => f && run(async () => {
    setS(null); setR(null); setFile(null);
    if (f.size > 25e6) throw new Error("This file is over 25 MB. Split it first.");
    const text = await f.text(), got = await api<Suggested>("/import/suggest", { text });
    setFile({ name: f.name, text }); setS(got); setOrder("");
    setMap(Object.fromEntries(got.suggestions.map((x) => [x.field, x.column ?? ""])));
  });
  const lacking = s?.suggestions.filter((x) => x.required && !map[x.field]) ?? [];
  return (
    <>
      <div className="title"><div><h1>Import a file</h1><p className="quiet">Check another company's invoices, whatever its columns are called. Nothing is saved.</p></div>
        {s && <div className="row">{r && <button className="second" onClick={() => setR(null)}>Change columns</button>}<button className="second" onClick={() => { setS(null); setR(null); setFile(null); }}>Start again</button></div>}</div>
      <Steps now={r ? 2 : s ? 1 : 0} names={["Choose a file", "Match the columns", "See the results"]} />
      {!s && <Panel>
        <label className="drop" onDragOver={(e) => e.preventDefault()} onDrop={(e) => { e.preventDefault(); void open(e.dataTransfer.files[0]); }}>
          <i aria-hidden><FileSpreadsheet /></i><b>{file ? file.name : "Choose a CSV file, or drop it here"}</b><span className="quiet">A list of invoices with column names in the first row. For a single bill, use New payment.</span>
          <input type="file" accept=".csv,text/csv" aria-label="CSV file" disabled={busy} onChange={(e) => { void open(e.target.files?.[0]); e.target.value = ""; }} />
        </label>
        <ErrorNote>{!s && error}</ErrorNote>
        {busy && !s && <p className="quiet">Reading the file…</p>}
      </Panel>}
      {s && file && !r && (
        <Panel title="Which column is which?">
          <p className="quiet">{file.name}: {count(s.rows)} rows. A wrong match gives wrong results, so check each one. Each column can be used once.</p>
          <div className="scroll"><table className="grid">
            <thead><tr><th>AegisPay needs</th><th>Column in your file</th><th>Suggestion</th><th>Example</th></tr></thead>
            <tbody>{s.suggestions.map((x) => { const [tone, sign, words] = SAY[x.status]; return (
              <tr key={x.field}><td>{nameOf(x.field)}{x.required && <small>required</small>}</td>
                <td><select aria-label={nameOf(x.field)} value={map[x.field]} onChange={(e) => { setR(null); const col = e.target.value; setMap({ ...Object.fromEntries(Object.entries(map).map(([k, v]) => [k, v === col ? "" : v])), [x.field]: col }); }}><option value="">Not in this file</option>{s.columns.map((c) => <option key={c}>{c}</option>)}</select></td>
                <td>{map[x.field] === (x.column ?? "") ? <span className={"badge " + tone}><i aria-hidden>{sign}</i>{words}</span> : "Your choice"}</td>
                <td className="why">{map[x.field] === x.column ? x.example : ""}</td></tr>); })}</tbody>
          </table></div>
          <label className="short">Date order, if the file is unclear<select value={order} onChange={(e) => { setR(null); setOrder(e.target.value); }}><option value="">Work it out</option><option value="day">Day first (31/12/2025)</option><option value="month">Month first (12/31/2025)</option></select></label>
          {lacking.length > 0 && <p className="note">Still needed: {lacking.map((x) => nameOf(x.field).toLowerCase()).join(", ")}.</p>}
          <ErrorNote>{error}</ErrorNote>
          <button disabled={busy || lacking.length > 0} onClick={() => run(async () => { setR(null); setR(await api("/import/assess", { text: file.text, mapping: Object.fromEntries(Object.entries(map).filter(([, v]) => v)), day_first: order ? order === "day" : null })); })}>{busy ? "Checking…" : "Check these invoices"}</button>
        </Panel>
      )}
      {r && <Results r={r} />}
    </>
  );
}

function Results({ r }: { r: ImportResult }) {
  const [page, setPage] = useState(1);
  return (
    <>
      <Panel title={`${count(r.accepted)} invoices checked`}>
        <p className="row">{(["BLOCK", "HOLD", "APPROVE"] as Decision[]).map((d) => <span key={d}><Badge of={d} /> {count(r.decisions[d] ?? 0)}</span>)}</p>
        <p className="quiet">Rules only. The machine learning models were trained on other data, so they are not used here.</p>
        {r.rejected > 0 && <div className="note">{count(r.rejected)} rows could not be read:<ul>{Object.entries(r.reject_reasons).map(([k, n]) => <li key={k}>{k} ({count(n)})</li>)}</ul></div>}
        <details><summary>Which checks could run?</summary><ul className="can">{r.checks.map((c) => <li key={c.check}><span className={"badge " + (c.can_run ? "good" : "off")}><i aria-hidden>{c.can_run ? "✓" : "–"}</i>{c.can_run ? "Checked" : "Not checked"}</span>{c.check[0].toUpperCase() + c.check.slice(1)}{c.reason && <small>{c.reason}</small>}</li>)}</ul></details>
      </Panel>
      <Panel title={r.accepted > 200 ? "200 highest scores" : "Scores"}>
        <div className="scroll"><table className="grid"><thead><tr><th>Invoice</th><th>Vendor</th><th className="num">Amount</th><th>Risk</th><th>Decision</th><th>Reasons</th></tr></thead>
          <tbody>{r.items.slice((page - 1) * 10, page * 10).map((i) => <tr key={i.id}><td>{i.id}</td><td>{i.vendor_id}</td><td className="num">{i.amount.toLocaleString("en-IN")}</td><td><Risk score={i.score} decision={i.decision} /></td><td><Badge of={i.decision} /></td><td className="why">{i.reasons.join(". ")}</td></tr>)}</tbody></table></div>
        <Pager page={page} total={r.items.length} size={10} go={setPage} />
      </Panel>
    </>
  );
}
