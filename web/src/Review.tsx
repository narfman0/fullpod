import { useEffect, useState } from "react";
import { getMe, getReview, requestReview } from "./api";
import { ManaText } from "./ManaText";
import type { Review } from "./types";

/** A game's after-action report for one seat (docs/game-review.md): the
 * cached review if there is one, else an offer to ask for it — one Sonnet
 * call, a few cents, charged to you. "Show me" on a turn entry opens the
 * replay at that moment. */
export function ReviewSheet({ gameId, seat, initial, onClose, onJump }: { gameId: string; seat: string; /** Already in hand (the account page): no fetch, no offer. */ initial?: Review; onClose: () => void; onJump?: (seq: number) => void }) {
  const [review, setReview] = useState<Review | null | undefined>(initial); // undefined = loading
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // What this costs, said before it runs (docs/credits.md); the server is the
  // one source of the number.
  const [costUsd, setCostUsd] = useState<number | null>(null);
  useEffect(() => {
    if (initial) return;
    getMe().then((m) => setCostUsd(m ? (m.credits?.estimates_usd.review ?? null) : null)).catch(() => {});
  }, [initial]);
  useEffect(() => {
    if (initial) return;
    setReview(undefined);
    setError(null);
    getReview(gameId, seat).then(setReview).catch((e) => { setReview(null); setError(friendly(e)); });
  }, [gameId, seat, initial]);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  const ask = async () => {
    setBusy(true);
    setError(null);
    try {
      setReview(await requestReview(gameId, seat));
    } catch (e) {
      setError(friendly(e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="sheet-backdrop" onClick={onClose}>
      <div className="sheet review-sheet" onClick={(e) => e.stopPropagation()} role="dialog" aria-label="Game review">
        <div className="sheet-grip" />
        <div className="sheet-title">
          <span className="sheet-name">Review</span>
          {review && <span className="muted">{review.model}{review.usd ? ` · $${review.usd.toFixed(2)}` : ""}</span>}
        </div>
        <div className="review-body">
          {review === undefined && !error && <p className="muted">Looking for a review…</p>}
          {review === null && !busy && (
            <div className="review-offer">
              <p>An AI coach reads the whole game from your seat and writes what to do differently next time — a summary, the turns that mattered, and the habits it saw. One call, kept with the game.</p>
              <button className="primary" onClick={() => void ask()}>
                Review this game{costUsd !== null ? ` · ~$${costUsd.toFixed(2)}` : ""}
              </button>
            </div>
          )}
          {busy && <p className="muted">Reading the game… this takes about half a minute.</p>}
          {error && <p className="gen-error">{error}</p>}
          {review && (
            <>
              <p className="review-summary"><ManaText text={review.summary} /></p>
              {review.turns.length > 0 && (
                <>
                  <h3>Turns that mattered</h3>
                  <ol className="review-turns">
                    {review.turns.map((t, i) => (
                      <li key={i}>
                        <div className="review-turn-head">
                          <span className="badge">T{t.turn}</span>
                          {onJump && t.seq !== null && t.seq !== undefined && <button className="link" onClick={() => onJump(t.seq as number)}>Show me</button>}
                        </div>
                        <div><span className="muted">You:</span> <ManaText text={t.did} /></div>
                        <div><span className="muted">Better:</span> <ManaText text={t.better} /></div>
                        <div className="review-why"><ManaText text={t.why} /></div>
                      </li>
                    ))}
                  </ol>
                </>
              )}
              {review.patterns.length > 0 && (
                <>
                  <h3>Patterns</h3>
                  <ul className="review-patterns">
                    {review.patterns.map((p, i) => (
                      <li key={i}><ManaText text={p} /></li>
                    ))}
                  </ul>
                </>
              )}
              {review.deck_notes && (
                <>
                  <h3>Deck notes</h3>
                  <p><ManaText text={review.deck_notes} /></p>
                </>
              )}
            </>
          )}
        </div>
        <button className="sheet-close" onClick={onClose}>Close</button>
      </div>
    </div>
  );
}

/** The server's reason in plain words: the plan gate, a budget, a watcher, a running game. */
function friendly(e: unknown): string {
  const s = String(e);
  const m = s.match(/^Error: (\d{3}): (.*)$/s);
  if (!m) return s;
  try {
    const body = JSON.parse(m[2]) as { detail?: string };
    if (body.detail) return body.detail;
  } catch {
    /* not JSON */
  }
  return m[2] || s;
}
