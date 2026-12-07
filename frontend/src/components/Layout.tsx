import { NavLink, Outlet } from "react-router-dom";

import { useAuth } from "../auth/AuthProvider";
import { useMe } from "../lib/queries";
import {
  IconDashboard,
  IconHoldings,
  IconImport,
  IconInsights,
  IconSignOut,
  IconTax,
  IconTransactions,
} from "./Icons";

const LINKS = [
  { to: "/", label: "Dashboard", icon: <IconDashboard />, end: true },
  { to: "/holdings", label: "Holdings", icon: <IconHoldings /> },
  { to: "/transactions", label: "Transactions", icon: <IconTransactions /> },
  { to: "/tax", label: "Tax", icon: <IconTax /> },
  { to: "/insights", label: "Insights", icon: <IconInsights /> },
  { to: "/import", label: "Import", icon: <IconImport /> },
];

export function Layout() {
  const { session, signOut } = useAuth();
  const me = useMe();
  const who = me.data?.full_name || session?.user.email || "";

  return (
    <div className="app">
      <aside className="sidebar">
        <div className="sidebar-panel">
          <NavLink to="/" className="brand">
            <span className="brand-mark">S</span>
            <span className="brand-name">Securities Saathi</span>
          </NavLink>
          <nav className="nav">
            {LINKS.map((l) => (
              <NavLink key={l.to} to={l.to} end={l.end}>
                {l.icon}
                {l.label}
              </NavLink>
            ))}
          </nav>
          <div className="user">
            <span className="avatar" aria-hidden="true">
              {who.trim().charAt(0).toUpperCase() || "?"}
            </span>
            <span className="user-name" title={session?.user.email}>
              {who}
            </span>
            <button className="icon-btn" onClick={signOut} title="Sign out" aria-label="Sign out">
              <IconSignOut />
            </button>
          </div>
        </div>
      </aside>
      <main className="page">
        <Outlet />
      </main>
    </div>
  );
}
