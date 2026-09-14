import { useMemo } from "react";
import { CardImage } from "./CardImage";
import type { BoardCard, BoardPlayer, GameEvent } from "./types";

// Board card images: we only have names from the bridge, so map name -> image
// via the card cache the game view maintains (fetched lazily as names appear).
type ImageLookup = (name: string) => string | undefined;

function CardRow({ cards, images, small }: { cards: BoardCard[]; images: ImageLookup; small?: boolean }) {
  if (!cards.length) return <div className="zone-empty">—</div>;
  return (
    <div className="card-row">
      {cards.map((c, i) => (
        <div key={c.id ?? `${c.name}-${i}`} className={`bcard ${c.tapped ? "tapped" : ""}`}>
          <CardImage src={images(c.name)} name={c.name} size={small ? "small" : "normal"} />
          {(c.power || c.toughness) && <span className="pt">{c.power}/{c.toughness}</span>}
        </div>
      ))}
    </div>
  );
}

function PlayerStrip({ p, images, opponent }: { p: BoardPlayer; images: ImageLookup; opponent?: boolean }) {
  return (
    <div className={`player-strip ${p.is_active ? "active" : ""}`}>
      <div className="player-info">
        <span className="pname">{p.name}{p.is_you ? " (you)" : ""}</span>
        <span className="life">♥ {p.life}</span>
        <span className="counts">
          {p.hand_size ?? p.hand?.length ?? 0} in hand · {p.library_size ?? 0} in library
        </span>
        {p.is_active && <span className="turn-badge">active turn</span>}
      </div>
      <div className="battlefield">
        <CardRow cards={p.battlefield ?? []} images={images} />
      </div>
      {opponent ? null : (
        <div className="hand">
          <div className="zone-label">Your hand</div>
          <CardRow cards={p.hand ?? []} images={images} small />
        </div>
      )}
    </div>
  );
}

/** Latest board.state from the event stream, rendered as a table. */
export function Board({ events, images }: { events: GameEvent[]; images: ImageLookup }) {
  const board = useMemo(() => {
    for (let i = events.length - 1; i >= 0; i--) {
      if (events[i].type === "board.state") return events[i].data.board as BoardPlayer[];
    }
    return null;
  }, [events]);

  if (!board) return <div className="board-waiting">Waiting for the board…</div>;

  const you = board.find((p) => p.is_you);
  const opponents = board.filter((p) => !p.is_you);

  return (
    <div className="board">
      <div className="opponents">
        {opponents.map((p) => (
          <PlayerStrip key={p.name} p={p} images={images} opponent />
        ))}
      </div>
      {you && <PlayerStrip p={you} images={images} />}
    </div>
  );
}
