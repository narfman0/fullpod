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

export interface Handlers {
  onTap: (card: BoardCard) => void;
  onHold: (card: BoardCard) => void;
}

/** What the table is showing: the whole ring, or one player's board up close. */
export type Focus = { player: string } | null;

type Size = "mini" | "small" | "normal";

export function BoardCardView({
  card,
  images,
  size = "normal",
  marks,
  handlers,
}: {
  card: BoardCard;
  images: ImageLookup;
  size?: Size;
  marks: CardMarks;
  handlers: Handlers;
}) {
  const id = card.id ?? "";
  const actionable = marks.actionable.has(id);
  const press = useLongPress(actionable ? () => handlers.onTap(card) : undefined, () => handlers.onHold(card));
  const cls = [
    "bcard",
    `bcard-${size}`,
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
    <div className={cls} data-id={id} {...press} style={{ touchAction: "pan-x pan-y" }}>
      <CardImage src={images(card.name)} name={card.name} size={size === "normal" ? "normal" : "small"} />
      {size !== "mini" && (card.power || card.toughness) && <span className="pt">{card.power}/{card.toughness}</span>}
      {size !== "mini" && card.loyalty !== undefined && <span className="pt">{card.loyalty}</span>}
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
  size,
  marks,
  handlers,
  limit,
}: {
  cards: BoardCard[];
  images: ImageLookup;
  size: Size;
  marks: CardMarks;
  handlers: Handlers;
  limit?: number;
}) {
  if (!cards.length) return <div className="zone-empty">—</div>;
  // Keep any card the pending decision refers to visible even past the limit.
  const shown = limit && cards.length > limit ? [...cards.filter((c) => marks.actionable.has(c.id ?? "")), ...cards.filter((c) => !marks.actionable.has(c.id ?? ""))].slice(0, limit) : cards;
  return (
    <div className={`card-row card-row-${size}`}>
      {shown.map((c, i) => (
        <BoardCardView key={c.id ?? `${c.name}-${i}`} card={c} images={images} size={size} marks={marks} handlers={handlers} />
      ))}
      {shown.length < cards.length && <div className="more-cards">+{cards.length - shown.length}</div>}
    </div>
  );
}

function commanderNames(p: BoardPlayer): string[] {
  return (p.commanders ?? []).map((c) => (typeof c === "string" ? c : c.name)).filter(Boolean);
}

function SeatHeader({
  p,
  targetable,
  onTargetPlayer,
  onFocus,
  focused,
}: {
  p: BoardPlayer;
  targetable: boolean;
  onTargetPlayer: (name: string) => void;
  onFocus?: () => void;
  focused?: boolean;
}) {
  const cmd = commanderNames(p);
  return (
    <div className="seat-head" onClick={targetable ? () => onTargetPlayer(p.name) : onFocus}>
      <div className="seat-line">
        <span className="pname">{p.name}{p.is_you ? " (you)" : ""}</span>
        <span className="life">♥ {p.life}</span>
        {p.is_active && <span className="turn-badge">turn</span>}
        {targetable && <span className="turn-badge target-badge">tap to target</span>}
      </div>
      <div className="counts">
        {cmd.length > 0 && <span className="cmdr" title={cmd.join(", ")}>★ {cmd[0]}{cmd.length > 1 ? ` +${cmd.length - 1}` : ""} · </span>}
        {p.hand_size ?? p.hand?.length ?? 0} hand · {p.library_size ?? 0} library · {p.graveyard?.length ?? 0} gy
      </div>
      {onFocus && !focused && !targetable && <span className="seat-zoom" aria-hidden>⤢</span>}
    </div>
  );
}

/** Compact seat in the ring: header + miniature battlefield. */
function SeatTile({
  p,
  images,
  marks,
  handlers,
  targetable,
  onTargetPlayer,
  onFocus,
}: {
  p: BoardPlayer;
  images: ImageLookup;
  marks: CardMarks;
  handlers: Handlers;
  targetable: boolean;
  onTargetPlayer: (name: string) => void;
  onFocus: () => void;
}) {
  return (
    <div className={`seat ${p.is_active ? "active" : ""} ${targetable ? "targetable" : ""}`}>
      <SeatHeader p={p} targetable={targetable} onTargetPlayer={onTargetPlayer} onFocus={onFocus} />
      <div className="seat-mini" onClick={(e) => e.currentTarget === e.target && onFocus()}>
        <CardRow cards={p.battlefield ?? []} images={images} size="mini" marks={marks} handlers={handlers} limit={12} />
      </div>
    </div>
  );
}

