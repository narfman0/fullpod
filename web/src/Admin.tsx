import { useEffect, useState } from "react";
import { admin } from "./api";
import { Health } from "./Health";
import { Loading } from "./Loading";
import type { AdminUser, FeatureFlag } from "./types";

/** Owner-only: health (docs/app-health.md), feature flags, allowlist, pending magic links (paste sender), per-user spend, access requests. */
export function Admin({ onClose, onReplay }: { onClose: () => void; onReplay?: (gameId: string) => void }) {
  const [flags, setFlags] = useState<FeatureFlag[]>([]);
  // Each list is null until its first response (#85): no "· 0", no "None" before the server said so.
  const [emails, setEmails] = useState<string[] | null>(null);
  const [newEmail, setNewEmail] = useState("");
  const [pending, setPending] = useState<{ email: string; link: string; ts: number }[] | null>(null);
  const [sender, setSender] = useState("");
  const [users, setUsers] = useState<AdminUser[] | null>(null);
  const [requests, setRequests] = useState<{ email: string; ip: string; ts: number }[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  const refresh = () =>
    Promise.all([
      admin.flags().then(setFlags),
      admin.allowlist().then(setEmails),
      admin.pending().then((p) => {
        setPending(p.links);
        setSender(p.sender);
      }),
      admin.users().then(setUsers),
      admin.requests().then(setRequests),
    ]).catch((e) => setError(String(e)));
  useEffect(() => {
    void refresh();
    const t = setInterval(refresh, 15000);
    return () => clearInterval(t);
  }, []);

  const copy = async (text: string) => {
    try {
      await navigator.clipboard.writeText(text);
    } catch {
      window.prompt("Copy this link:", text);
    }
  };

  return (
    <main className="lobby admin">
      <div className="lobby-head">
        <button className="link" onClick={onClose}>← Lobby</button>
        <h1>Admin</h1>
        {error && <div className="gen-error">{error}</div>}
      </div>

      <Health onReplay={onReplay} />

      <h2 className="decks-title">Feature flags</h2>
      <ul className="recent-games">
        {flags.map((f) => (
          <li key={f.key} className="recent-game admin-row admin-flag">
            <div>
              <div className="recent-seats">{f.label}</div>
              <div className="recent-meta muted">{f.description}</div>
              {f.caution && <div className="recent-meta gen-error">{f.caution}</div>}
              {f.updated && (
                <div className="recent-meta muted">
                  changed {new Date(f.updated * 1000).toLocaleString()}{f.updated_by ? ` by ${f.updated_by}` : ""}
                </div>
              )}
            </div>
            {f.choices.length > 0 ? (
              <select
                value={String(f.value)}
                onChange={async (e) => {
                  const updated = await admin.setFlag(f.key, e.target.value);
                  setFlags((fs) => fs.map((x) => (x.key === updated.key ? updated : x)));
                }}
              >
                {f.choices.map((c) => (
                  <option key={c} value={c}>{c}</option>
                ))}
              </select>
            ) : (
              <button
                className={f.enabled ? "primary" : ""}
                title={f.enabled ? "On — tap to turn off" : "Off — tap to turn on"}
                onClick={async () => {
                  const updated = await admin.setFlag(f.key, !f.enabled);
                  setFlags((fs) => fs.map((x) => (x.key === updated.key ? updated : x)));
                }}
              >
                {f.enabled ? "On" : "Off"}
              </button>
            )}
          </li>
        ))}
      </ul>

      <h2 className="decks-title">Pending sign-in links {sender ? `· sender: ${sender}` : ""}</h2>
      {pending === null && <Loading />}
      {pending?.length === 0 && <p className="muted">None. When someone on the list asks to sign in, their link shows up here for 15 minutes.</p>}
      <ul className="recent-games">
        {(pending ?? []).map((p) => (
          <li key={p.link} className="recent-game">
            <div className="recent-seats">{p.email}</div>
            <div className="recent-meta muted">
              {Math.max(0, Math.round((p.ts + 15 * 60 - Date.now() / 1000) / 60))} min left ·{" "}
              <button className="link" onClick={() => copy(p.link)}>copy link</button>
            </div>
          </li>
        ))}
      </ul>

      <h2 className="decks-title">Allowlist{emails ? ` · ${emails.length}` : ""}</h2>
      <form
        className="gen-box"
        onSubmit={async (e) => {
          e.preventDefault();
          if (!newEmail.trim()) return;
          setEmails(await admin.allow(newEmail.trim()));
          setNewEmail("");
        }}
      >
        <input type="email" placeholder="friend@example.com" value={newEmail} onChange={(e) => setNewEmail(e.target.value)} />
        <button className="primary" disabled={!newEmail.trim()}>Invite</button>
      </form>
      {emails === null && <Loading />}
      <ul className="recent-games">
        {(emails ?? []).map((e) => (
          <li key={e} className="recent-game admin-row">
            <span>{e}</span>
            <button className="x" title="Remove from the allowlist" onClick={async () => setEmails(await admin.disallow(e))}>×</button>
          </li>
        ))}
      </ul>

      <h2 className="decks-title">People{users ? ` · ${users.length}` : ""}</h2>
      {users === null && <Loading />}
      <div className="table-scroll">
        <table className="admin-table">
          <thead>
            <tr><th>name</th><th>email</th><th>role</th><th>plan</th><th>credit</th><th>today</th><th>month</th><th>all time</th><th>last seen</th></tr>
          </thead>
          <tbody>
            {(users ?? []).map((u) => (
              <tr key={u.user_id}>
                <td>{u.name || <span className="muted">—</span>}</td>
                <td>{u.email || <span className="muted">—</span>}</td>
                <td>
                  {u.role === "owner" ? (
                    "owner"
                  ) : (
                    <button
                      className="link"
                      title={
                        u.role === "tester"
                          ? "Tester: keeps LLM features while they are switched to owner-only above (their plan still applies). Tap to make a friend again."
                          : "Friend: locked out while LLM features are owner-only. Tap to make a tester."
                      }
                      onClick={async () => {
                        await admin.setRole(u.user_id, u.role === "tester" ? "friend" : "tester");
                        await refresh();
                      }}
                    >
                      {u.role === "tester" ? "tester ✓" : "friend"}
                    </button>
                  )}
                </td>
                <td>
                  {u.role === "owner" ? (
                    "owner"
                  ) : (
                    <>
                      <select
                        value={u.plan}
                        title="The plan set by hand (docs/plans.md). An account's plan is the higher of this and what its Patreon pledge is worth, so a pledge can hold it above what you pick."
                        onChange={async (e) => {
                          await admin.setPlan(u.user_id, e.target.value);
                          await refresh();
                        }}
                      >
                        <option value="free">free</option>
                        <option value="supporter">supporter</option>
                        <option value="pro">pro</option>
                      </select>
                      {u.patreon && (
                        <span className="muted" title={`Patreon: ${u.patreon.name || "linked"} · ${u.patreon.status ?? "no pledge"} · $${(u.patreon.cents / 100).toFixed(2)}/month`}>
                          {" "}patreon: {u.patreon.plan}
                        </span>
                      )}
                    </>
                  )}
                </td>
                <td className="admin-credit">
                  <span>${u.credits_usd.toFixed(2)}</span>
                  <button
                    className="link"
                    title="Grant credit (docs/credits.md). The same thing `client.py credits grant` posts."
                    onClick={async () => {
                      const raw = window.prompt(`Grant how much credit to ${u.name || u.user_id}? (USD; a negative amount takes it back)`, "5");
                      if (raw === null) return;
                      const usd = Number(raw);
                      if (!usd) return;
                      const note = window.prompt("What for? (stored on the row)", "owner grant") ?? "";
                      await admin.grant(u.user_id, usd, usd > 0 ? "grant" : "adjust", note);
                      await refresh();
                    }}
                  >
                    +
                  </button>
                </td>
                <td>${u.today_usd.toFixed(2)}</td>
                <td>${u.month_usd.toFixed(2)}</td>
                <td>${u.total_usd.toFixed(2)}</td>
                <td>{u.last_seen ? new Date(u.last_seen * 1000).toLocaleString() : "—"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <h2 className="decks-title">Access requests{requests ? ` · ${requests.length}` : ""}</h2>
      {requests === null && <Loading />}
      {requests?.length === 0 && <p className="muted">Nobody outside the list has asked to sign in.</p>}
      <ul className="recent-games">
        {[...(requests ?? [])].reverse().slice(0, 50).map((r, i) => (

          <li key={i} className="recent-game admin-row">
            <span>{r.email} <span className="muted">· {new Date(r.ts * 1000).toLocaleString()}</span></span>
            <button onClick={async () => setEmails(await admin.allow(r.email))}>Invite</button>
          </li>
        ))}
      </ul>
    </main>
  );
}
