import { useCallback, useEffect, useState } from "react";
import { getCardByName, getMe, getStrengthen, requestStrengthen } from "./api";
import { CardPeek, usePeek } from "./CardPeek";
import { ManaText } from "./ManaText";
import type { Card, Strengthen } from "./types";

/** "Make this deck stronger" (docs/deck-strengthen.md): an LLM read of one of
 *  your decks — an assessment and a handful of swaps with reasons. It is
 *  advice, never a generated deck: every swap is applied by you, one at a
 *  time, into the deck you have open, and nothing is saved until you save.
 *  Each `in` was validated against the card index, your colour identity, the
 *  deck and the engine before it got here; what failed says so in the
 *  warnings. */
export function StrengthenSheet({
  deckId,
  bracket,
  onApply,
  applied,
  onClose,
}: {
  deckId: string;
  /** The deck's current bracket, so the pass keeps it there unless you ask otherwise. */
  bracket?: number;
  /** Apply one swap to the open deck: `out` goes, `in` comes in. */
  onApply: (out: string, into: string) => void;
  /** Swaps already applied this session, by the card going out. */
  applied: Set<string>;
  onClose: () => void;
}) {
  const [report, setReport] = useState<Strengthen | null | undefined>(undefined); // undefined = looking
  const [goal, setGoal] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // What this costs, said before it runs (docs/credits.md); the server is the
  // one source of the number.
  const [costUsd, setCostUsd] = useState<number | null>(null);
  const [cards, setCards] = useState<Map<string, Card>>(new Map());
  const ensure = useCallback(
    async (name: string) => {
      if (cards.has(name)) return;
      try {
        const c = await getCardByName(name);
        setCards((m) => new Map(m).set(name, c));
      } catch {
        /* a card the index can't resolve simply doesn't peek */
      }
    },
    [cards],
  );
  const { peek, bind, close: closePeek } = usePeek(ensure);
  useEffect(() => {
    getMe().then((m) => setCostUsd(m ? (m.credits?.estimates_usd.strengthen ?? null) : null)).catch(() => {});
  }, []);
  useEffect(() => {
    setReport(undefined);
    setError(null);
    getStrengthen(deckId).then(setReport).catch((e) => { setReport(null); setError(friendly(e)); });
  }, [deckId]);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  const ask = async () => {
    setBusy(true);
    setError(null);
    try {
      setReport(await requestStrengthen(deckId, goal, bracket));
    } catch (e) {
      setError(friendly(e));
    } finally {
      setBusy(false);
    }
  };
  const name = (card: string) => (
    <span className="strengthen-card" {...bind({ name: card })}>
      {card}
    </span>
  );
  return (
    <div className="sheet-backdrop" onClick={onClose}>
      <div className="sheet review-sheet" onClick={(e) => e.stopPropagation()} role="dialog" aria-label="Make this deck stronger">
        <div className="sheet-grip" />
        <div className="sheet-title">
          <span className="sheet-name">Make this deck stronger</span>
          {report && <span className="muted">{report.model}{report.usd ? ` · $${report.usd.toFixed(2)}` : ""}</span>}
        </div>
        <div className="review-body">
          {report === undefined && !error && <p className="muted">Looking for a report…</p>}
          {report === null && !busy && (
            <div className="review-offer">
              <p>
                An AI deckbuilder reads your list and proposes a few concrete swaps — one card out, one card in, and
                why — that you apply here, card by card. It never rewrites your deck{bracket ? ` and stays at bracket ${bracket}` : ""}.
              </p>
              <input
                className="strengthen-goal"
                value={goal}
                onChange={(e) => setGoal(e.target.value)}
                placeholder="What do you want from it? (more interaction, faster, …)"
              />
              <button className="primary" onClick={() => void ask()}>
                Make it stronger{costUsd !== null ? ` · ~$${costUsd.toFixed(2)}` : ""}
              </button>
            </div>
          )}
          {busy && <p className="muted">Reading the deck… this takes about a minute.</p>}
          {error && <p className="gen-error">{error}</p>}
          {report && (
            <>
              <p className="review-summary"><ManaText text={report.assessment} /></p>
              {report.goal && <p className="muted">You asked for: {report.goal}</p>}
              {report.swaps.length > 0 && (
                <>
                  {/* The bracket the swaps were filtered at — the one that was asked
                      for, not the model's own reading of the deck. */}
                  <h3>Swaps · bracket {report.bracket}</h3>
                  <ol className="review-turns strengthen-swaps">
                    {report.swaps.map((s, i) => (
                      <li key={i}>
                        <div className="strengthen-swap-head">
                          <span className="strengthen-out">− {name(s.out)}</span>
                          <span className="strengthen-in">+ {name(s.in)}</span>
                          <button
                            className={applied.has(s.out) ? "link" : ""}
                            disabled={applied.has(s.out)}
                            onClick={() => onApply(s.out, s.in)}
                          >
                            {applied.has(s.out) ? "Applied" : "Apply"}
                          </button>
                        </div>
                        <div className="review-why"><ManaText text={s.why} /></div>
                      </li>
                    ))}
                  </ol>
                  <p className="muted strengthen-note">Applying changes the deck you have open; it is saved when you save.</p>
                </>
              )}
              {report.keep.length > 0 && (
                <>
                  <h3>Keep these</h3>
                  <p className="strengthen-keep">{report.keep.map((k, i) => <span key={k}>{i ? ", " : ""}{name(k)}</span>)}</p>
                </>
              )}
              {report.warnings.length > 0 && (
                <>
                  <h3>Notes</h3>
                  <ul className="review-patterns">
                    {report.warnings.map((w, i) => (
                      <li key={i}><ManaText text={w} /></li>
                    ))}
                  </ul>
                </>
              )}
            </>
          )}
        </div>
        <button className="sheet-close" onClick={onClose}>Close</button>
      </div>
      {peek && <CardPeek peek={peek} info={cards.get(peek.card.name)} onGone={closePeek} />}
    </div>
  );
}

/** The server's reason in plain words: the plan gate, a budget, a pass already running. */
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
