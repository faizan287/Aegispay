import { CircleCheck, Clock, Plus, ShieldAlert, Wallet } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router-dom";
import type { Dashboard, Decision, User } from "../api";
import { count, date, Loading, money, Panel, ruleName, Tile, useLoad } from "../ui";
import { PaymentTable } from "./Payments";

export function DashboardPage({ user }: { user: User }) {
  const { data: d, error } = useLoad<Dashboard>("/dashboard");
  if (!d) return <Loading error={error} />;
  const most = Math.max(1, ...d.reasons.map((r) => r.n)), hour = new Date().getHours();
  return (
    <>
      <div className="title"><div><p className="quiet">Good {hour < 12 ? "morning" : hour < 17 ? "afternoon" : "evening"}, {user.username}</p><h1>Overview</h1></div><Link className="button" to="/new"><Plus aria-hidden />New payment</Link></div>
      <dl className="tiles">
        <Tile icon={<ShieldAlert />} tone="bad" name="Waiting for a person" to="/payments?status=WAITING" value={count(d.held + d.blocked)}>{count(d.held)} held, {count(d.blocked)} blocked</Tile>
        <Tile icon={<Wallet />} tone="warn" name="Money waiting" value={money(Math.round(d.money_waiting))}>Not released until reviewed</Tile>
        <Tile icon={<Clock />} name="Ready to pay" to="/payments?status=RELEASED" value={count(d.released)}>{money(Math.round(d.money_ready))}, allowed by AegisPay</Tile>
        <Tile icon={<CircleCheck />} tone="good" name="Paid" to="/payments?status=PAID" value={count(d.paid)}>{count(d.rejected)} rejected, {money(Math.round(d.money_rejected))} stopped for good</Tile>
      </dl>
      <div className="two wide-left level">
        <StoppedChart days={d.by_day} />
        <Decisions list={d.decisions} />
      </div>
      <Panel title="Most urgent" side={<Link to="/payments?status=WAITING">See all {count(d.held + d.blocked)}</Link>}>
        <PaymentTable rows={d.urgent} empty="Nothing is waiting. Every payment has been handled." />
      </Panel>
      <Panel title="Why payments are stopped">
        <p className="quiet">Times each reason was serious enough to stop a payment. One payment can have several.</p>
        <ul className="bars">
          {d.reasons.map((r) => <li key={r.rule}><span>{ruleName(r.rule)}</span><div><i><b style={{ width: `${(r.n / most) * 100}%` }} /></i><em>{count(r.n)}</em></div></li>)}
        </ul>
      </Panel>
      <p className="quiet">{count(d.imported)} older payments were imported as history. {d.model_version ? `Machine learning models: version ${d.model_version}.` : "No trained models found, so only the rules are used."}</p>
    </>
  );
}

/** What AegisPay itself decided, before any person reviewed it. */
function Decisions({ list }: { list: Dashboard["decisions"] }) {
  const n = (d: Decision) => list.find((x) => x.decision === d)?.n ?? 0;
  const parts = [["Approved", n("APPROVE"), "good"], ["Held", n("HOLD"), "warn"], ["Blocked", n("BLOCK"), "bad"]] as const;
  const all = parts.reduce((s, p) => s + p[1], 0), R = 70, round = 2 * Math.PI * R, GAP = 3;
  let from = 0;
  return (
    <Panel title="AegisPay's decisions">
      <p className="quiet">{count(all)} payments, before any person reviewed them.</p>
      <div className="donut">
        <svg viewBox="0 0 180 180" role="img" aria-label={parts.map(([name, v]) => `${name} ${v}`).join(", ")}>
          {all > 0 && parts.map(([name, v, tone]) => {
            const len = (v / all) * round, at = from;
            from += len;
            return v > 0 && <circle key={name} cx="90" cy="90" r={R} fill="none" stroke={`var(--${tone})`} strokeWidth="20" strokeDasharray={`${Math.max(len - GAP, 1)} ${round}`} strokeDashoffset={-at} transform="rotate(-90 90 90)"><title>{name}: {count(v)}</title></circle>;
          })}
          <text x="90" y="95">{all ? Math.round((n("APPROVE") / all) * 100) : 0}%</text><text x="90" y="115">approved</text>
        </svg>
        <dl className="trio">{parts.map(([name, v, tone]) => <div key={name}><dt><i className={"dot " + tone} />{name}</dt><dd>{count(v)}</dd></div>)}</dl>
      </div>
    </Panel>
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
  const W = 560, H = 262, L = 26, slot = (W - L) / Math.max(all.length, 1), y = (n: number) => (n / max) * H;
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
                {i % 7 === 0 && <text x={i > all.length - 3 ? x + w : x} y={H + 21} textAnchor={i > all.length - 3 ? "end" : "start"}>{new Date(d.day).toLocaleDateString("en-IN", { day: "numeric", month: "short" })}</text>}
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
