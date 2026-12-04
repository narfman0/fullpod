import { createContext, type CSSProperties, Fragment, useCallback, useContext, useEffect, useLayoutEffect, useMemo, useReducer, useRef, useState } from "react";
import { foldBoards } from "./boardFold";
import { CardImage } from "./CardImage";
import { badgeCounter, counterList, counterTone, describeCounters, playerCounterLabel } from "./counters";
import { grantedKeywords, KEYWORD_ABBR } from "./keywords";
import { ptChange } from "./pt";
import { ManaText } from "./ManaText";
import { artCrop, matVars } from "./mats";
import { seatKey } from "./seats";
import { type TapSetting, useSettings } from "./settings";
import type { BoardCard, BoardPlayer, CommandObject, CommanderCard, GameEvent, MatChoice } from "./types";
import { type PeekProps, withPeek } from "./CardPeek";
import { useLongPress } from "./useLongPress";
import type { Attack } from "./game/combat";

// Board card images: mostly name -> image via the card cache the game view
// maintains (fetched lazily as names appear); a token/copy has no card-index
// row, so it resolves by signature (name + power/toughness) instead —
// `imageFor` needs the whole card, not just its name (`docs/decks.md "Token art"`).
// `owner` is whose card it is (the controller's name, or `card.owner` when it
// is stolen): a deck's chosen printings/token art apply to that deck's cards only.
export type ImageLookup = (card: BoardCard, owner?: string) => string | undefined;
/** A board's playmat, ready to render: the CSS tokens and `has-art` when the commander art layer is on. */
interface MatLook {
  style?: CSSProperties;
  className: string;
}

/** Optional lookups for board-legibility badges (attachment names, granted
 *  keywords). Cards render fine without them — badges just say less. */
export interface CardLookups {
  /** printed oracle text by name, to derive granted keywords from the delta */
  oracle?: (name: string) => string | undefined;
  /** board card by engine short id (attachments name their host and back) */
  byId?: (id: string) => BoardCard | undefined;
}

/** Per-card visual state derived from the pending decision (never from rules). */
export interface CardMarks {
  /** ids the pending decision lets you tap right now */
  actionable: Set<string>;
  /** ids currently selected in a multi-select (attackers / a blocker awaiting its attacker) */
  selected: Set<string>;
  /** ids that are attacking / declared attacking */
  attacking: Set<string>;
  /** attacker id -> whom it attacks, from the board's combat (docs/board-ui.md
   *  "Attackers name their defender"); the badge says it */
  attacks?: Map<string, Attack>;
  /** blocker id -> attacker id it's assigned to */
  blocks: Map<string, string>;
  /** ids to glow because the user is hovering/holding a log mention */
  highlight: Set<string>;
  /** ids you may tap for floating mana ahead of a cast — offered, never the point of the decision, so no glow */
  mana: Set<string>;
  /** the card whose tap-menu is open (docs/board-ui.md "Several activations on one card") */
  menu: string | null;
  /** ids the pending decision names but can't use: a blocker that can block
   *  no attacker, an attacker the picked blocker can't block (docs/board-ui.md "Blocking") */
  dimmed?: Set<string>;
}

/** The seat whose head lights while one of its attackers' badges is hovered
 *  (`Table` provides it; a card outside a table lights nothing). */
const DefenderLit = createContext<{ lit: string | null; setLit: (seat: string | null) => void }>({ lit: null, setLit: () => {} });

export const NO_MARKS: CardMarks = { actionable: new Set(), selected: new Set(), attacking: new Set(), blocks: new Map(), highlight: new Set(), mana: new Set(), menu: null };

export interface Handlers {
  onTap: (card: BoardCard) => void;
  onHold: (card: BoardCard) => void;
  /** Desktop hover reader (`usePeek().bind`); absent where nothing peeks. */
  peek?: (card: BoardCard) => PeekProps;
  /** Whether a tap on this card opens its menu rather than answering
   *  (docs/board-ui.md "Several activations on one card"): the zone sheet
   *  stays open under the menu, which hangs off the card in it. */
  opensMenu?: (card: BoardCard) => boolean;
}

/** A several-targets prompt picking from one seat's graveyard, exile or hand
 *  (Delve, an escape's exile cost): the engine asks one pick per round, so
 *  the zone sheet stays open across the rounds and carries the count and the
 *  button that ends the question (docs/board-ui.md "Several targets"). */
export interface Continuing {
  /** whose zone, by seat id (`seatKey`) */
  seat: string;
  zone: ZoneKey;
  /** picks so far (the engine's `chosen`) */
  chosen: number;
  /** the engine's "Done" once anything is chosen, "Cancel" before; absent
   *  when the prompt can't be declined */
  finish?: { label: string; onClick: () => void };
}

/** How long a sheet that is answering a several-targets prompt waits, with
 *  no question pending, for the next round before it takes the question as
 *  over: a round trip to the engine, with room to spare. */
const NEXT_ROUND_MS = 1500;

/** Keeps a zone sheet open while the question it answers goes on, and
 *  closes it once that question moves on, so it never hangs over the next
 *  prompt. `opened` is the sheet's identity (null = closed); `ask` is the
 *  several-targets prompt asking from it, if any. Returns what the sheet
 *  calls when a tap answered (or opened a card's menu) and it stayed open. */
function useSheetHold(opened: unknown, close: () => void, ask: Continuing | undefined, requestId: string | undefined): (rounds: boolean) => void {
  // The question the open sheet is attached to — it answered from it, or a
  // several-targets prompt asked from it while open — and whether that is a
  // run of rounds.
  const heldFor = useRef<{ id?: string; rounds: boolean } | null>(null);
  const closeRef = useRef(close);
  closeRef.current = close;
  useEffect(() => {
    heldFor.current = null;
  }, [opened]);
  useEffect(() => {
    if (!opened) return;
    if (ask) {
      heldFor.current = { id: requestId, rounds: true };
      return;
    }
    const held = heldFor.current;
    if (!held || (requestId && requestId === held.id)) return;
    // Between a pick and the next round nothing is pending: give the engine
    // its round trip before reading that as the end of the question.
    if (held.rounds && !requestId) {
      const t = window.setTimeout(() => closeRef.current(), NEXT_ROUND_MS);
      return () => window.clearTimeout(t);
    }
    closeRef.current();
  }, [opened, ask, requestId]);
  return useCallback(
    (rounds: boolean) => {
      heldFor.current = { id: requestId, rounds };
    },
    [requestId],
  );
}

/** How a momentary focus ("peek") was opened, which decides what closes it:
 *  a held arrow key (its keyup, in shortcuts.tsx) or a press-and-hold on the
 *  head (the pointer coming up). Never a resting mouse: the table changes
 *  when you tap or hold, not because the pointer stopped (docs/board-ui.md
 *  "Peek"). */
export type PeekVia = "key" | "hold";
/** What the table is showing: the whole ring, or one player's board up close
 *  — until "← Table" after a tap, or, with `peek`, until its release.
 *  `player` is the seat id (`seatKey`), never the label. */
export type Focus = { player: string; peek?: PeekVia } | null;

type Size = "mini" | "small" | "normal";

