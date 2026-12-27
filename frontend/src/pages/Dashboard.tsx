import { useState } from "react";
import { Link } from "react-router-dom";
import type { Dashboard } from "../api";
import { count, date, Loading, money, Panel, ruleName, useLoad } from "../ui";
import { PaymentTable } from "./Payments";

export function DashboardPage() {
  const { data: d, error } = useLoad<Dashboard>("/dashboard");
  if (!d) return <Loading error={error} />;
  const most = Math.max(1, ...d.reasons.map((r) => r.n));
  return (
    <>
      <div className="title"><h1>Overview</h1><Link className="button" to="/new">New payment</Link></div>
      <dl className="tiles">
        <div><dt><Link to="/payments?status=WAITING">Waiting for a person</Link></dt><dd>{count(d.held + d.blocked)}</dd><small>{count(d.held)} held, {count(d.blocked)} blocked</small></div>
        <div><dt>Money waiting</dt><dd>{money(Math.round(d.money_waiting))}</dd><small>not released until reviewed</small></div>
        <div><dt><Link to="/payments?status=RELEASED">Ready to pay</Link></dt><dd>{count(d.released)}</dd><small>{money(Math.round(d.money_ready))}, allowed by AegisPay</small></div>
        <div><dt>Paid</dt><dd>{count(d.paid)}</dd><small>{count(d.rejected)} rejected, {money(Math.round(d.money_rejected))} stopped for good</small></div>
      </dl>
      <Panel title="Most urgent" side={<Link to="/payments?status=WAITING">See all {count(d.held + d.blocked)}</Link>}>
        <PaymentTable rows={d.urgent} empty="Nothing is waiting. Every payment has been handled." />
      </Panel>
      <div className="two">
        <StoppedChart days={d.by_day} />
        <Panel title="Why payments are stopped">
          <p className="quiet">Times each reason was serious enough to stop a payment. One payment can have several.</p>
          <ul className="bars">
            {d.reasons.map((r) => (
              <li key={r.rule}><span>{ruleName(r.rule)}</span><div><b style={{ width: `${(r.n / most) * 100}%` }} /><em>{count(r.n)}</em></div></li>
            ))}
          </ul>
        </Panel>
      </div>
      <p className="quiet">{count(d.imported)} older payments were imported as history. {d.model_version ? `Machine learning models: version ${d.model_version}.` : "No trained models found, so only the rules are used."}</p>
    </>
  );
}

function StoppedChart({ days }: { days: Dashboard["by_day"] }) {
  const [table, setTable] = useState(false);
  const [at, setAt] = useState<number | null>(null);
  const by = new Map<string, { HOLD: number; BLOCK: number; APPROVE: number }>();
  for (const { day, decision, n } of days) by.set(day, { ...(by.get(day) ?? { HOLD: 0, BLOCK: 0, APPROVE: 0 }), [decision]: n });
  const all = [...by].sort(([a], [b]) => a.localeCompare(b)).slice(-30).map(([day, v]) => ({ day, ...v }));
  const top = Math.max(4, ...all.map((d) => d.HOLD + d.BLOCK));
  const step = top > 40 ? 20 : top > 20 ? 10 : top > 8 ? 5 : 2;
  const max = Math.ceil(top / step) * step;
  const W = 560, H = 190, L = 26, slot = (W - L) / Math.max(all.length, 1), y = (n: number) => (n / max) * H;
  const seen = at === null ? null : all[at];
  return (
    <Panel title="Stopped payments per day" side={<button className="plain" onClick={() => setTable(!table)}>{table ? "Show chart" : "Show table"}</button>}>
      <p className="legend"><span><i className="warn" />Hold</span><span><i className="bad" />Block</span>
        <span className="quiet">{seen ? `${date(seen.day)}: ${seen.HOLD} held, ${seen.BLOCK} blocked, ${seen.APPROVE} approved` : "Last 30 days with payments"}</span></p>
      {table ? (
        <div className="scroll short"><table><thead><tr><th>Day</th><th className="num">Hold</th><th className="num">Block</th><th className="num">Approve</th></tr></thead>
          <tbody>{all.map((d) => <tr key={d.day}><td>{date(d.day)}</td><td className="num">{d.HOLD}</td><td className="num">{d.BLOCK}</td><td className="num">{d.APPROVE}</td></tr>)}</tbody></table></div>
      ) : (
        <svg className="chart" viewBox={`0 0 ${W} ${H + 26}`} role="img" aria-label="Payments held and blocked per day. Use Show table for the numbers." onMouseLeave={() => setAt(null)}>
          {Array.from({ length: max / step + 1 }, (_, i) => i * step).map((n) => (
            <g key={n}><line x1={L} x2={W} y1={H - y(n) + 4} y2={H - y(n) + 4} /><text x={L - 6} y={H - y(n) + 8} textAnchor="end">{n}</text></g>
          ))}
          {all.map((d, i) => {
            const w = Math.min(24, slot - 3), x = L + i * slot + (slot - w) / 2, gap = d.HOLD && d.BLOCK ? 2 : 0, base = H + 4;
            return (
              <g key={d.day} onMouseEnter={() => setAt(i)} opacity={at === null || at === i ? 1 : 0.45}>
                <rect x={L + i * slot} y={0} width={slot} height={H + 4} fill="transparent" />
                {d.HOLD > 0 && <path className="warn" d={column(x, base, w, y(d.HOLD), !d.BLOCK)} />}
                {d.BLOCK > 0 && <path className="bad" d={column(x, base - y(d.HOLD) - gap, w, y(d.BLOCK) - gap, true)} />}
                {i % 7 === 0 && <text x={x} y={H + 21}>{new Date(d.day).toLocaleDateString("en-IN", { day: "numeric", month: "short" })}</text>}
              </g>
            );
          })}
        </svg>
      )}
    </Panel>
  );
}

const column = (x: number, base: number, w: number, h: number, round: boolean) => {
  const r = round ? Math.min(4, h, w / 2) : 0;
  return `M${x} ${base}v${-(h - r)}q0 ${-r} ${r} ${-r}h${w - 2 * r}q${r} 0 ${r} ${r}v${h - r}z`;
};
