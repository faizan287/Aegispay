import { useState } from "react";
import { api, token, type User } from "../api";
import { ErrorNote, useAction } from "../ui";

export function LoginPage({ done }: { done: (u: User) => void }) {
  const [username, setName] = useState("");
  const [password, setPassword] = useState("");
  const { busy, error, run } = useAction();
  return (
    <div className="login">
      <form className="panel" onSubmit={(e) => {
        e.preventDefault();
        void run(async () => {
          const r = await api<{ token: string; user: User }>("/login", { username, password });
          token.set(r.token);
          done(r.user);
        });
      }}>
        <h1>AegisPay</h1>
        <p className="quiet">Checks every vendor payment before it leaves the company.</p>
        <label>Username<input autoFocus required autoComplete="username" value={username} onChange={(e) => setName(e.target.value)} /></label>
        <label>Password<input required type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} /></label>
        <ErrorNote>{error}</ErrorNote>
        <button disabled={busy}>Log in</button>
      </form>
    </div>
  );
}