export function BoardCardView({
  card,
  owner,
  images,
  size = "normal",
  marks,
  handlers,
  lookups,
  lifted,
}: {
  card: BoardCard;
  /** The controller's name; `card.owner` overrides it for a stolen permanent. */
  owner?: string;
  images: ImageLookup;
  size?: Size;
  marks: CardMarks;
  handlers: Handlers;
  lookups?: CardLookups;
  /** Held clear of an overlapping fan (the hand only): the card rises and
   *  paints over its neighbours so it can be read whole. */
  lifted?: boolean;
}) {
  const id = card.id ?? "";
  const { setLit } = useContext(DefenderLit);
  const attack = marks.attacks?.get(id);
  const actionable = marks.actionable.has(id);
  const manaSource = !actionable && marks.mana.has(id);
  const press = withPeek(useLongPress(actionable || manaSource ? () => handlers.onTap(card) : undefined, () => handlers.onHold(card)), handlers.peek?.(card));
  const cls = [
    "bcard",
    `bcard-${size}`,
    card.tapped ? "tapped" : "",
    actionable ? "actionable" : "",
    manaSource ? "mana-source" : "",
    marks.selected.has(id) ? "selected" : "",
    marks.attacking.has(id) ? "attacking" : "",
    marks.blocks.has(id) ? "blocking" : "",
    marks.highlight.has(id) ? "highlight" : "",
    marks.menu === id ? "menu-open" : "",
    marks.dimmed?.has(id) ? "dimmed" : "",
    card.summoning_sick ? "sick" : "",
    card.phased_out ? "phased" : "",
    lifted ? "lifted" : "",
  ]
    .filter(Boolean)
    .join(" ");
  const badge = badgeCounter(card.counters);
  // A number that isn't the printed one is coloured (and underlined, for a
  // reader who can't tell the colours apart); the sheet says what it was.
  const pt = ptChange(card);
  // Board legibility: granted keywords (from the rules delta the engine
  // flags as `modified`), attachments, and stolen permanents — hold the card
  // for the full story in the sheet, badges are the at-a-glance version.
  const granted = grantedKeywords(card, lookups?.oracle?.(card.name));
  const nameOf = (aid: string) => lookups?.byId?.(aid)?.name ?? "another card";
  return (
    <div className={cls} data-id={id} {...press} style={{ touchAction: "pan-x pan-y" }}>
      <CardImage src={images(card, card.owner ?? owner)} name={card.name} size={size === "normal" ? "normal" : "small"} />
      {size !== "mini" && (card.power || card.toughness) && (
        <span className={pt ? `pt pt-${pt.tone}` : "pt"} title={pt ? `Printed ${pt.printed}` : undefined}>
          {card.power}/{card.toughness}
        </span>
      )}
      {size !== "mini" && card.loyalty !== undefined && <span className="pt">{card.loyalty}</span>}
      {size !== "mini" && card.damage !== undefined && card.damage > 0 && (
        <span className="dmg" title={`${card.damage} damage marked this turn`}>−{card.damage}</span>
      )}
      {badge && (
        <span className={`ctr ctr-${badge.tone}`} title={`${describeCounters(card.counters)} counters`}>
          {badge.n}
          {badge.more && <i className="ctr-more">+</i>}
        </span>
      )}
      <span className="badges">
        {card.owner && <i className="own-badge" title={`Owned by ${card.owner}`}>⇄</i>}
        {card.controller && <i className="own-badge" title={`${card.controller}'s — attached to your permanent`}>⇄</i>}
        {card.attached_to_player && <i className="att-badge" title={`Attached to ${card.attached_to_player}`}>↷</i>}
        {card.phased_out && <i className="kw-badge" title="Phased out — absent until its controller's next untap">PHASED</i>}
        {card.x !== undefined && <i className="kw-badge" title={`Cast with X = ${card.x}`}>X={card.x}</i>}
        {card.attachments && card.attachments.length > 0 && (
          <i className="att-badge" title={`Attached: ${card.attachments.map(nameOf).join(", ")}`}>
            🔗{card.attachments.length}
          </i>
        )}
        {card.attached_to && <i className="att-badge" title={`Attached to ${nameOf(card.attached_to)}`}>↷</i>}
        {granted.slice(0, 3).map((k) => (
          <i key={k} className="kw-badge" title={`Granted: ${granted.join(", ")}`}>
            {KEYWORD_ABBR[k] ?? k}
          </i>
        ))}
      </span>
      {marks.blocks.has(id) && <span className="blk-badge">⛨</span>}
      {marks.attacking.has(id) && (
        <span
          className="atk-badge"
          title={attack?.label ? `Attacking ${attack.label}` : undefined}
          onMouseEnter={attack?.seat ? () => setLit(attack.seat ?? null) : undefined}
          onMouseLeave={attack?.seat ? () => setLit(null) : undefined}
        >
          ⚔{attack?.label ? <span className="atk-to"> → {attack.label}</span> : null}
        </span>
      )}
    </div>
  );
}

/** A row cut to `limit` cards keeps any card the pending decision refers to
 *  visible past the cut (they move to the front); uncut, the order is as given. */
function cutRow(cards: BoardCard[], marks: CardMarks, limit: number | undefined): BoardCard[] {
  if (limit === undefined || cards.length <= limit) return cards;
  return hotFirst(cards, marks).slice(0, limit);
}

function hotFirst(cards: BoardCard[], marks: CardMarks): BoardCard[] {
  const hot = (c: BoardCard) => marks.actionable.has(c.id ?? "");
  return [...cards.filter(hot), ...cards.filter((c) => !hot(c))];
}

/** Every mark that changes a card's face (glow, badge) or its tap gate,
 *  as one string — two cards only stack when this, and `pileSignature`
 *  below, both match, so a pile is never a lie about what's underneath it. */
function markSignature(card: BoardCard, marks: CardMarks): string {
  const id = card.id ?? "";
  const actionable = marks.actionable.has(id);
  const manaSource = !actionable && marks.mana.has(id);
  return [actionable, manaSource, marks.selected.has(id), marks.attacking.has(id), marks.blocks.has(id), marks.highlight.has(id), marks.menu === id, !!marks.dimmed?.has(id)]
    .map((b) => (b ? "1" : "0"))
    .join("") + (marks.attacks?.get(id)?.label ?? "");
}

/** A permanent's full rendered state — name, tapped, counters, P/T, current
 *  rules (granted keywords ride on these) — or `null` when it can never
 *  stack: an attachment, or a host wearing one (`.host-group` already
 *  groups those, and a pile can't peek an aura out from behind itself).
 *  `rules` is there only when the server kept it (#78: a card that is its
 *  printed self comes without), so identical plain cards still share an
 *  empty text, and `modified` keeps a changed one out of their pile. */
export function pileSignature(card: BoardCard): string | null {
  if (!card.id || card.attached_to || (card.attachments && card.attachments.length)) return null;
  return JSON.stringify([
    card.name,
    !!card.tapped,
    !!card.token,
    !!card.summoning_sick,
    !!card.modified,
    !!card.face_down,
    !!card.phased_out,
    card.damage ?? 0,
    card.x ?? "",
    card.owner ?? "",
    card.controller ?? "",
    card.power ?? "",
    card.toughness ?? "",
    card.loyalty ?? "",
    card.counters ? Object.entries(card.counters).sort() : [],
    (card.rules ?? []).join("\n"),
  ]);
}

interface RowItem {
  key: string;
  cards: BoardCard[];
}

/** Bucket cards that render pixel-identically together (`docs/board-ui.md`
 *  "Battlefield stacking"): same `pileSignature` *and* the same
 *  `markSignature`, so a bucket a decision differentiates (some legal
 *  blockers, some not) splits back into its own buckets on its own —
 *  nothing here decides that explicitly, size-1 buckets just render as a
 *  single card instead of a pile. */
function bucketPiles(cards: BoardCard[], marks: CardMarks): RowItem[] {
  const buckets = new Map<string, BoardCard[]>();
  const order: string[] = [];
  cards.forEach((c, i) => {
    const sig = pileSignature(c);
    const key = sig === null ? `solo:${i}` : `${sig}‖${markSignature(c, marks)}`;
    if (!buckets.has(key)) {
      buckets.set(key, []);
      order.push(key);
    }
    buckets.get(key)!.push(c);
  });
  return order.map((key) => ({ key, cards: buckets.get(key)! }));
}

/** Ten identical tokens (or basics) as one card: the first's face, dimmed
 *  by nothing (unlike a closed-zone pile, this is still live), a count
 *  badge, and exactly one tap meaning at a time — never both, so there's no
 *  ambiguity between "act" and "browse":
 *  - every member shares one mark (all equally valid mana sources, say):
 *    the pile glows and a tap acts, sending one member the same way a
 *    single card's tap would (`handlers.onTap`) — it peels off as its own
 *    state changes and the count drops.
 *  - no member carries a mark: the pile doesn't glow, and a tap only
 *    expands it in place into its members (`BoardCardView`s, one each,
 *    full fidelity) — nothing is sent anywhere.
 *
 *  In the hand's fan that meaning is the *lifted* slot's; a covered pile's
 *  tap only lifts it first (`HandDock`). */
function PileView({
  cards,
  owner,
  images,
  size,
  marks,
  handlers,
  lookups,
  expanded,
  onToggle,
  lifted,
}: {
  cards: BoardCard[];
  owner?: string;
  images: ImageLookup;
  size: Size;
  marks: CardMarks;
  handlers: Handlers;
  lookups?: CardLookups;
  expanded: boolean;
  onToggle: () => void;
  /** Held clear of an overlapping fan (the hand only), as for a single card. */
  lifted?: boolean;
}) {
  const rep = cards[0];
  const id = rep.id ?? "";
  const actionable = marks.actionable.has(id);
  const manaSource = !actionable && marks.mana.has(id);
  const live = actionable || manaSource;
  const press = withPeek(useLongPress(() => (live ? handlers.onTap(rep) : onToggle()), () => handlers.onHold(rep)), handlers.peek?.(rep));
  const badge = badgeCounter(rep.counters);
  return (
    <button
      type="button"
      className={["bcard", `bcard-${size}`, "pile", rep.tapped ? "tapped" : "", actionable ? "actionable" : "", manaSource ? "mana-source" : "", lifted ? "lifted" : ""].filter(Boolean).join(" ")}
      {...press}
      style={{ touchAction: "pan-x pan-y" }}
      title={`${cards.length} × ${rep.name}${expanded ? " (tap to collapse)" : live ? "" : " (tap to expand)"}`}
      aria-label={`${cards.length} of ${rep.name}`}
      aria-expanded={live ? undefined : expanded}
    >
      <CardImage src={images(rep, rep.owner ?? owner)} name={rep.name} size={size === "normal" ? "normal" : "small"} />
      {badge && (
        <span className={`ctr ctr-${badge.tone}`} title={`${describeCounters(rep.counters)} counters`}>
          {badge.n}
          {badge.more && <i className="ctr-more">+</i>}
        </span>
      )}
      <span className="pile-n">×{cards.length}</span>
    </button>
  );
}

