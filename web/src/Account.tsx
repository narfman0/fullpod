import { useEffect, useState } from "react";
import { PlansSection } from "./Plans";
import { myCredits, myReviews, people, reports, tokens } from "./api";
import { MatSettings } from "./MatPicker";
import { ReviewSheet } from "./Review";
import type { AccessToken, CreditEntry, Credits, Me, MyReview, ProblemReport, ReportState, Visibility } from "./types";

/**
 * The account sheet, from the lobby's account bar: your problem reports with
 * their status and what was done about them (docs/app-health.md "queue"),
 * personal access tokens for scripts and CI (docs/soft-launch-auth.md;
 * tokens show once, there is nothing to copy later), and whether your
 * history is listed to other people (docs/share-replays.md), your
 * playmats (`MatPicker.tsx`, docs/board-ui.md "Playmats"), your credit
 * balance and its ledger (docs/credits.md), and the game reviews you paid
 * for (docs/game-review.md) — yours to reopen even after the game's logs
 * are gone.
 */

/** What each state means to the person who filed the report. */
export const STATE_WORDS: Record<ReportState, string> = {
  new: "Received — no status yet",
  in_progress: "In progress",
  closed: "Closed",
};

/** The same states in a badge's worth of words (a History row, docs/app-health.md). */
export const STATE_BADGE: Record<ReportState, string> = {
  new: "reported",
  in_progress: "reported · in progress",
  closed: "reported · closed",
};

