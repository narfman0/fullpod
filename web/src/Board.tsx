import { useMemo } from "react";
import { CardImage } from "./CardImage";
import type { BoardCard, BoardPlayer, GameEvent } from "./types";
import { useLongPress } from "./useLongPress";

// Board card images: we only have names from the bridge, so map name -> image
// via the card cache the game view maintains (fetched lazily as names appear).
export type ImageLookup = (name: string) => string | undefined;

/** Per-card visual state derived from the pending decision (never from rules). */
export interface CardMarks {
  /** ids the pending decision lets you tap right now */
  actionable: Set<string>;
  /** ids currently selected in a multi-select (attackers / a blocker awaiting its attacker) */
  selected: Set<string>;
  /** ids that are attacking / declared attacking */
  attacking: Set<string>;
  /** blocker id -> attacker id it's assigned to */
  blocks: Map<string, string>;
}

export const NO_MARKS: CardMarks = { actionable: new Set(), selected: new Set(), attacking: new Set(), blocks: new Map() };

interface Handlers {
  onTap: (card: BoardCard) => void;
  onHold: (card: BoardCard) => void;
}

function BoardCardView({
  card,
  images,
  small,
  marks,
  handlers,
}: {
  card: BoardCard;
  images: ImageLookup;
  small?: boolean;
  marks: CardMarks;
  handlers: Handlers;
}) {
  const id = card.id ?? "";
  const actionable = marks.actionable.has(id);
  const press = useLongPress(actionable ? () => handlers.onTap(card) : undefined, () => handlers.onHold(card));
  const cls = [
    "bcard",
    card.tapped ? "tapped" : "",
    actionable ? "actionable" : "",
    marks.selected.has(id) ? "selected" : "",
    marks.attacking.has(id) ? "attacking" : "",
    marks.blocks.has(id) ? "blocking" : "",
    card.summoning_sick ? "sick" : "",
  ]
    .filter(Boolean)
    .join(" ");
  const counters = card.counters ? Object.entries(card.counters) : [];
  return (
    <div className={cls} data-id={id} {...press} style={{ touchAction: "pan-y" }}>
      <CardImage src={images(card.name)} name={card.name} size={small ? "small" : "normal"} />
      {(card.power || card.toughness) && <span className="pt">{card.power}/{card.toughness}</span>}
      {card.loyalty !== undefined && <span className="pt">{card.loyalty}</span>}
      {counters.length > 0 && (
        <span className="ctr" title={counters.map(([k, v]) => `${v} ${k}`).join(", ")}>
          {counters.reduce((s, [, v]) => s + v, 0)}
        </span>
      )}
      {marks.blocks.has(id) && <span className="blk-badge">⛨</span>}
      {marks.attacking.has(id) && <span className="atk-badge">⚔</span>}
    </div>
  );
}

function CardRow({
  cards,
  images,
  small,
  marks,
  handlers,
}: {
  cards: BoardCard[];
  images: ImageLookup;
  small?: boolean;
  marks: CardMarks;
  handlers: Handlers;
}) {
  if (!cards.length) return <div className="zone-empty">—</div>;
  return (
    <div className="card-row">
      {cards.map((c, i) => (
        <BoardCardView key={c.id ?? `${c.name}-${i}`} card={c} images={images} small={small} marks={marks} handlers={handlers} />
      ))}
    </div>
  );
}

function PlayerStrip({
  p,
  images,
  opponent,
  marks,
  handlers,
  targetable,
  onTargetPlayer,
}: {
  p: BoardPlayer;
  images: ImageLookup;
  opponent?: boolean;
  marks: CardMarks;
  handlers: Handlers;
  targetable: boolean;
  onTargetPlayer: (name: string) => void;
}) {
  return (
    <div className={`player-strip ${p.is_active ? "active" : ""} ${targetable ? "targetable" : ""}`}>
      <div className="player-info" onClick={targetable ? () => onTargetPlayer(p.name) : undefined}>
        <span className="pname">{p.name}{p.is_you ? " (you)" : ""}</span>
        <span className="life">♥ {p.life}</span>
        <span className="counts">
          {p.hand_size ?? p.hand?.length ?? 0} in hand · {p.library_size ?? 0} in library
        </span>
        {p.is_active && <span className="turn-badge">active turn</span>}
        {targetable && <span className="turn-badge target-badge">tap to target</span>}
      </div>
      <div className="battlefield">
        <CardRow cards={p.battlefield ?? []} images={images} marks={marks} handlers={handlers} />
      </div>
      {opponent ? null : (
        <div className="hand">
          <div className="zone-label">Your hand</div>
          <CardRow cards={p.hand ?? []} images={images} marks={marks} handlers={handlers} small />
        </div>
      )}
    </div>
  );
}

export function latestBoard(events: GameEvent[]): BoardPlayer[] | null {
  for (let i = events.length - 1; i >= 0; i--) {
    if (events[i].type === "board.state") return events[i].data.board as BoardPlayer[];
  }
  return null;
}

/** Latest board.state from the event stream, rendered as a table you can act on. */
export function Board({
  events,
  images,
  marks = NO_MARKS,
  handlers,
  targetablePlayers = new Set<string>(),
  onTargetPlayer = () => {},
}: {
  events: GameEvent[];
  images: ImageLookup;
  marks?: CardMarks;
  handlers: Handlers;
  targetablePlayers?: Set<string>;
  onTargetPlayer?: (name: string) => void;
}) {
  const board = useMemo(() => latestBoard(events), [events]);

  if (!board) return <div className="board-waiting">Waiting for the board…</div>;

  const you = board.find((p) => p.is_you);
  const opponents = board.filter((p) => !p.is_you);

  return (
    <div className="board">
      <div className="opponents">
        {opponents.map((p) => (
          <PlayerStrip
            key={p.name}
            p={p}
            images={images}
            opponent
            marks={marks}
            handlers={handlers}
            targetable={targetablePlayers.has(p.name)}
            onTargetPlayer={onTargetPlayer}
          />
        ))}
      </div>
      {you && (
        <PlayerStrip
          p={you}
          images={images}
          marks={marks}
          handlers={handlers}
          targetable={targetablePlayers.has(you.name)}
          onTargetPlayer={onTargetPlayer}
        />
      )}
    </div>
  );
}