function CardRow({
  cards,
  owner,
  images,
  size,
  marks,
  handlers,
  lookups,
  limit,
  tucked,
  moreAnchor,
  group,
}: {
  cards: BoardCard[];
  /** The controller of every card in the row. */
  owner?: string;
  images: ImageLookup;
  size: Size;
  marks: CardMarks;
  handlers: Handlers;
  lookups?: CardLookups;
  limit?: number;
  /** Attachments by host id: rendered tucked behind the host, not loose. */
  tucked?: Map<string, BoardCard[]>;
  /** `data-more` on the "+N" marker: the motion anchor for a card cut by it. */
  moreAnchor?: string;
  /** Stack cards that render identically into a counted pile (battlefield
   *  rows only — a hand, a zone viewer or a mini ring tile shows every
   *  card as itself). */
  group?: boolean;
}) {
  // Which piles are manually expanded, by their (state-derived) key — a
  // browsing convenience local to this row, not a preference: a pile's key
  // changes the moment its members stop matching (a tap, a counter), so
  // there is nothing worth persisting past that.
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  if (!cards.length) return <div className="zone-empty">—</div>;
  const shown = cutRow(cards, marks, limit);
  const items = group ? bucketPiles(shown, marks) : shown.map((c, i) => ({ key: c.id ?? `${c.name}-${i}`, cards: [c] }));
  return (
    <div className={`card-row card-row-${size}`}>
      {items.map((item) => {
        if (item.cards.length > 1 && !expanded.has(item.key)) {
          return (
            <PileView
              key={item.key}
              cards={item.cards}
              owner={owner}
              images={images}
              size={size}
              marks={marks}
              handlers={handlers}
              lookups={lookups}
              expanded={false}
              onToggle={() => setExpanded((s) => new Set(s).add(item.key))}
            />
          );
        }
        const members = item.cards;
        const wasPile = members.length > 1; // expanded, since the collapsed branch already returned above
        return (
          <Fragment key={item.key}>
            {members.map((c, i) => {
              const under = (c.id && tucked?.get(c.id)) || [];
              const key = c.id ?? `${c.name}-${i}`;
              const host = <BoardCardView key={key} card={c} owner={owner} images={images} size={size} marks={marks} handlers={handlers} lookups={lookups} />;
              if (!under.length) return host;
              // An Aura or Equipment sits behind its host with its top peeking out —
              // still its own tap target (equip, sacrifice) — so the row reads as
              // "this creature, wearing these" instead of two unrelated cards.
              return (
                <div key={key} className="host-group">
                  <div className="tucked">
                    {under.map((a) => (
                      <BoardCardView key={a.id} card={a} owner={owner} images={images} size={size} marks={marks} handlers={handlers} lookups={lookups} />
                    ))}
                  </div>
                  {host}
                </div>
              );
            })}
            {wasPile && (
              <button
                type="button"
                className="pile-collapse"
                onClick={() =>
                  setExpanded((s) => {
                    const next = new Set(s);
                    next.delete(item.key);
                    return next;
                  })
                }
                title="Collapse back into a pile"
              >
                −
              </button>
            )}
          </Fragment>
        );
      })}
      {shown.length < cards.length && (
        <div className="more-cards" data-more={moreAnchor}>
          +{cards.length - shown.length}
        </div>
      )}
    </div>
  );
}

// ---- battlefield layout: rows by type, like a real board ----

/** Row a permanent belongs in, by its current (engine) types: creatures front,
 *  other nonland permanents (artifacts, enchantments, planeswalkers, battles)
 *  in the middle, lands at the back. First matching row wins, so an artifact
 *  creature is a creature. Cards without types (older replays) fall in the
 *  middle, which for a typeless board means one flat row. */
export type BoardRow = "creatures" | "other" | "lands";
export function rowOf(card: BoardCard): BoardRow {
  const t = card.types;
  if (!t?.length) return "other";
  if (t.includes("Creature")) return "creatures";
  if (t.includes("Land")) return "lands";
  return "other";
}
const ROW_ORDER: BoardRow[] = ["creatures", "other", "lands"];

/** Split a battlefield into rows (empty rows dropped) and tuck attachments
 *  behind their host. `mirrored` flips the order for a seat across the table
 *  (their lands nearest them, their creatures nearest you — how paper boards
 *  face each other). Order within a row is the engine's (name-stable), so
 *  cards don't shuffle under a tap when the board updates. */
export function layoutBattlefield(cards: BoardCard[], mirrored: boolean): { rows: BoardCard[][]; tucked: Map<string, BoardCard[]> } {
  const ids = new Set(cards.map((c) => c.id));
  const tucked = new Map<string, BoardCard[]>();
  const loose: BoardCard[] = [];
  for (const c of cards) {
    // Only tuck under a host on this same battlefield; an Aura on an
    // opponent's creature stays loose on its controller's board.
    if (c.attached_to && ids.has(c.attached_to) && c.attached_to !== c.id) {
      const list = tucked.get(c.attached_to) ?? [];
      list.push(c);
      tucked.set(c.attached_to, list);
    } else loose.push(c);
  }
  const byRow = new Map<BoardRow, BoardCard[]>();
  for (const c of loose) {
    const r = rowOf(c);
    byRow.set(r, [...(byRow.get(r) ?? []), c]);
  }
  const order = mirrored ? [...ROW_ORDER].reverse() : ROW_ORDER;
  return { rows: order.map((r) => byRow.get(r) ?? []).filter((r) => r.length), tucked };
}

/** A battlefield laid out in rows. Empty battlefield: the same "—" as a row. */
function Battlefield({
  cards,
  owner,
  mirrored,
  images,
  size,
  marks,
  handlers,
  lookups,
}: {
  cards: BoardCard[];
  owner: string;
  mirrored: boolean;
  images: ImageLookup;
  size: Size;
  marks: CardMarks;
  handlers: Handlers;
  lookups?: CardLookups;
}) {
  const { rows, tucked } = useMemo(() => layoutBattlefield(cards, mirrored), [cards, mirrored]);
  if (!rows.length) return <div className="zone-empty" data-zone={`battlefield:${owner}`}>—</div>;
  return (
    <div className="battlefield" data-zone={`battlefield:${owner}`}>
      {rows.map((row, i) => (
        <CardRow key={`${rowOf(row[0])}-${i}`} cards={row} owner={owner} images={images} size={size} marks={marks} handlers={handlers} lookups={lookups} tucked={tucked} group />
      ))}
    </div>
  );
}

/** Which closed zone a player is looking at. */
/** A zone the full-size `ZoneViewer` can open. The hand is one of them — not
 *  a pile beside a board, but the dock's label (see `HandDock`). */
export type ZoneKey = "graveyard" | "exile" | "hand";
const ZONE_TITLE: Record<ZoneKey, string> = { graveyard: "Graveyard", exile: "Exile", hand: "Hand" };

/**
 * One closed zone as a compact pile: a count you can read at a glance and tap
 * to open. Piles stay in place when empty so the zone has a fixed home.
 *
 * The face is decorative. The engine sorts these zones by card name, not by
 * zone order (`Views.players`), so there is no "top of your
 * graveyard" to show and we must not imply one.
 */
function ZonePile({
  cards,
  zone,
  owner,
  images,
  marks,
  onOpen,
}: {
  cards: BoardCard[];
  zone: ZoneKey;
  owner: string;
  images: ImageLookup;
  marks: CardMarks;
  onOpen: () => void;
}) {
  const n = cards.length;
  // A decision can target a card in a closed zone (reanimate, flashback). Say
  // so on the pile — otherwise the only clue is a bare name in the button row.
  const live = cards.some((c) => marks.actionable.has(c.id ?? ""));
  const names = cards.slice(0, 10).map((c) => c.name).join(", ");
  // Art only, never the text fallback: at pile size a card name behind the
  // count is noise, and text-only mode has to stay legible (it's a bright line).
  const face = n > 0 ? images(cards[0], cards[0].owner ?? owner) : undefined;
  return (
    <button
      type="button"
      data-zone={`${zone}:${owner}`}
      className={`zone-pile ${n ? "" : "is-empty"} ${live ? "live" : ""}`}
      onClick={(e) => {
        e.stopPropagation();
        if (n) onOpen();
      }}
      title={n ? `${owner} · ${ZONE_TITLE[zone]} (${n}): ${names}${n > 10 ? `, +${n - 10} more` : ""}` : `${owner} · ${ZONE_TITLE[zone]}: empty`}
      aria-label={`${owner} ${ZONE_TITLE[zone]}, ${n} cards`}
    >
      {face && <img className="zone-face" src={face} alt="" loading="lazy" />}
      <span className="zone-pile-n">{n}</span>
      <span className="zone-pile-label">{zone === "graveyard" ? "GY" : "EX"}</span>
      {live && <span className="zone-pile-dot" aria-hidden />}
    </button>
  );
}

