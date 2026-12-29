import { FileSearch, Landmark, ShieldCheck, Users } from "lucide-react";
import { useState } from "react";
import { api, token, type User } from "../api";
import { ErrorNote, useAction } from "../ui";

export function LoginPage({ done }: { done: (u: User) => void }) {
  const [username, setName] = useState("");
  const [password, setPassword] = useState("");
  const { busy, error, run } = useAction();
  return (
    <div className="login">
      <section className="pitch">
        <div className="brand"><span className="logo"><ShieldCheck size={22} aria-hidden /></span>AegisPay</div>
        <div><h2>Checks every vendor payment before the money leaves.</h2>
          <ul><li><FileSearch aria-hidden />Reads the bill and compares it with the order</li><li><Users aria-hidden />Sends doubtful payments to a second person</li><li><Landmark aria-hidden />The bank pays only what AegisPay allows</li></ul></div>
        <p>College project with synthetic data</p>
      </section>
      <form onSubmit={(e) => {
        e.preventDefault();
        void run(async () => {
          const r = await api<{ token: string; user: User }>("/login", { username, password });
          token.set(r.token);
          done(r.user);
        });
      }}>
        <div><h1>Log in</h1><p className="quiet">Use your own account. Your name goes into the audit log.</p></div>
        <label>Username<input autoFocus required autoComplete="username" value={username} onChange={(e) => setName(e.target.value)} /></label>
        <label>Password<input required type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} /></label>
        <ErrorNote>{error}</ErrorNote>
        <button disabled={busy}>Log in</button>
      </form>
    </div>
  );
}
