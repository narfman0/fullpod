// Cards the engine is showing outside the zones: revealed piles (a tutor's
// find, a revealed hand, Fact or Fiction's five — public to everyone) and
// the piles this seat looked at (Sensei's Divining Top, a "look at the top
// five" that found nothing). Each is named by the engine. A revealed pile
// lasts as long as the engine keeps it; a looked-at pile stays on this
// seat's boards until its next answer, and the log keeps the names after
// that ("You look at: …"). A tap reads the card (docs/board-ui.md "Revealed
// and looked-at cards").
import { CardImage } from "./CardImage";
import type { BoardCard, RevealedPile } from "./types";

export function RevealTray({
  revealed,
  lookedAt,
  images,
  onInspect,
}: {
  revealed: RevealedPile[];
  lookedAt: RevealedPile[];
  images: (card: BoardCard, owner?: string) => string | undefined;
  onInspect: (card: BoardCard) => void;
}) {
  const piles = [...revealed.map((p) => ({ ...p, kind: "revealed" })), ...lookedAt.map((p) => ({ ...p, kind: "looked-at" }))];
  if (!piles.length) return null;
  return (
    <div className="reveal-tray" aria-label="Revealed cards">
      {piles.map((pile, i) => (
        <div key={`${pile.kind}-${pile.name}-${i}`} className={`reveal-pile reveal-${pile.kind}`}>
          <span className="reveal-name">
            {pile.kind === "looked-at" ? "Looked at: " : "Revealed: "}
            {pile.name}
          </span>
          <span className="reveal-cards">
            {pile.cards.map((c, j) => (
              <button key={c.id ?? `${c.name}-${j}`} className="reveal-card" title={c.name} onClick={() => onInspect(c)}>
                <CardImage src={images(c)} name={c.name} size="small" className="reveal-thumb" />
              </button>
            ))}
          </span>
        </div>
      ))}
    </div>
  );
}