/** Graveyard + exile piles for one seat, parked at the right of its board. */
function ZoneStrip({
  p,
  images,
  marks,
  handlers,
  onOpen,
}: {
  p: BoardPlayer;
  images: ImageLookup;
  marks: CardMarks;
  handlers: Handlers;
  onOpen: (zone: ZoneKey) => void;
}) {
  return (
    <div className="zone-strip">
      <CommandZone p={p} images={images} marks={marks} handlers={handlers} />
      <ZonePile cards={p.graveyard ?? []} zone="graveyard" owner={p.name} images={images} marks={marks} onOpen={() => onOpen("graveyard")} />
      <ZonePile cards={p.exile ?? []} zone="exile" owner={p.name} images={images} marks={marks} onOpen={() => onOpen("exile")} />
    </div>
  );
}

/** The expanded zone: every card, tappable and holdable like the battlefield. */
function ZoneViewer({
  p,
  zone,
  images,
  marks,
  handlers,
  lookups,
  continuing,
  onAnswered,
  onClose,
}: {
  p: BoardPlayer;
  zone: ZoneKey;
  images: ImageLookup;
  marks: CardMarks;
  handlers: Handlers;
  lookups?: CardLookups;
  /** The several-targets prompt this sheet is answering, when it is. */
  continuing?: Continuing;
  /** A tap answered (or opened a menu) and the sheet stayed open: the owner
   *  closes it once the question moves on (`useSheetHold`). */
  onAnswered: (rounds: boolean) => void;
  onClose: () => void;
}) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  const cards = (zone === "graveyard" ? p.graveyard : zone === "exile" ? p.exile : p.hand) ?? [];
  // Answering a decision from in here closes the viewer — unless the
  // question goes on from the same zone (a several-targets round: the next
  // pick is asked at once), or the tap opened the card's menu, which hangs
  // off the card in here. Holding to read a card never closes it (the sheet
  // stacks on top and you come back to the list).
  const zoneHandlers: Handlers = {
    onTap: (c) => {
      const menu = handlers.opensMenu?.(c) ?? false;
      handlers.onTap(c);
      if (continuing || menu) onAnswered(!!continuing);
      else onClose();
    },
    onHold: handlers.onHold,
    peek: handlers.peek,
  };
  return (
    <div className="sheet-backdrop" onClick={onClose}>
      <div className="sheet zone-sheet" onClick={(e) => e.stopPropagation()} role="dialog" aria-label={`${p.name} ${ZONE_TITLE[zone]}`}>
        <div className="sheet-grip" />
        <div className="zone-sheet-head">
          <span className="sheet-name">
            {p.is_you ? "Your" : `${p.name}'s`} {ZONE_TITLE[zone].toLowerCase()}
          </span>
          <span className="sheet-cost">{cards.length} cards{zone === "hand" ? "" : " · sorted by name"}</span>
        </div>
        {continuing && (
          <div className="zone-sheet-ask">
            <span>{continuing.chosen ? `${continuing.chosen} chosen` : "Tap cards to choose them"}</span>
            {continuing.finish && (
              <button
                className={continuing.chosen ? "primary" : undefined}
                onClick={() => {
                  continuing.finish!.onClick();
                  onClose();
                }}
              >
                {continuing.finish.label}
              </button>
            )}
          </div>
        )}
        <div className="zone-sheet-body">
          <CardRow cards={cards} owner={p.name} images={images} size="small" marks={marks} handlers={zoneHandlers} lookups={lookups} />
        </div>
        <button className="sheet-close" onClick={onClose}>Close</button>
      </div>
    </div>
  );
}

function commanderNames(p: BoardPlayer): string[] {
  return (p.commanders ?? []).map((c) => (typeof c === "string" ? c : c.name)).filter(Boolean);
}

/**
 * Every card the table shows a face for on a seat: hand, battlefield, the
 * command zone, the top of each closed pile, and the top of the library while
 * it is public (Courser of Kruphix). The views fetch card data (Scryfall art)
 * for exactly these names; a name not fetched renders as the bordered text
 * fallback, which is what a missing image looks like.
 */
export function faces(p: BoardPlayer): BoardCard[] {
  return [
    ...commanderCards(p),
    ...(p.hand ?? []),
    ...(p.battlefield ?? []),
    ...(p.graveyard ?? []).slice(0, 1),
    ...(p.exile ?? []).slice(0, 1),
    ...(p.top_card ? [p.top_card] : []),
  ];
}

/** The commanders the engine sent as cards (older records carry names only, and get no slot). */
export function commanderCards(p: BoardPlayer): CommanderCard[] {
  return (p.commanders ?? []).filter((c): c is CommanderCard => typeof c !== "string" && !!c.name);
}

/** One source of commander damage a seat has taken. */
export interface DamageTaken {
  /** the commander's controller */
  from: string;
  commander: string;
  n: number;
}

/**
 * Commander damage *taken* per seat id, inverted from the `damage_dealt`
 * each commander carries: the number a player watches is the one on their
 * own head, because 21 from any single commander ends their game. The
 * engine keys `damage_dealt` by its own username for the victim (the
 * stream's rewrite leaves keys alone), so `seatOfUser` (`seats.ts`) turns
 * that into the seat. Sources are sorted highest first; seats that took
 * none are absent.
 */
export function commanderDamageTaken(board: BoardPlayer[], seatOfUser: Record<string, string> = {}): Map<string, DamageTaken[]> {
  const taken = new Map<string, DamageTaken[]>();
  for (const p of board)
    for (const c of commanderCards(p))
      for (const [who, n] of Object.entries(c.damage_dealt ?? {})) {
        if (!n) continue;
        const seat = seatOfUser[who] ?? who;
        taken.set(seat, [...(taken.get(seat) ?? []), { from: p.name, commander: c.name, n }]);
      }
  for (const list of taken.values()) list.sort((a, b) => b.n - a.n);
  return taken;
}

/** "Atraxa" for "Atraxa, Praetors' Voice": the part of a legend's name people say. */
function shortName(name: string): string {
  return name.split(",")[0].trim();
}

const ZONE_SHORT: Record<string, string> = { battlefield: "BF", graveyard: "GY", exile: "EX", hand: "HAND", library: "LIB", stack: "STACK", command: "CMD" };

/**
 * The command zone: a slot per commander, the way a table keeps the
 * commander beside the battlefield. In the zone it is the card itself —
 * castable when the decision offers it (same glow, tap and hold as any
 * card); once cast it stays as a dimmed marker of where the card went (the
 * live card is on the battlefield, tappable there). The tax reads at a
 * glance, and the commander damage it has dealt, because 21 ends a game.
 */
function CommandSlot({
  card,
  owner,
  images,
  marks,
  handlers,
}: {
  card: CommanderCard;
  owner: string;
  images: ImageLookup;
  marks: CardMarks;
  handlers: Handlers;
}) {
  const id = card.id ?? "";
  const inZone = !card.zone || card.zone === "command";
  const actionable = inZone && marks.actionable.has(id);
  const press = withPeek(useLongPress(actionable ? () => handlers.onTap(card) : undefined, () => handlers.onHold(card)), handlers.peek?.(card));
  const dealt = Object.entries(card.damage_dealt ?? {});
  const worst = dealt.reduce((m, [, n]) => Math.max(m, n), 0);
  const where = inZone ? "in the command zone" : `on the ${card.zone}`;
  const tax = card.tax ? ` · tax {${card.tax}} (cast ${card.cast_count}×)` : "";
  const dmg = dealt.length ? ` · damage dealt: ${dealt.map(([who, n]) => `${who} ${n}`).join(", ")}` : "";
  return (
    <div
      className={`cmd-slot ${inZone ? "" : "is-out"} ${actionable ? "actionable" : ""} ${marks.highlight.has(id) ? "highlight" : ""}`}
      data-zone={`command:${owner}`}
      data-id={id}
      title={`${card.name} — ${where}${tax}${dmg}`}
      {...press}
      style={{ touchAction: "pan-x pan-y" }}
    >
      <CardImage src={images(card, owner)} name={card.name} size="small" />
      <span className="cmd-label">{inZone ? "CMD" : (ZONE_SHORT[card.zone ?? ""] ?? card.zone)}</span>
      {card.tax ? <span className="cmd-tax">+{card.tax}</span> : null}
      {worst > 0 && <span className="cmd-dmg" title={`Commander damage dealt: ${dealt.map(([who, n]) => `${who} ${n}`).join(", ")}`}>⚔{worst}</span>}
    </div>
  );
}

function CommandZone({ p, images, marks, handlers }: { p: BoardPlayer; images: ImageLookup; marks: CardMarks; handlers: Handlers }) {
  const cmds = commanderCards(p);
  const objects = p.command_zone ?? [];
  if (!cmds.length && !objects.length) return null;
  return (
    <>
      {cmds.map((c) => (
        <CommandSlot key={c.id ?? c.name} card={c} owner={p.name} images={images} marks={marks} handlers={handlers} />
      ))}
      {objects.map((o) => (
        <EmblemSlot key={o.id ?? o.name} object={o} marks={marks} handlers={handlers} />
      ))}
    </>
  );
}