export function AccountSheet({ me, onClose, onReplay, patreonOutcome }: { me: Me | null; onClose: () => void; /** What the Patreon callback said, when it is what opened the sheet. */ patreonOutcome?: string | null; /** Open a game's replay from a review's row (`at` = the cited decision). */ onReplay?: (gameId: string, pov: string, at?: number) => void }) {
  const [mine, setMine] = useState<ProblemReport[] | null>(null);
  const [paid, setPaid] = useState<MyReview[] | null>(null);
  const [open, setOpen] = useState<MyReview | null>(null);
  const [history, setHistory] = useState<Visibility>(me?.history_visibility ?? "public");
  const [emails, setEmails] = useState<boolean>(me?.report_emails ?? true);
  const [toks, setToks] = useState<AccessToken[] | null>(null);
  const [credit, setCredit] = useState<{ credits: Credits; entries: CreditEntry[] } | null>(null);
  const [buying, setBuying] = useState(false);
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
    myReviews().then(setPaid).catch(() => setPaid([]));
    myCredits().then(setCredit).catch(() => setCredit(null));
  };
  useEffect(refresh, []);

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

        {me?.llm_visible && <PlansSection me={me} outcome={patreonOutcome} />}

        <h3>Your history</h3>
        <p className="muted">
          {history === "public"
            ? "Public: people who follow you see your games and can open their replays (a game the host made private stays private; \"Hide\" in History leaves one out)."
            : "Private: nobody sees your history but you and the host — except games you sat at together."}
        </p>
        <div className="sheet-actions">
          <button
            onClick={() => {
              const next: Visibility = history === "public" ? "private" : "public";
              people.setHistoryVisibility(next).then(setHistory).catch((e) => setError(String(e)));
            }}
          >
            {history === "public" ? "Make my history private" : "Make my history public"}
          </button>
        </div>

        <MatSettings initial={me?.mats} onError={(e) => setError(String(e))} />

        {credit && me?.llm_visible && (
          <>
            <h3>Credit</h3>
            <p className="muted">
              AI opponents and reviews draw on your balance — about ${(credit.credits.estimates_usd.game ?? 0).toFixed(2)} per AI opponent in a game,
              ${(credit.credits.estimates_usd.review ?? 0).toFixed(2)} a review. Games you have running hold what they are
              expected to cost until they end; free XMage-AI games cost nothing.
            </p>
            <p className="credit-balance">
              ${Math.max(credit.credits.balance_usd, 0).toFixed(2)} left
              {credit.credits.reserved_usd > 0 ? <span className="muted"> · ${credit.credits.reserved_usd.toFixed(2)} held by running games</span> : null}
              <span className="muted"> · ${credit.credits.month_charged_usd.toFixed(2)} charged this month</span>
            </p>
            <div className="sheet-actions">
              <button onClick={() => setBuying(true)}>Buy credits</button>
            </div>
            {buying && <p className="muted">Not yet — there is no checkout here. A paid plan brings credit each month; for more, ask the host to top you up.</p>}
            {credit.entries.length === 0 ? (
              <p className="muted">Nothing on your ledger yet.</p>
            ) : (
              <ul className="credit-ledger">
                {credit.entries.slice(0, 30).map((e, i) => (
                  <li key={i}>
                    <span className="muted">{new Date(e.ts * 1000).toLocaleDateString()}</span>
                    <span>{e.reason}{e.ref ? ` · ${e.ref}` : ""}</span>
                    <span className={e.delta_usd < 0 ? "credit-out" : "credit-in"}>
                      {e.delta_usd < 0 ? "-" : "+"}${Math.abs(e.delta_usd).toFixed(4)}
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </>
        )}

        {me?.llm_visible && (
          <>
            <h3>Your reviews</h3>
            <p className="muted">What you paid for stays here: a review opens even after its game's logs are deleted.</p>
            {paid === null ? (
              <p className="muted">Loading…</p>
            ) : paid.length === 0 ? (
              <p className="muted">None yet. "Review" on a finished game in History asks an AI coach what you could have done better.</p>
            ) : (
              <ul className="recent-games">
                {paid.map((m) => {
                  const g = m.game;
                  const seats = g ? g.seats.map((s) => s.deck ?? s.label).join(" vs ") : `game ${m.review.game_id} (logs deleted)`;
                  return (
                    <li key={`${m.review.game_id}:${m.review.seat}`} className="recent-game">
                      <div className="recent-main">
                        <div className="recent-seats">{seats}</div>
                        <div className="recent-meta muted">
                          {new Date(m.review.created * 1000).toLocaleDateString()}
                          {m.review.usd ? ` · $${m.review.usd.toFixed(2)}` : ""}
                          {g?.result ? ` · ${g.result}` : ""}
                        </div>
                      </div>
                      <div className="recent-actions">
                        <button className="link" onClick={() => setOpen(m)}>Open</button>
                        {g && onReplay && <button className="link" onClick={() => { onClose(); onReplay(m.review.game_id, m.review.seat); }}>Replay</button>}
                      </div>
                    </li>
                  );
                })}
              </ul>
            )}
            {open && (
              <ReviewSheet
                gameId={open.review.game_id}
                seat={open.review.seat}
                initial={open.review}
                onClose={() => setOpen(null)}
                onJump={open.game && onReplay ? (seq) => { setOpen(null); onClose(); onReplay(open.review.game_id, open.review.seat, seq); } : undefined}
              />
            )}
          </>
        )}

        <h3>Your reports</h3>
        <p className="muted">
          {emails
            ? "When one is closed you get an email saying what was done. It is listed here either way."
            : "No emails: what was done about each one is listed here."}
        </p>
        <div className="sheet-actions">
          <button
            onClick={() => {
              reports.setEmails(!emails).then(setEmails).catch((e) => setError(String(e)));
            }}
          >
            {emails ? "Stop emailing me about my reports" : "Email me when a report is closed"}
          </button>
        </div>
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
                    {(r.notes ?? []).map((n, i) => (
                      <div key={i} className="recent-why muted" title={new Date(n.ts * 1000).toLocaleString()}>
                        {n.text}
                      </div>
                    ))}
                    <div className="recent-meta muted">{new Date(r.ts * 1000).toLocaleString()}{r.game_id ? <> · <code>{r.game_id}</code></> : null}</div>
                  </div>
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
