import { useEffect, useState } from "react";
import { reports, tokens } from "./api";
import type { AccessToken, ProblemReport, ReportState } from "./types";

/**
 * The account sheet, from the lobby's account bar: your problem reports with
 * where each one is (docs/app-health.md "queue") and a Verify when a fix is
 * waiting for you, and personal access tokens for scripts and CI
 * (docs/soft-launch-auth.md). Tokens show once; there is nothing to copy later.
 */

/** What each state means to the person who filed the report. */
export const STATE_WORDS: Record<ReportState, string> = {
  new: "Received — not looked at yet",
  triaged: "Understood — waiting for the host to approve a fix",
  approved: "A fix is approved",
  in_progress: "Being fixed",
  on_dev: "A fix is on the dev box — please test it",
  fixed: "Fixed",
  not_a_bug: "Closed — working as intended",
  duplicate: "Closed — already reported",
};

export function AccountSheet({ onClose }: { onClose: () => void }) {
  const [mine, setMine] = useState<ProblemReport[] | null>(null);
  const [toks, setToks] = useState<AccessToken[] | null>(null);
  const [fresh, setFresh] = useState<{ id: string; token: string } | null>(null);
  const [label, setLabel] = useState("");
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  const refresh = () => {
    reports.mine().then(setMine).catch((e) => setError(String(e)));
    tokens.list().then(setToks).catch((e) => setError(String(e)));
  };
  useEffect(refresh, []);

  const verify = async (r: ProblemReport, worked: boolean) => {
    const note = worked ? undefined : window.prompt("What still goes wrong?") ?? undefined;
    if (!worked && note === undefined) return;
    try {
      await reports.verify(r.id, worked, note);
      refresh();
    } catch (e) {
      setError(String(e));
    }
  };
  const mint = async () => {
    try {
      const t = await tokens.create(label.trim() || "token");
      setFresh({ id: t.id, token: t.token });
      setLabel("");
      refresh();
    } catch (e) {
      setError(String(e));
    }
  };
  const revoke = async (t: AccessToken) => {
    if (!window.confirm(`Revoke "${t.label}"? Anything using it stops working.`)) return;
    try {
      await tokens.revoke(t.id);
      if (fresh?.id === t.id) setFresh(null);
      refresh();
    } catch (e) {
      setError(String(e));
    }
  };

  return (
    <div className="sheet-backdrop" onClick={onClose}>
      <div className="sheet account-sheet" onClick={(e) => e.stopPropagation()} role="dialog" aria-label="Account">
        <div className="sheet-grip" />
        <div className="sheet-title">
          <span className="sheet-name">Account</span>
        </div>
        {error && <p className="error">{error}</p>}

        <h3>Your reports</h3>
        {mine === null ? (
          <p className="muted">Loading…</p>
        ) : mine.length === 0 ? (
          <p className="muted">None yet. "Report" on the board or in History, or "Send an idea" below.</p>
        ) : (
          <ul className="recent-games">
            {mine.map((r) => {
              const st = r.state ?? "new";
              return (
                <li key={r.id} className="recent-game admin-row">
                  <div>
                    <div className="recent-seats">{r.note}</div>
                    <div className="recent-meta">
                      <span className={`badge report-${st}`}>{STATE_WORDS[st] ?? st}</span>
                    </div>
                    {r.latest_note && st !== "new" && (
                      <div className="recent-why muted" title={new Date(r.latest_note.ts * 1000).toLocaleString()}>
                        {r.latest_note.text}
                      </div>
                    )}
                    <div className="recent-meta muted">{new Date(r.ts * 1000).toLocaleString()}{r.game_id ? <> · <code>{r.game_id}</code></> : null}</div>
                  </div>
                  {st === "on_dev" && (
                    <div className="recent-actions">
                      <button className="primary" onClick={() => void verify(r, true)}>It works</button>
                      <button onClick={() => void verify(r, false)}>Still broken</button>
                    </div>
                  )}
                </li>
              );
            })}
          </ul>
        )}

        <h3>Access tokens</h3>
        <p className="muted">For scripts and CI: <code>Authorization: Bearer fp_…</code> is you wherever the cookie is. A token is shown once.</p>
        {fresh && (
          <p className="token-fresh">
            New token — copy it now: <code>{fresh.token}</code>
          </p>
        )}
        {toks && toks.length > 0 && (
          <ul className="recent-games">
            {toks.map((t) => (
              <li key={t.id} className="recent-game admin-row">
                <div>
                  <div className="recent-seats">{t.label} <code className="muted">{t.id}</code></div>
                  <div className="recent-meta muted">
                    created {new Date(t.created * 1000).toLocaleDateString()} · {t.last_used ? `last used ${new Date(t.last_used * 1000).toLocaleString()}` : "never used"}
                  </div>
                </div>
                <div className="recent-actions">
                  <button className="x" title="Revoke" onClick={() => void revoke(t)}>×</button>
                </div>
              </li>
            ))}
          </ul>
        )}
        <div className="sheet-actions">
          <input value={label} onChange={(e) => setLabel(e.target.value)} placeholder="Label (e.g. laptop, CI)" onKeyDown={(e) => e.key === "Enter" && void mint()} />
          <button onClick={() => void mint()}>New token</button>
        </div>

        <button className="sheet-close" onClick={onClose}>Close</button>
      </div>
    </div>
  );
}