/** An emblem, dungeon or plane in the command zone: no printed card, so a
 *  text tile (docs/board-ui.md "Emblems and dungeons"); hold or right-click
 *  reads its rules in the sheet, a tap plays it when the engine offers an
 *  ability of its own (Chandra's emblem). */
function EmblemSlot({ object, marks, handlers }: { object: CommandObject; marks: CardMarks; handlers: Handlers }) {
  const id = object.id ?? "";
  const card: BoardCard = { id: object.id, name: object.name, rules: object.rules, hints: object.hints };
  const actionable = !!id && marks.actionable.has(id);
  const press = withPeek(useLongPress(actionable ? () => handlers.onTap(card) : undefined, () => handlers.onHold(card)), handlers.peek?.(card));
  const room = object.hints?.find((h) => h.kind === "room_current")?.text;
  return (
    <div
      className={`cmd-slot cmd-object ${actionable ? "actionable" : ""} ${marks.highlight.has(id) ? "highlight" : ""}`}
      data-zone="command"
      data-id={id}
      title={`${object.name}${room ? ` — ${room}` : ""}`}
      {...press}
      style={{ touchAction: "pan-x pan-y" }}
    >
      <span className="cmd-object-name">{object.name}</span>
      {room && <span className="cmd-object-room">{room}</span>}
      <span className="cmd-label">{object.kind === "dungeon" ? "DUNGEON" : object.kind === "plane" ? "PLANE" : "EMBLEM"}</span>
    </div>
  );
}

/** The top of a library while it is public — Courser of Kruphix, Oracle of
 *  Mul Daya, Bolas's Citadel reveal it to the table, so every seat's entry
 *  can carry one (docs/board-ui.md "Revealed and looked-at cards, and a
 *  public library top"). A chip beside the library count: the art as a
 *  thumb when there is one, the name always, so text-only mode reads the
 *  same. A tap reads the card; it is not a control — a play from the top
 *  ("Forest (land · from library)") stays a button in the decision panel.
 *  The head around it is a press target (focus, target, peek), so the
 *  chip keeps its pointer events to itself. */
function TopCardChip({ card, owner, images, onInspect }: { card: BoardCard; owner: string; images?: ImageLookup; onInspect?: (card: BoardCard) => void }) {
  const src = images?.(card, card.owner ?? owner);
  const stop = (e: React.SyntheticEvent) => e.stopPropagation();
  return (
    <button
      type="button"
      className="top-card"
      title={`Top of ${owner}'s library, revealed: ${card.name} — tap to read`}
      aria-label={`Top of ${owner}'s library, revealed: ${card.name}`}
      onPointerDown={stop}
      onPointerUp={stop}
      onContextMenu={stop}
      onClick={(e) => {
        e.stopPropagation();
        onInspect?.(card);
      }}
    >
      {src && <img className="top-card-thumb" src={src} alt="" loading="lazy" />}
      <span className="top-card-k">top</span>
      <span className="top-card-name">{card.name}</span>
    </button>
  );
}

function SeatHeader({
  p,
  targetable,
  onTargetPlayer,
  onFocus,
  onPeek,
  focused,
  tick,
  taken,
  images,
  onInspect,
}: {
  p: BoardPlayer;
  /** Life change to flash (motion). */
  tick?: number;
  /** Commander damage this seat has taken, per source (`commanderDamageTaken`). */
  taken?: DamageTaken[];
  targetable: boolean;
  onTargetPlayer: (name: string) => void;
  /** A tap: this board up close until "← Table". */
  onFocus?: () => void;
  /** A momentary look at this board (docs/board-ui.md "Peek"): a hold on the
   *  head, never while the seat is a target. */
  onPeek?: (via: "hold") => void;
  focused?: boolean;
  /** For the revealed library top's chip (`TopCardChip`): its art, and the sheet a tap opens. */
  images?: ImageLookup;
  onInspect?: (card: BoardCard) => void;
}) {
  const cmd = commanderNames(p);
  // Player counters (experience, poison, energy) sit next to life on every
  // seat: an opponent's are public and you play against them — poison most
  // of all, where 10 is lethal.
  const pcounters = counterList(p.counters);
  const pool = floatingMana(p.mana_pool);
  // An opponent's pool off their own turn is mana they can answer you with
  // (docs/board-ui.md "Open mana is filled in"); on their turn, or yours at
  // any time, it is bookkeeping and stays an outline like every other chip.
  const poolOpen = !!pool && !p.is_you && !p.is_active;
  // The press is the action (target, else focus); a hold peeks. No
  // right-click peek: its pointerup would close it at once on most desktops.
  const { onContextMenu: _menu, ...press } = useLongPress(targetable ? () => onTargetPlayer(seatKey(p)) : onFocus, onPeek && !targetable ? () => onPeek("hold") : undefined);
  const { lit } = useContext(DefenderLit);
  return (
    <div className={`seat-head ${lit === seatKey(p) ? "defending-lit" : ""}`} data-seat={p.name} data-seat-id={seatKey(p)} {...press}>
      <div className="seat-line">
        <span className="seat-id">
          <span className="pname">{p.name}{p.is_you ? " (you)" : ""}</span>
          <span className={`life ${tick ? (tick < 0 ? "life-down" : "life-up") : ""}`} key={tick ? `${p.life}-${tick}` : "life"}>
            ♥ {p.life}
            {tick ? <i className="life-tick">{tick > 0 ? `+${tick}` : tick}</i> : null}
          </span>
        </span>
        {(taken ?? []).map((d) => (
          <span
            key={`${d.from}:${d.commander}`}
            className={`pctr pctr-cdmg ${d.n >= 21 ? "pctr-lethal" : ""}`}
            title={`Commander damage taken from ${d.from}'s ${d.commander}: ${d.n} (21 is lethal)`}
          >
            ⚔ {d.n} <span className="cdmg-src">{shortName(d.commander)}</span>
          </span>
        ))}
        {pcounters.map(([name, n]) => (
          <span key={name} className={`pctr pctr-${counterTone(name)}`} title={`${n} ${name} counter${n === 1 ? "" : "s"}`}>
            {playerCounterLabel(name)} {n}
          </span>
        ))}
        {pool && (
          <span className={`pctr pctr-pool ${poolOpen ? "pool-open" : ""}`} title={floatingManaTitle(p.mana_pool, poolOpen)}>
            <ManaText text={pool} />
          </span>
        )}
        {p.monarch && (
          <span className="pctr pctr-neutral" title="The monarch: draws a card at end step; combat damage from a creature takes the crown">
            👑 monarch
          </span>
        )}
        {p.initiative && (
          <span className="pctr pctr-neutral" title="Has the initiative: ventures into the Undercity at upkeep; combat damage from a creature takes it">
            🗡 initiative
          </span>
        )}
        {(p.designations ?? []).map((d) => (
          <span key={d} className="pctr pctr-neutral" title={`Designation: ${d}`}>
            ✦ {d}
          </span>
        ))}
        {p.is_active && p.land_drops && p.land_drops.per_turn > 1 && (
          <span className="pctr" title={`Land drops this turn: ${p.land_drops.used} of ${p.land_drops.per_turn}`}>
            ⌂ {p.land_drops.used}/{p.land_drops.per_turn}
          </span>
        )}
        {p.out && <span className="turn-badge out-badge">out</span>}
        {p.is_active && <span className="turn-badge">turn</span>}
        {targetable && <span className="turn-badge target-badge">tap to target</span>}
      </div>
      <div className="counts">
        {cmd.length > 0 && <span className="cmdr" title={cmd.join(", ")}>★ {cmd[0]}{cmd.length > 1 ? ` +${cmd.length - 1}` : ""}</span>}
        <span className="stats">
          {p.hand_size ?? p.hand?.length ?? 0} hand · {p.library_size ?? 0} <span className="l-long">library</span><span className="l-short">lib</span> · {p.graveyard?.length ?? 0} gy
        </span>
        {p.top_card && <TopCardChip card={p.top_card} owner={p.name} images={images} onInspect={onInspect} />}
      </div>
      {onFocus && !focused && !targetable && <span className="seat-zoom" aria-hidden>⤢</span>}
    </div>
  );
}

const POOL_COLORS = ["W", "U", "B", "R", "G", "C"];
/** Past three, a run of identical glyphs stops reading as a quantity — nobody
 *  counts thirty pips — so a colour that deep collapses to a multiplier. The
 *  count goes AFTER the glyph: "30{C}" would read as the cost {30}{C}, since a
 *  leading numeral is itself a mana symbol on a card and on the payment bar. */
const POOL_GLYPH_MAX = 3;

