import { useState } from "react";
import { Link } from "react-router-dom";
import { api, type Outcome, type Policy, type Replay, type User } from "../api";
import { count, ErrorNote, Loading, money, Panel, useAction, useLoad } from "../ui";

const GROUPS: [string, [string, string][]][] = [
  ["Decision", [["hold_from", "Hold from score"], ["block_above", "Block above score"], ["fraud_hold", "Hold at fraud likelihood (0 to 1)"], ["unusual_hold", "Hold when more unusual than (%)"]]],
  ["Orders and approval", [["approval_limit", "Approval limit (₹)"], ["po_tolerance_pct", "Allowed above the order (%)"], ["po_serious_pct", "Serious above the order (%)"]]],
  ["Vendor behaviour", [["amount_high", "High amount (times normal)"], ["amount_very_high", "Very high amount (times normal)"], ["slow_rise", "Creeping up (times trusted normal)"], ["slow_rise_swings", "Creeping up (times its normal swing)"], ["busy_week", "Busy week (times normal)"],
    ["recent_bank_days", "Bank change is recent for (days)"], ["new_vendor_payments", "New vendor below (payments)"], ["new_vendor_large_share", "Large for a new vendor (share of limit)"]]],
];

export function PolicyPage({ user }: { user: User }) {
  const { data, error, set } = useLoad<{ policy_id: number; settings: Policy }>("/policy");
  const [typed, setTyped] = useState<Record<string, string>>({});
  const [r, setR] = useState<Replay | null>(null);
  const [group, setGroup] = useState(0);
  const [reason, setReason] = useState("");
  const [saved, setSaved] = useState("");
  const test = useAction(), save = useAction();
  if (!data) return <Loading error={error} />;
  const changes: Policy = Object.fromEntries(Object.entries(typed).filter(([k, v]) => v.trim() !== "" && Number(v) !== data.settings[k]).map(([k, v]) => [k, Number(v)]));
  const none = Object.keys(changes).length === 0;
  return (
    <>
      <div className="title"><div><h1>Policy</h1><p className="quiet">Try new settings on past payments first. Nothing changes until the manager saves them. Policy {data.policy_id} is in force.</p></div></div>
      <div className="tabs" role="group" aria-label="Settings">{GROUPS.map(([name, items], i) => <button key={name} aria-pressed={group === i} onClick={() => setGroup(i)}>{name}{items.some(([k]) => k in changes) && " •"}</button>)}</div>
      <Panel>
        {[GROUPS[group]].map(([name, items]) => (
          <fieldset key={name} aria-label={name}><div className="fields">
            {items.map(([k, label]) => <label key={k} className={k in changes ? "changed" : ""}>{label}
              <input type="number" min="0" step="any" value={typed[k] ?? String(data.settings[k])} onChange={(e) => { setR(null); setSaved(""); setTyped({ ...typed, [k]: e.target.value }); }} />
              {k in changes && <small>now {data.settings[k]}</small>}</label>)}
          </div></fieldset>
        ))}
        <ErrorNote>{test.error}</ErrorNote>
        {saved && <p className="note good" role="status">{saved}</p>}
        <div className="row">
          <button disabled={none || test.busy} onClick={() => test.run(async () => setR(await api("/policy/replay", { changes })))}>{test.busy ? "Replaying…" : "Replay on past payments"}</button>
          <button className="second" disabled={none} onClick={() => { setTyped({}); setR(null); }}>Undo changes</button>
        </div>
      </Panel>
      {r && (
        <Panel title={`Result on ${count(r.old.payments)} past payments`}>
          <Compare r={r} />
          <Changed title="Would become stricter" ids={r.stricter} /><Changed title="Would become looser" ids={r.looser} />
          {user.role !== "MANAGER" ? <p className="note">Only the manager can put a policy into force.</p> : (
            <form onSubmit={(e) => { e.preventDefault(); void save.run(async () => {
              const now = await api<{ policy_id: number; settings: Policy }>("/policy", { changes, reason });
              set(now); setTyped({}); setR(null); setReason(""); setSaved(`Policy ${now.policy_id} is now in force for new payments. Earlier decisions stay as they were.`);
            }); }}>
              <label>Why change it?<input required minLength={5} maxLength={1000} value={reason} onChange={(e) => setReason(e.target.value)} /></label>
              <ErrorNote>{save.error}</ErrorNote>
              <button disabled={save.busy}>Put into force</button>
            </form>
          )}
        </Panel>
      )}
    </>
  );
}

function Compare({ r }: { r: Replay }) {
  const lines: [string, keyof Outcome, (n: number) => string, -1 | 0 | 1][] = [   // 1: more is better, -1: less is better
    ["Approved", "approved", count, 0], ["Held", "held", count, 0], ["Blocked", "blocked", count, 0],
    ["Fraud stopped", "fraud_stopped", count, 1], ["Fraud missed", "fraud_missed", count, -1],
    ["Fraud money missed", "fraud_money_missed", (n) => money(Math.round(n)), -1], ["Honest payments delayed", "honest_delayed", count, -1],
  ];
  return (
    <>
      <div className="scroll"><table className="grid">
        <thead><tr><th /><th className="num">Policy now</th><th className="num">New settings</th><th className="num">Change</th></tr></thead>
        <tbody>{lines.filter(([, k]) => r.old[k] !== undefined).map(([name, k, show, good]) => {
          const a = r.old[k]!, b = r.new[k]!, diff = b - a;
          const verdict = !diff || !good ? "" : Math.sign(diff) === good ? "better" : "worse";
          return <tr key={k}><th>{name}</th><td className="num">{show(a)}</td><td className="num">{show(b)}</td><td className="num">{diff ? (diff > 0 ? "+" : "−") + show(Math.abs(diff)) : "no change"}{verdict && <small>{verdict}</small>}</td></tr>;
        })}</tbody>
      </table></div>
      <p className="quiet">{r.outcomes_known ? `The fraud and honest numbers cover the ${count(r.outcomes_known)} payments whose answer is known, here from the synthetic data. A real company would only know this for investigated payments.`
        : "No payment has a known outcome yet, so AegisPay cannot say how much fraud each policy stops."}</p>
    </>
  );
}

const Changed = ({ title, ids }: { title: string; ids: string[] }) => ids.length === 0 ? null : (
  <details><summary>{title}: {ids.length === 200 ? "200 or more" : ids.length} payments</summary><p className="ids">{ids.map((i) => <Link key={i} to={"/payments/" + i}>{i}</Link>)}</p></details>
);
