import { useState, type FormEvent } from "react";
import { del, patch, post, request } from "../api/client";
import type { List, Member, Role, WorkspaceSettings } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { ErrorState, Loading, Notice } from "../components/States";
import { useAsync } from "../hooks/useAsync";

const ROLES: Role[] = ["admin", "editor", "reader"];

function SettingsForm({ ws, onSaved }: { ws: WorkspaceSettings; onSaved: (msg: string) => void }) {
  const [name, setName] = useState(ws.name);
  const [retention, setRetention] = useState(ws.retention_days?.toString() ?? "");
  const [budget, setBudget] = useState(ws.daily_token_budget?.toString() ?? "");
  const [error, setError] = useState<string | null>(null);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    try {
      await patch("/api/v1/workspace", {
        name,
        retention_days: retention ? Number(retention) : null,
        clear_retention: retention === "",
        daily_token_budget: budget ? Number(budget) : null,
      });
      onSaved("Workspace settings saved.");
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }

  return (
    <form className="card form-grid" onSubmit={(e) => void submit(e)}>
      <h2>Settings</h2>
      <label htmlFor="ws-name">Name</label>
      <input id="ws-name" value={name} maxLength={200} onChange={(e) => setName(e.target.value)} required />
      <label htmlFor="ws-retention">Delete conversations older than (days, empty = keep)</label>
      <input id="ws-retention" type="number" min={1} max={3650} value={retention} onChange={(e) => setRetention(e.target.value)} />
      <label htmlFor="ws-budget">Daily token budget for paid answer models (empty keeps the current value)</label>
      <input id="ws-budget" type="number" min={0} value={budget} onChange={(e) => setBudget(e.target.value)} />
      <p className="muted small">
        Slug <code>{ws.slug}</code> · active index configuration #{ws.active_index_config_id ?? "none"}
      </p>
      {error && (
        <p className="field-error" role="alert">
          {error}
        </p>
      )}
      <div>
        <button type="submit" className="btn btn-primary">
          Save
        </button>
      </div>
    </form>
  );
}

export function WorkspacePage() {
  const { user } = useAuth();
  const ws = useAsync(() => request<WorkspaceSettings>("/api/v1/workspace"), []);
  const members = useAsync(() => request<List<Member>>("/api/v1/workspace/members?limit=100"), []);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<Role>("reader");

  async function run(fn: () => Promise<unknown>, msg: string) {
    setError(null);
    setNotice(null);
    try {
      await fn();
      setNotice(msg);
      members.reload();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }

  return (
    <div className="page">
      <h1>Workspace &amp; members</h1>
      {notice && <Notice kind="success">{notice}</Notice>}
      {error && (
        <p className="field-error" role="alert">
          {error}
        </p>
      )}
      <div className="grid-2">
        {ws.error && <ErrorState message={ws.error} onRetry={ws.reload} />}
        {ws.loading && !ws.data && <Loading />}
        {ws.data && (
          <SettingsForm
            key={ws.data.id}
            ws={ws.data}
            onSaved={(m) => {
              setNotice(m);
              ws.reload();
            }}
          />
        )}
        <form
          className="card form-grid"
          onSubmit={(e) => {
            e.preventDefault();
            void run(() => post("/api/v1/workspace/members", { email, role }), `${email} added as ${role}.`).then(() =>
              setEmail(""),
            );
          }}
        >
          <h2>Add an existing user</h2>
          <label htmlFor="member-email">Email</label>
          <input id="member-email" type="email" value={email} onChange={(e) => setEmail(e.target.value)} required />
          <label htmlFor="member-role">Role</label>
          <select id="member-role" value={role} onChange={(e) => setRole(e.target.value as Role)}>
            {ROLES.map((r) => (
              <option key={r}>{r}</option>
            ))}
          </select>
          <div>
            <button type="submit" className="btn">
              Add member
            </button>
          </div>
        </form>
      </div>
      <div className="card table-wrap">
        <h2>Members</h2>
        {members.error && <ErrorState message={members.error} onRetry={members.reload} />}
        <table className="table compact">
          <thead>
            <tr>
              <th scope="col">Name</th>
              <th scope="col">Email</th>
              <th scope="col">Role</th>
              <th scope="col">
                <span className="sr-only">Actions</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {members.data?.items.map((m) => (
              <tr key={m.user_id}>
                <td>{m.full_name}</td>
                <td>{m.email}</td>
                <td>
                  <select
                    aria-label={`Role of ${m.email}`}
                    value={m.role}
                    onChange={(e) =>
                      void run(
                        () => patch(`/api/v1/workspace/members/${m.user_id}`, { role: e.target.value }),
                        `${m.email} is now ${e.target.value}.`,
                      )
                    }
                  >
                    {ROLES.map((r) => (
                      <option key={r}>{r}</option>
                    ))}
                  </select>
                </td>
                <td>
                  {m.user_id !== user?.id && (
                    <button
                      type="button"
                      className="btn btn-ghost"
                      onClick={() => {
                        if (window.confirm(`Remove ${m.email} from this workspace?`)) {
                          void run(() => del(`/api/v1/workspace/members/${m.user_id}`), `${m.email} removed.`);
                        }
                      }}
                    >
                      Remove
                    </button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
