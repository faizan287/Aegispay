import "@fontsource-variable/public-sans";
import "./style.css";
import { useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { HashRouter, Link, NavLink, Route, Routes, useLocation } from "react-router-dom";
import { api, token, type User } from "./api";
import { AuditPage } from "./pages/Audit";
import { BankPage } from "./pages/Bank";
import { DashboardPage } from "./pages/Dashboard";
import { ImportPage } from "./pages/Import";
import { LoginPage } from "./pages/Login";
import { NewPaymentPage } from "./pages/NewPayment";
import { PaymentPage } from "./pages/Payment";
import { PaymentsPage } from "./pages/Payments";
import { PolicyPage } from "./pages/Policy";
import { VendorPage, VendorsPage } from "./pages/Vendors";

function App() {
  const [user, setUser] = useState<User | null>(null);
  const [ready, setReady] = useState(!token.get());
  useEffect(() => {
    const out = () => setUser(null);
    window.addEventListener("logged-out", out);
    if (token.get()) api<User>("/me").then(setUser, () => {}).finally(() => setReady(true));
    return () => window.removeEventListener("logged-out", out);
  }, []);
  const { pathname } = useLocation();
  useEffect(() => { window.scrollTo(0, 0); }, [pathname]);

  if (!ready) return null;
  if (!user) return <LoginPage done={setUser} />;
  const logout = async () => {
    await api("/logout", {}).catch(() => {});
    token.clear();
    setUser(null);
  };
  return (
    <>
      <header className="top">
        <Link to="/" className="brand"><svg viewBox="0 0 32 32" aria-hidden><path d="M16 2 28 7v9c0 7-5 12-12 14C9 28 4 23 4 16V7z" /><path d="M10 16l4 4 8-8" /></svg>AegisPay</Link>
        <nav>
          <NavLink to="/" end>Overview</NavLink>
          <NavLink to="/payments">Payments</NavLink>
          <NavLink to="/new">New payment</NavLink>
          <NavLink to="/vendors">Vendors</NavLink>
          <NavLink to="/bank">Demo bank</NavLink>
          <NavLink to="/import">Import a file</NavLink>
          <NavLink to="/policy">Policy</NavLink>
          <NavLink to="/audit">Audit log</NavLink>
        </nav>
        <div className="who"><span>{user.username}{user.role.toLowerCase() !== user.username && ` · ${user.role.toLowerCase()}`}</span><button className="plain" onClick={logout}>Log out</button></div>
      </header>
      <main>
        <Routes>
          <Route path="/" element={<DashboardPage />} />
          <Route path="/payments" element={<PaymentsPage />} />
          <Route path="/payments/:id" element={<PaymentPage user={user} />} />
          <Route path="/new" element={<NewPaymentPage />} />
          <Route path="/vendors" element={<VendorsPage user={user} />} />
          <Route path="/vendors/:id" element={<VendorPage user={user} />} />
          <Route path="/bank" element={<BankPage />} />
          <Route path="/import" element={<ImportPage />} />
          <Route path="/policy" element={<PolicyPage user={user} />} />
          <Route path="/audit" element={<AuditPage />} />
          <Route path="*" element={<p>This page does not exist. <Link to="/">Go to the overview</Link></p>} />
        </Routes>
      </main>
      <footer>College project. All companies and payments here are synthetic, and no real money moves.</footer>
    </>
  );
}

createRoot(document.getElementById("root")!).render(<HashRouter><App /></HashRouter>);
