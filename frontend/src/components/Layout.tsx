import { useState } from "react";
import { NavLink, Outlet } from "react-router-dom";
import type { Role } from "../api/types";
import { useAuth } from "../auth/AuthContext";

const LINKS: { to: string; label: string; roles?: Role[] }[] = [
  { to: "/", label: "Ask" },
  { to: "/documents", label: "Documents" },
  { to: "/jobs", label: "Ingestion jobs", roles: ["admin", "editor"] },
  { to: "/feedback", label: "Feedback review", roles: ["admin"] },
  { to: "/evaluation", label: "Evaluation", roles: ["admin"] },
  { to: "/workspace", label: "Workspace & members", roles: ["admin"] },
  { to: "/usage", label: "Usage & audit", roles: ["admin"] },
];

export function Layout() {
  const { user, logout, can, switchWorkspace } = useAuth();
  const [open, setOpen] = useState(false);
  return (
    <div className="app">
      <a href="#main" className="skip-link">
        Skip to content
      </a>
      <header className="topbar">
        <button
          type="button"
          className="btn menu-btn"
          aria-expanded={open}
          aria-controls="sidenav"
          onClick={() => setOpen((o) => !o)}
        >
          Menu
        </button>
        <span className="brand">Knowledge Assistant</span>
        <span className="topbar-user">
          {user && user.memberships.length > 1 ? (
            <select
              value={user.workspace_id}
              onChange={(e) => void switchWorkspace(Number(e.target.value))}
              aria-label="Workspace"
            >
              {user.memberships.map((m) => (
                <option key={m.workspace_id} value={m.workspace_id}>
                  {m.workspace_name} ({m.role})
                </option>
              ))}
            </select>
          ) : (
            <span className="muted">{user?.workspace_name}</span>
          )}
          <span className="muted">
            {user?.email} · <strong>{user?.role}</strong>
          </span>
          <button type="button" className="btn btn-ghost" onClick={logout}>
            Sign out
          </button>
        </span>
      </header>
      <nav id="sidenav" className={`sidenav ${open ? "open" : ""}`} aria-label="Main">
        {LINKS.filter((l) => !l.roles || can(...l.roles)).map((l) => (
          <NavLink key={l.to} to={l.to} end={l.to === "/"} onClick={() => setOpen(false)}>
            {l.label}
          </NavLink>
        ))}
        <p className="nav-note">Portfolio demo · fictional sample documents · answers cite their sources</p>
      </nav>
      <main id="main" className="content" tabIndex={-1}>
        <Outlet key={user?.workspace_id} />
      </main>
    </div>
  );
}