/** "{C}{C}{G}", "{W}{U}{B}×12" for a mana pool, in WUBRG order; "" when empty. */
function floatingMana(pool: Record<string, number> | undefined): string {
  if (!pool) return "";
  return POOL_COLORS.map((s) => {
    const n = pool[s] ?? 0;
    if (n <= 0) return "";
    return n <= POOL_GLYPH_MAX ? `{${s}}`.repeat(n) : `{${s}}×${n}`;
  }).join("");
}

const POOL_NAMES: Record<string, string> = { W: "white", U: "blue", B: "black", R: "red", G: "green", C: "colorless" };
/** The pool in words for the chip's tooltip, so a collapsed "{C}×30" never
 *  hides the number it stands for. */
function floatingManaTitle(pool: Record<string, number> | undefined, open = false): string {
  const said = POOL_COLORS.map((s) => [s, pool?.[s] ?? 0] as const).filter(([, n]) => n > 0).map(([s, n]) => `${n} ${POOL_NAMES[s]}`).join(", ");
  return open
    ? `Open mana: ${said} — theirs to spend in response to what you do, until the end of the step`
    : `Floating mana: ${said} — spent by the next thing you cast, gone at the end of the step`;
}

/** Ring tiles are thumbs on MINI_LINES lines: rows there would be worse than
 *  a flat wrap, so they stay flat but in row order — creatures first (what you
 *  are being attacked by), lands last (what gets cut by the "+N"). */
function miniOrder(cards: BoardCard[]): BoardCard[] {
  const rank = (c: BoardCard) => ROW_ORDER.indexOf(rowOf(c));
  return [...cards].sort((a, b) => rank(a) - rank(b));
}

/** Lines of thumbs a ring tile's mini battlefield holds — its height comes
 *  from this (`.seat-mini` in board.css), never from the board. */
const MINI_LINES = 2;
const MINI_GAP = 3; // .card-row-mini gap
const MORE_W = 34; // the "+N" marker, ~"+12" plus its padding

/** How many leading cards fit on MINI_LINES lines of a `width`-px row when a
 *  thumb's face is `cw` × `ch` and turned cards take the box the tap setting
 *  gives them (board.css "Tapped cards"), keeping `reserve` px free at the end
 *  of the last line. Greedy, the way flex-wrap fills lines. */
export function miniFit(cards: BoardCard[], cw: number, ch: number, tap: TapSetting, width: number, reserve: number): number {
  const boxW = (c: BoardCard) => (!c.tapped || tap === "tilt" ? cw : tap === "90" ? ch : (cw + ch) * 0.7072);
  let line = 1;
  let x = 0;
  let n = 0;
  for (const c of cards) {
    const w = boxW(c);
    const room = line === MINI_LINES ? width - reserve : width;
    if (x === 0 ? w <= room : x + MINI_GAP + w <= room) {
      x = x === 0 ? w : x + MINI_GAP + w;
      n++;
      continue;
    }
    if (line === MINI_LINES) break;
    line++;
    if (line === MINI_LINES && w > width - reserve) break;
    x = w;
    n++;
  }
  return n;
}

/** The thumb cap for a mini battlefield, measured rather than constant: the
 *  row's width (a ResizeObserver) and one rendered thumb's face, so it follows
 *  the card scale and every breakpoint. Undefined while everything fits. The
 *  measure runs after each render and only re-renders when the cap changes;
 *  the row's width doesn't depend on what it shows, so it settles at once. */
function useMiniLimit(ref: React.RefObject<HTMLDivElement>, ordered: BoardCard[], marks: CardMarks, tap: TapSetting): number | undefined {
  const [limit, setLimit] = useState<number | undefined>(undefined);
  const [, bump] = useReducer((n: number) => n + 1, 0);
  useEffect(() => {
    const el = ref.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(() => bump());
    ro.observe(el);
    return () => ro.disconnect();
  }, [ref]);
  useLayoutEffect(() => {
    const el = ref.current;
    const thumb = el?.querySelector<HTMLElement>(".bcard-mini");
    const width = el?.clientWidth ?? 0;
    let next: number | undefined;
    if (thumb && width) {
      const { offsetWidth: cw, offsetHeight: ch } = thumb;
      // Everything fits as ordered: no cap. Otherwise count on the cut order
      // (decision cards first, as CardRow shows it) with the "+N" at the end.
      if (miniFit(ordered, cw, ch, tap, width, 0) < ordered.length) next = miniFit(hotFirst(ordered, marks), cw, ch, tap, width, MINI_GAP + MORE_W);
    }
    if (next !== limit) setLimit(next);
  });
  return limit;
}

/** Compact seat in the ring: header + miniature battlefield. */
function SeatTile({
  p,
  images,
  marks,
  handlers,
  lookups,
  targetable,
  onTargetPlayer,
  onFocus,
  onPeek,
  onOpenZone,
  taken,
  tick,
  mat,
}: {
  p: BoardPlayer;
  images: ImageLookup;
  marks: CardMarks;
  handlers: Handlers;
  lookups?: CardLookups;
  targetable: boolean;
  onTargetPlayer: (name: string) => void;
  onFocus: () => void;
  onPeek: (via: "hold") => void;
  onOpenZone: (zone: ZoneKey) => void;
  tick?: number;
  taken?: DamageTaken[];
  mat?: MatLook;
}) {
  const { tap } = useSettings();
  const mini = useRef<HTMLDivElement>(null);
  const ordered = useMemo(() => miniOrder(p.battlefield ?? []), [p.battlefield]);
  const limit = useMiniLimit(mini, ordered, marks, tap);
  return (
    <div className={`seat ${p.is_active ? "active" : ""} ${targetable ? "targetable" : ""} ${mat?.className ?? ""}`} style={mat?.style}>
      <SeatHeader p={p} targetable={targetable} onTargetPlayer={onTargetPlayer} onFocus={onFocus} onPeek={onPeek} tick={tick} taken={taken} images={images} onInspect={handlers.onHold} />
      <div className="seat-body">
        <div ref={mini} className="seat-mini" data-zone={`battlefield:${p.name}`} onClick={(e) => e.currentTarget === e.target && onFocus()}>
          <CardRow cards={ordered} owner={p.name} images={images} size="mini" marks={marks} handlers={handlers} lookups={lookups} limit={limit} moreAnchor={`battlefield:${p.name}`} />
        </div>
        <ZoneStrip p={p} images={images} marks={marks} handlers={handlers} onOpen={onOpenZone} />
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
  lookups,
  targetable,
  onTargetPlayer,
  onBack,
  taken,
  mat,
}: {
  p: BoardPlayer;
  images: ImageLookup;
  marks: CardMarks;
  handlers: Handlers;
  lookups?: CardLookups;
  targetable: boolean;
  onTargetPlayer: (name: string) => void;
  onBack: () => void;
  taken?: DamageTaken[];
  mat?: MatLook;
}) {
  return (
    <div className={`focus-board ${p.is_active ? "active" : ""} ${targetable ? "targetable" : ""} ${mat?.className ?? ""}`} style={mat?.style}>
      <div className="focus-top">
        <button className="link" onClick={onBack}>← Table</button>
        <SeatHeader p={p} targetable={targetable} onTargetPlayer={onTargetPlayer} focused taken={taken} images={images} onInspect={handlers.onHold} />
      </div>
      {(commanderCards(p).length > 0 || (p.command_zone?.length ?? 0) > 0) && (
        <>
          <div className="zone-label">Command zone</div>
          <div className="zone-strip focus-cmd">
            <CommandZone p={p} images={images} marks={marks} handlers={handlers} />
          </div>
        </>
      )}
      <div className="zone-label">Battlefield</div>
      <Battlefield cards={p.battlefield ?? []} owner={p.name} mirrored={!p.is_you} images={images} size="normal" marks={marks} handlers={handlers} lookups={lookups} />
      {p.graveyard && p.graveyard.length > 0 && (
        <>
          <div className="zone-label">Graveyard ({p.graveyard.length})</div>
          <CardRow cards={p.graveyard} owner={p.name} images={images} size="small" marks={marks} handlers={handlers} lookups={lookups} />
        </>
      )}
      {p.exile && p.exile.length > 0 && (
        <>
          <div className="zone-label">Exile ({p.exile.length})</div>
          <CardRow cards={p.exile} owner={p.name} images={images} size="small" marks={marks} handlers={handlers} lookups={lookups} />
        </>
      )}
    </div>
  );
}

export function latestBoard(events: GameEvent[], seat?: string | null): BoardPlayer[] | null {
  // Prefer the latest board seen from our own seat (it carries our hand);
  // fall back to any seat's (hands stripped) so a table renders before our
  // first priority stop. Boards are folded from the stream's deltas (#76).
  const { bySeq } = foldBoards(events);
  let any: BoardPlayer[] | null = null;
  for (let i = events.length - 1; i >= 0; i--) {
    const e = events[i];
    const board = e.type === "board.state" ? bySeq.get(e.seq) : undefined;
    if (!board) continue;
    if (seat === undefined || e.seat === seat || (e.seat === undefined && seat === "You")) return board;
    if (any === null) any = board;
  }
  return any;
}

