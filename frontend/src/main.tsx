import "@fontsource-variable/inter";
import "./style.css";
import { useEffect, useRef, useState } from "react";
import type React from "react";
import { createRoot } from "react-dom/client";
import { Bell, Building2, ChartColumn, CreditCard, FileUp, Landmark, LayoutGrid, LogOut, Menu, Plus, ScrollText, Search, ShieldAlert, ShieldCheck, SlidersHorizontal } from "lucide-react";
import { HashRouter, Link, NavLink, Route, Routes, useLocation, useNavigate } from "react-router-dom";
import { api, token, type Dashboard, type User } from "./api";
import { count, Face, useLoad } from "./ui";
import { AuditPage } from "./pages/Audit";
import { BankPage } from "./pages/Bank";
import { DashboardPage } from "./pages/Dashboard";
import { ImportPage } from "./pages/Import";
import { LoginPage } from "./pages/Login";
import { NewPaymentPage } from "./pages/NewPayment";
import { PaymentPage } from "./pages/Payment";
import { PaymentsPage } from "./pages/Payments";
import { PolicyPage } from "./pages/Policy";
import { ReportsPage } from "./pages/Reports";
import { ReviewPage } from "./pages/Review";
import { NewVendorPage, VendorPage, VendorsPage } from "./pages/Vendors";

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
    <Frame user={user} logout={logout}>
        <Routes>
          <Route path="/" element={<DashboardPage user={user} />} />
          <Route path="/payments" element={<PaymentsPage />} />
          <Route path="/payments/:id/:tab?" element={<PaymentPage user={user} />} />
          <Route path="/review" element={<ReviewPage user={user} />} />
          <Route path="/reports" element={<ReportsPage />} />
          <Route path="/vendors/new" element={<NewVendorPage user={user} />} />
          <Route path="/new" element={<NewPaymentPage />} />
          <Route path="/vendors" element={<VendorsPage user={user} />} />
          <Route path="/vendors/:id/:tab?" element={<VendorPage user={user} />} />
          <Route path="/bank" element={<BankPage />} />
          <Route path="/import" element={<ImportPage />} />
          <Route path="/policy" element={<PolicyPage user={user} />} />
          <Route path="/audit" element={<AuditPage />} />
          <Route path="*" element={<p>This page does not exist. <Link to="/">Go to the dashboard</Link></p>} />
        </Routes>
    </Frame>
  );
}

const MENU = [
  ["Menu", [["/", LayoutGrid, "Dashboard"], ["/new", Plus, "New payment"], ["/review", ShieldAlert, "Review"], ["/payments", CreditCard, "Payments"], ["/vendors", Building2, "Vendors"]]],
  ["Tools", [["/reports", ChartColumn, "Reports"], ["/policy", SlidersHorizontal, "Policy"], ["/audit", ScrollText, "Audit log"], ["/bank", Landmark, "Demo bank"], ["/import", FileUp, "Import a file"]]],
] as const;

function Frame({ user, logout, children }: { user: User; logout: () => void; children: React.ReactNode }) {
  const [open, setOpen] = useState(false);
  const { data: d, reload } = useLoad<Dashboard>("/dashboard");
  const { pathname } = useLocation();
  const navigate = useNavigate();
  const find = useRef<HTMLInputElement>(null);
  useEffect(() => { setOpen(false); }, [pathname]);
  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); find.current?.focus(); }
      if (e.key === "Escape") setOpen(false);
    };
    window.addEventListener("changed", reload);
    window.addEventListener("keydown", key);
    return () => { window.removeEventListener("changed", reload); window.removeEventListener("keydown", key); };
  }, [reload]);
  const waiting = d?.mine ?? 0;                             // only what this user can settle
  return (
    <div className={"app" + (open ? " open" : "")}>
      <aside className="side">
        <Link to="/" className="brand"><span className="logo"><ShieldCheck size={22} aria-hidden /></span><span>AegisPay<small>Payment firewall</small></span></Link>
        <nav aria-label="Pages">
          {MENU.map(([name, items]) => <div key={name}><h2>{name}</h2>{items.map(([to, Icon, label]) => <NavLink key={to} to={to} end={to === "/"}><Icon aria-hidden /><span>{label}</span>{to === "/review" && waiting > 0 && <b className="n bad">{count(waiting)}</b>}</NavLink>)}</div>)}
        </nav>
        <div className="gap" />
        <div className="who"><Face name={user.username} kind="round" /><div>{user.username}<small>{user.role === "MANAGER" ? "Manager" : "Clerk"}</small></div>
          <button className="icon" onClick={logout} aria-label="Log out" title="Log out"><LogOut aria-hidden /></button></div>
      </aside>
      <button className="shade" aria-label="Close menu" onClick={() => setOpen(false)} />
      <div>
        <header className="bar">
          <button className="icon menu" aria-label="Open menu" aria-expanded={open} onClick={() => setOpen(true)}><Menu aria-hidden /></button>
          <form className="find" role="search" onSubmit={(e) => { e.preventDefault(); const q = find.current!.value.trim(); if (q) { navigate("/payments?" + new URLSearchParams({ status: "", search: q })); find.current!.value = ""; find.current!.blur(); } }}>
            <Search aria-hidden /><input ref={find} type="search" aria-label="Search all payments" placeholder="Search payments, invoices or vendors" /><kbd>Ctrl K</kbd>
          </form>
          <Link className="icon" to="/review" aria-label={`${waiting} payments are waiting for you`} title={`${count(waiting)} payments are waiting for you`}><Bell aria-hidden />{waiting > 0 && <i />}</Link>
        </header>
        <main>{children}</main>
        <footer>College project. All companies and payments here are synthetic, and no real money moves.</footer>
      </div>
    </div>
  );
}

createRoot(document.getElementById("root")!).render(<HashRouter><App /></HashRouter>);