/** One player's board up close: battlefield at full size, graveyard/exile below. */
function FocusBoard({
  p,
  images,
  marks,
  handlers,
  targetable,
  onTargetPlayer,
  onBack,
}: {
  p: BoardPlayer;
  images: ImageLookup;
  marks: CardMarks;
  handlers: Handlers;
  targetable: boolean;
  onTargetPlayer: (name: string) => void;
  onBack: () => void;
}) {
  return (
    <div className={`focus-board ${p.is_active ? "active" : ""} ${targetable ? "targetable" : ""}`}>
      <div className="focus-top">
        <button className="link" onClick={onBack}>← Table</button>
        <SeatHeader p={p} targetable={targetable} onTargetPlayer={onTargetPlayer} focused />
      </div>
      <div className="zone-label">Battlefield</div>
      <CardRow cards={p.battlefield ?? []} images={images} size="normal" marks={marks} handlers={handlers} />
      {p.graveyard && p.graveyard.length > 0 && (
        <>
          <div className="zone-label">Graveyard ({p.graveyard.length})</div>
          <CardRow cards={p.graveyard} images={images} size="small" marks={marks} handlers={handlers} />
        </>
      )}
      {p.exile && p.exile.length > 0 && (
        <>
          <div className="zone-label">Exile ({p.exile.length})</div>
          <CardRow cards={p.exile} images={images} size="small" marks={marks} handlers={handlers} />
        </>
      )}
    </div>
  );
}

export function latestBoard(events: GameEvent[], seat?: string | null): BoardPlayer[] | null {
  // Prefer the latest board seen from our own seat (it carries our hand);
  // fall back to any seat's (hands stripped) so a table renders before our
  // first priority stop.
  let any: BoardPlayer[] | null = null;
  for (let i = events.length - 1; i >= 0; i--) {
    const e = events[i];
    if (e.type !== "board.state") continue;
    if (seat === undefined || e.seat === seat || (e.seat === undefined && seat === "You")) return e.data.board as BoardPlayer[];
    if (any === null) any = e.data.board as BoardPlayer[];
  }
  return any;
}

/**
 * The table: opponents in a ring across the top, your battlefield below,
 * (your hand is docked separately by GameView). Tap a seat to focus it.
 */
export function Table({
  board,
  images,
  marks = NO_MARKS,
  handlers,
  targetablePlayers = new Set<string>(),
  onTargetPlayer = () => {},
  focus,
  setFocus,
}: {
  board: BoardPlayer[] | null;
  images: ImageLookup;
  marks?: CardMarks;
  handlers: Handlers;
  targetablePlayers?: Set<string>;
  onTargetPlayer?: (name: string) => void;
  focus: Focus;
  setFocus: (f: Focus) => void;
}) {
  const you = useMemo(() => board?.find((p) => p.is_you) ?? null, [board]);
  const opponents = useMemo(() => board?.filter((p) => !p.is_you) ?? [], [board]);

  if (!board) return <div className="board-waiting">Waiting for the board…</div>;

  const focused = focus ? board.find((p) => p.name === focus.player) : undefined;
  if (focus && focused) {
    return (
      <div className="table-focus">
        <div className="seat-rail">
          {board
            .filter((p) => p.name !== focused.name)
            .map((p) => (
              <button key={p.name} className={`rail-seat ${p.is_active ? "active" : ""}`} onClick={() => setFocus({ player: p.name })}>
                {p.is_you ? "You" : p.name} <span className="life">♥ {p.life}</span>
              </button>
            ))}
        </div>
        <FocusBoard
          p={focused}
          images={images}
          marks={marks}
          handlers={handlers}
          targetable={targetablePlayers.has(focused.name)}
          onTargetPlayer={onTargetPlayer}
          onBack={() => setFocus(null)}
        />
      </div>
    );
  }

  return (
    <div className="table-ring">
      <div className={`ring ring-${Math.min(opponents.length, 4)}`}>
        {opponents.map((p) => (
          <SeatTile
            key={p.name}
            p={p}
            images={images}
            marks={marks}
            handlers={handlers}
            targetable={targetablePlayers.has(p.name)}
            onTargetPlayer={onTargetPlayer}
            onFocus={() => setFocus({ player: p.name })}
          />
        ))}
      </div>
      {you && (
        <div className={`my-board ${you.is_active ? "active" : ""} ${targetablePlayers.has(you.name) ? "targetable" : ""}`}>
          <SeatHeader
            p={you}
            targetable={targetablePlayers.has(you.name)}
            onTargetPlayer={onTargetPlayer}
            onFocus={() => setFocus({ player: you.name })}
          />
          <CardRow cards={you.battlefield ?? []} images={images} size="normal" marks={marks} handlers={handlers} />
        </div>
      )}
    </div>
  );
}

/** Your hand: always docked at the bottom, horizontally scrollable. */
export function HandDock({
  you,
  images,
  marks,
  handlers,
}: {
  you: BoardPlayer | null;
  images: ImageLookup;
  marks: CardMarks;
  handlers: Handlers;
}) {
  const hand = you?.hand ?? [];
  return (
    <div className="hand-dock">
      <div className="zone-label">Your hand · {hand.length}</div>
      {hand.length ? (
        <div className="hand-row">
          {hand.map((c, i) => (
            <BoardCardView key={c.id ?? `${c.name}-${i}`} card={c} images={images} size="small" marks={marks} handlers={handlers} />
          ))}
        </div>
      ) : (
        <div className="zone-empty">—</div>
      )}
    </div>
  );
}