/** The opponents in ring order, clockwise from you in turn order: the seat
 *  that plays next on the left, the one that plays before you on the right
 *  (`turn_order` from the engine, pin/2026-09-18p; an older record's board is
 *  already in that order, or alphabetical, and keeps its array order). The
 *  ring lays its tiles out in this order and the keyboard points at them by
 *  it (`shortcuts.tsx`), so both read it from here. */
export function ringOrder(board: BoardPlayer[] | null): BoardPlayer[] {
  const others = board?.filter((p) => !p.is_you) ?? [];
  return others.every((p) => typeof p.turn_order === "number") ? [...others].sort((a, b) => a.turn_order! - b.turn_order!) : others;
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
  lookups,
  targetablePlayers = new Set<string>(),
  onTargetPlayer = () => {},
  lifeTicks,
  focus,
  setFocus,
  matFor,
  seatOfUser,
  continuing,
  requestId,
}: {
  board: BoardPlayer[] | null;
  images: ImageLookup;
  marks?: CardMarks;
  handlers: Handlers;
  lookups?: CardLookups;
  /** The seats a pending answer can go to, by seat id. */
  targetablePlayers?: Set<string>;
  onTargetPlayer?: (seat: string) => void;
  /** Life deltas since the previous board, by seat id (motion: the tick). */
  lifeTicks?: Map<string, number>;
  focus: Focus;
  setFocus: (f: Focus) => void;
  /** Each seat's playmat (docs/board-ui.md "Playmats"); undefined = the plain felt. */
  matFor?: (p: BoardPlayer) => MatChoice | undefined;
  /** Engine username -> seat id (`SeatIds.ofUser`), for commander damage. */
  seatOfUser?: Record<string, string>;
  /** The pending several-targets prompt in a closed zone, if one is asking. */
  continuing?: Continuing | null;
  /** The pending decision's id; absent between a tap and the next question. */
  requestId?: string;
}) {
  const you = useMemo(() => board?.find((p) => p.is_you) ?? null, [board]);
  // A hovered attacker's defender lights while the attack is on the board.
  const [hovered, setLit] = useState<string | null>(null);
  const lit = hovered && [...(marks.attacks?.values() ?? [])].some((a) => a.seat === hovered) ? hovered : null;
  const litCtx = useMemo(() => ({ lit, setLit }), [lit]);
  // A board's mat as CSS: the felt's tokens, plus the commander's art crop
  // when the mat asks for it — the same image the command zone shows (your
  // chosen printing on your own board), so nothing is fetched for the mat.
  const matLook = (p: BoardPlayer): MatLook | undefined => {
    const mat = matFor?.(p);
    if (!mat) return undefined;
    const cmd = p.commanders?.[0];
    const name = typeof cmd === "string" ? cmd : cmd?.name;
    const art = mat.art && name ? artCrop(images({ name }, p.name)) : undefined;
    return { style: matVars(mat, art), className: art ? "has-art" : "" };
  };
  const opponents = useMemo(() => ringOrder(board), [board]);
  const taken = useMemo(() => commanderDamageTaken(board ?? [], seatOfUser), [board, seatOfUser]);
  // Which closed zone is expanded, by seat id (the board is replaced on
  // every update, so hold the id and re-look-up rather than the player).
  const [zone, setZone] = useState<{ player: string; zone: ZoneKey } | null>(null);
  const zoneSeat = zone ? board?.find((p) => seatKey(p) === zone.player) : undefined;
  // The prompt the open sheet is answering, when it asks from this sheet.
  const sheetAsk = zone && continuing && continuing.seat === zone.player && continuing.zone === zone.zone ? continuing : undefined;
  const onAnswered = useSheetHold(zone, () => setZone(null), sheetAsk, requestId);
  // What ends a peek (a key's is the keyup, in shortcuts.tsx): a hold's is
  // the pointer coming up, anywhere — the tile it started on is gone by then.
  useEffect(() => {
    if (focus?.peek === "hold") {
      const end = () => setFocus(null);
      window.addEventListener("pointerup", end);
      window.addEventListener("pointercancel", end);
      return () => {
        window.removeEventListener("pointerup", end);
        window.removeEventListener("pointercancel", end);
      };
    }
  }, [focus, setFocus]);

  if (!board) return <div className="board-waiting">Waiting for the board…</div>;

  const zoneViewer = zone && zoneSeat && (
    <ZoneViewer
      p={zoneSeat}
      zone={zone.zone}
      images={images}
      marks={marks}
      handlers={handlers}
      lookups={lookups}
      continuing={sheetAsk}
      onAnswered={onAnswered}
      onClose={() => setZone(null)}
    />
  );

  const focused = focus ? board.find((p) => seatKey(p) === focus.player) : undefined;
  if (focus && focused) {
    return (
      <DefenderLit.Provider value={litCtx}>
      <div className="table-focus">
        <div className="seat-rail">
          {board
            .filter((p) => p !== focused)
            .map((p) => (
              <button key={seatKey(p)} className={`rail-seat ${p.is_active ? "active" : ""}`} onClick={() => setFocus({ player: seatKey(p) })}>
                {p.is_you ? "You" : p.name} <span className="life">♥ {p.life}</span>
              </button>
            ))}
        </div>
        <FocusBoard
          p={focused}
          images={images}
          marks={marks}
          handlers={handlers}
          lookups={lookups}
          targetable={targetablePlayers.has(seatKey(focused))}
          onTargetPlayer={onTargetPlayer}
          onBack={() => setFocus(null)}
          taken={taken.get(seatKey(focused))}
          mat={matLook(focused)}
        />
        {zoneViewer}
      </div>
      </DefenderLit.Provider>
    );
  }

  return (
    <DefenderLit.Provider value={litCtx}>
    <div className="table-ring">
      <div className={`ring ring-${Math.min(opponents.length, 4)}`}>
        {opponents.map((p) => (
          <SeatTile
            key={seatKey(p)}
            p={p}
            images={images}
            marks={marks}
            handlers={handlers}
            lookups={lookups}
            targetable={targetablePlayers.has(seatKey(p))}
            onTargetPlayer={onTargetPlayer}
            onFocus={() => setFocus({ player: seatKey(p) })}
            onPeek={(via) => setFocus({ player: seatKey(p), peek: via })}
            onOpenZone={(z) => setZone({ player: seatKey(p), zone: z })}
            tick={lifeTicks?.get(seatKey(p))}
            taken={taken.get(seatKey(p))}
            mat={matLook(p)}
          />
        ))}
      </div>
      {you && (
        <div
          className={`my-board ${you.is_active ? "active" : ""} ${targetablePlayers.has(seatKey(you)) ? "targetable" : ""} ${matLook(you)?.className ?? ""}`}
          style={matLook(you)?.style}
        >
          <SeatHeader
            p={you}
            targetable={targetablePlayers.has(seatKey(you))}
            onTargetPlayer={onTargetPlayer}
            onFocus={() => setFocus({ player: seatKey(you) })}
            onPeek={(via) => setFocus({ player: seatKey(you), peek: via })}
            tick={lifeTicks?.get(seatKey(you))}
            taken={taken.get(seatKey(you))}
            images={images}
            onInspect={handlers.onHold}
          />
          <div className="seat-body">
            <Battlefield cards={you.battlefield ?? []} owner={you.name} mirrored={false} images={images} size="normal" marks={marks} handlers={handlers} lookups={lookups} />
            <ZoneStrip p={you} images={images} marks={marks} handlers={handlers} onOpen={(z) => setZone({ player: seatKey(you), zone: z })} />
          </div>
        </div>
      )}
      {zoneViewer}
    </div>
    </DefenderLit.Provider>
  );
}

/** What the fan lays out: one card, one counted pile of cards that render
 *  identically, or the "−" that folds an expanded pile back. Every slot is
 *  one card wide and takes one of the row's grid columns, so the lift is an
 *  index into this list and `board.css` never has to know which kind a slot
 *  is. */
interface HandSlot {
  key: string;
  cards: BoardCard[];
  /** Set on a "−" slot only: the key of the pile it folds back. */
  collapse?: string;
}

/** Your hand: always docked at the bottom, fanned so every card fits, with
 *  cards that render identically folded into counted piles — the one
 *  treatment that shrinks the *count* rather than the card, so it composes
 *  with the fan (`docs/board-ui.md` "A big hand fans"). */
export function HandDock({
  you,
  images,
  marks,
  handlers,
  lookups,
  continuing,
  requestId,
}: {
  you: BoardPlayer | null;
  images: ImageLookup;
  marks: CardMarks;
  handlers: Handlers;
  lookups?: CardLookups;
  /** As `Table`'s: a several-cards discard keeps the whole-hand sheet open. */
  continuing?: Continuing | null;
  requestId?: string;
}) {
  const hand = you?.hand ?? [];
  const row = useRef<HTMLDivElement>(null);
  // Which piles are expanded, by their (state-derived) key — a browsing
  // convenience local to the dock, exactly as `CardRow` keeps it: a pile's key
  // changes the moment its members stop matching, so nothing outlives that.
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  const fold = (key: string, on: boolean) =>
    setExpanded((s) => {
      const next = new Set(s);
      if (on) next.add(key);
      else next.delete(key);
      return next;
    });
  // Five Forests are one slot with a count. Piling only ever *lowers* the
  // slot count, so it can only loosen the fan; expanding one puts it back
  // where an unpiled hand would have been, plus the "−" slot — and past the
  // 24 px floor that is the row's own fallback, the scroll it always had.
  const slots: HandSlot[] = [];
  for (const item of bucketPiles(hand, marks)) {
    if (item.cards.length > 1 && !expanded.has(item.key)) {
      slots.push(item);
      continue;
    }
    item.cards.forEach((c, i) => slots.push({ key: c.id ?? `${item.key}-${i}`, cards: [c] }));
    if (item.cards.length > 1) slots.push({ key: `${item.key}-collapse`, cards: [], collapse: item.key });
  }
  /** A slot whose tap answers the decision — the same gate a single card uses. */
  const isLive = (c: BoardCard | undefined) => {
    const id = c?.id ?? "";
    return !!c && (marks.actionable.has(id) || marks.mana.has(id));
  };
  // The card held clear of an overlapping fan by a touch scrub or the arrow
  // keys (a mouse has :hover for this, in CSS). A position in the fan, not a
  // card id: it drops the moment the slots change under it — a drawn card,
  // and a pile expanded or folded back.
  const [lifted, setLifted] = useState<number | null>(null);
  // …also as a ref, because the pointer handlers below read it between
  // renders (two taps inside one frame must not both see the old lift).
  const liftedNow = useRef<number | null>(null);
  const lift = (i: number | null) => {
    liftedNow.current = i;
    setLifted(i);
  };
  const [open, setOpen] = useState(false);
  const handAsk = open && you && continuing?.zone === "hand" && continuing.seat === seatKey(you) ? continuing : undefined;
  const onAnswered = useSheetHold(open || null, () => setOpen(false), handAsk, requestId);
  const slotKey = slots.map((s) => s.key).join(",");
  useEffect(() => lift(null), [slotKey]);

  // Where the fan's cards are right now, read off the rendered row: whether
  // it overlaps at all, and which card a finger is on, both come from the
  // DOM, so the gap formula in `board.css` stays the only thing that decides
  // the layout.
  const fanRects = () => Array.from(row.current?.children ?? []).map((el) => el.getBoundingClientRect());
  const cardAt = (x: number, rects: DOMRect[], raised: number | null) => {
    // The lifted card paints over its neighbours, so its whole face is its
    // target; everywhere else the card under a point is the last one that
    // starts at or before it.
    if (raised !== null && rects[raised] && x >= rects[raised].left && x <= rects[raised].right) return raised;
    let at = 0;
    rects.forEach((r, i) => {
      if (x >= r.left) at = i;
    });
    return at;
  };

  // Touch has no hover and a phone never peeks, so on an overlapped fan the
  // lift is a gesture of its own: touch the strip and slide, and whichever
  // card is under the finger rises. `useLongPress` gives up on both tap and
  // hold past 10 px of movement, so a scrub answers nothing and reads
  // nothing. A tap (a zero-length scrub) on a covered card lifts it; only a
  // tap on the already-lifted card acts, so nothing is cast blind.
  const scrubbing = useRef(false);
  const scrubRects = useRef<DOMRect[]>([]);
  const tapActs = useRef(true);
  // Whether the arrows belong to the fan turns on how the row got focus.
  // Clicking a card focuses the row (nothing prevents it) and
  // `:focus-visible` doesn't match a mouse, so a fan that took the arrows on
  // any focus would quietly end the seat peek at the first click of the game
  // with no outline to say why. Only a row tabbed to walks its lift; a
  // pointer already lifts the card it is on.
  const pointerHere = useRef(false);
  const tabbedTo = useRef(false);
  const onPointerDown = (e: React.PointerEvent) => {
    pointerHere.current = true;
    tapActs.current = true;
    if (e.pointerType === "mouse") return;
    const rects = fanRects();
    if (rects.length < 2 || rects[1].left >= rects[0].right) return; // it fits: tap acts, hold reads, exactly as before
    scrubRects.current = rects;
    scrubbing.current = true;
    const at = cardAt(e.clientX, rects, liftedNow.current);
    tapActs.current = at === liftedNow.current;
    lift(at);
  };
  const onPointerMove = (e: React.PointerEvent) => {
    if (scrubbing.current) lift(cardAt(e.clientX, scrubRects.current, null));
  };
  const endScrub = () => {
    scrubbing.current = false;
    pointerHere.current = false;
  };

  // The arrows peek at seats everywhere else on the table ("Keyboard"); with
  // the dock tabbed to they move the lift along the fan and the window
  // listener must not also see them (`stopPropagation`: React delegates at
  // the root, below the window). Space, Esc and 1–9 still belong to the
  // decision.
  const onKeyDown = (e: React.KeyboardEvent) => {
    if (!slots.length) return;
    if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
      if (!tabbedTo.current) return; // a click focused the row: the arrows are still the seat peek's
      const step = e.key === "ArrowRight" ? 1 : -1;
      const i = liftedNow.current;
      lift(i === null ? (step > 0 ? 0 : slots.length - 1) : Math.min(slots.length - 1, Math.max(0, i + step)));
    } else if (e.key === "Enter" && liftedNow.current !== null) {
      // Enter is the lifted slot's own meaning, the same one its tap carries.
      const slot = slots[liftedNow.current];
      if (!slot) return;
      if (slot.collapse) fold(slot.collapse, false);
      else if (isLive(slot.cards[0])) handlers.onTap(slot.cards[0]);
      else if (slot.cards.length > 1) fold(slot.key, true);
    } else return;
    e.preventDefault();
    e.stopPropagation();
  };

  // Exactly one tap meaning at a time, in both hand states. The fan's rule is
  // the outer one: on an overlapped fan the first tap only *lifts*, whatever
  // the slot is, so a covered slot can be read (hold / right-click) but never
  // answered with. The lifted slot's tap — and every tap in a fitting hand —
  // then carries the slot's own single meaning: act for a card or a live pile,
  // expand for an idle one, collapse for a "−". Never lift *or* expand.
  const handHandlers: Handlers = {
    onTap: (c) => {
      if (tapActs.current) handlers.onTap(c);
    },
    onHold: handlers.onHold,
    peek: handlers.peek,
  };
  const tapFold = (key: string, on: boolean) => {
    if (tapActs.current) fold(key, on);
  };

  return (
    <div
      className="hand-dock"
      data-zone={you ? `hand:${you.name}` : undefined}
      onPointerDown={(e) => {
        if (!row.current?.contains(e.target as Node)) lift(null); // a tap anywhere else in the dock drops the lift
      }}
    >
      <button type="button" className="zone-label hand-label" onClick={() => setOpen(true)} disabled={!hand.length} title="Open your hand at full size">
        Your hand · {hand.length} <span aria-hidden="true">⤢</span>
      </button>
      {hand.length ? (
        <div
          className="hand-row"
          style={{ "--n": slots.length, "--gaps": Math.max(1, slots.length - 1) } as CSSProperties}
          ref={row}
          tabIndex={0}
          role="group"
          aria-label={`Your hand, ${hand.length} cards`}
          onPointerDown={onPointerDown}
          onPointerMove={onPointerMove}
          onPointerUp={endScrub}
          onPointerCancel={endScrub}
          onPointerLeave={endScrub}
          onFocus={() => (tabbedTo.current = !pointerHere.current)}
          onKeyDown={onKeyDown}
        >
          {slots.map((slot, i) =>
            slot.collapse ? (
              <button
                key={slot.key}
                type="button"
                className={`pile-collapse${i === lifted ? " lifted" : ""}`}
                onClick={() => tapFold(slot.collapse!, false)}
                title="Collapse back into a pile"
              >
                −
              </button>
            ) : slot.cards.length > 1 ? (
              <PileView
                key={slot.key}
                cards={slot.cards}
                owner={you?.name}
                images={images}
                size="small"
                marks={marks}
                handlers={handHandlers}
                lookups={lookups}
                expanded={false}
                onToggle={() => tapFold(slot.key, true)}
                lifted={i === lifted}
              />
            ) : (
              <BoardCardView
                key={slot.key}
                card={slot.cards[0]}
                owner={you?.name}
                images={images}
                size="small"
                marks={marks}
                handlers={handHandlers}
                lookups={lookups}
                lifted={i === lifted}
              />
            ),
          )}
        </div>
      ) : (
        <div className="zone-empty">—</div>
      )}
      {open && you && (
        <ZoneViewer p={you} zone="hand" images={images} marks={marks} handlers={handlers} lookups={lookups} continuing={handAsk} onAnswered={onAnswered} onClose={() => setOpen(false)} />
      )}
    </div>
  );
}
