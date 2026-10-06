// A board as board.state carries it (the engine's shape; partial).
/** A commander for the command zone: the card, where it is, what casting it
 *  costs now — and, from engine ≥ pin/2026-09-19d, `not_playable` (BoardCard)
 *  while it waits there uncastable, the tax already inside the cost it names. */
export interface CommanderCard extends BoardCard {
  /** "command" while it sits in the zone; else where the card is (battlefield, graveyard, exile, hand, library, stack). */
  zone?: string;
  /** Casts from the command zone so far; the tax is {2} per cast. */
  cast_count?: number;
  tax?: number;
  /** Combat damage this commander has dealt to each player, by name (21 is lethal). */
  damage_dealt?: Record<string, number>;
}

export interface BoardCard {
  id?: string;
  name: string;
  mana_cost?: string;
  tapped?: boolean;
  rules?: string[];
  /** The engine's dynamic lines beside the rules — "Cards in your graveyard: 3",
   *  "Can't attack (Pacifism)", "Goaded by …" — with a kind from its icon:
   *  restrict, require, good, bad, room_current, room_next (seat: Fmt.splitRules). */
  hints?: { text: string; kind?: string }[];
  playable?: boolean;
  /** Why this one is not playable right now, derived by the seat at a
   *  priority window from the checks the engine itself makes (engine ≥
   *  pin/2026-09-19c, seat `Unlit`): one reason, the first that fails —
   *  "sorcery speed", "tapped", "can't pay: discard a creature card",
   *  "needs {1}{G}, you can make {G}". `ability` names which of the
   *  object's abilities it is about when there are several. A reading, never
   *  a control. */
  not_playable?: { reason: string; ability?: string };
  power?: string;
  toughness?: string;
  /** The printed power/toughness — `power`/`toughness` above are the
   *  current values. On a token, the pair it was created with, which token
   *  art is keyed by (engine ≥ pin/2026-09-19b); on every other creature
   *  the card's pair, so the board can say a number isn't the printed one
   *  (`pt.ts`, engine ≥ pin/2026-09-26b). Absent on a copy, a face-down
   *  or a transformed permanent: the card's pair isn't its printed one. */
  base_power?: string;
  base_toughness?: string;
  loyalty?: number;
  counters?: Record<string, number>;
  summoning_sick?: boolean;
  token?: boolean;
  face_down?: boolean;
  copy?: boolean;
  original_card?: string;
  /** Engine says current rules differ from the printed card. */
  modified?: boolean;
  /** Owner's name, only when someone else controls it (stolen permanents). */
  owner?: string;
  /** Host permanent's id, for equipment/auras on the battlefield. */
  attached_to?: string;
  /** Ids of equipment/auras attached to this permanent. */
  attachments?: string[];
  /** On an attachment: its controller's name when it isn't the host's (an
   *  opponent's Pacifism on your creature sits in your host group). */
  controller?: string;
  /** A curse: the player it is attached to, by name. */
  attached_to_player?: string;
  /** Damage marked this turn (engine ≥ pin/2026-09-18j). */
  damage?: number;
  /** Phased out: looks absent, does nothing, comes back at its controller's untap. */
  phased_out?: boolean;
  /** The X announced for a permanent cast with one. */
  x?: number;
  /** Which face-down rule: morph, manifest, disguise, cloak — and, on a card
   *  outside the battlefield (`face_down.py`, #83), foretell or "face down". */
  face_down_kind?: string;
  /** A face-down card of yours: the printed card it is, which the engine
   *  names "Foretell: <name>". Only its controller's board carries it. */
  printed_name?: string;
  /** First 3 chars of the engine UUID — what log lines embed ("Name [58c]"). */
  uid?: string;
  /** Current card types from the engine ("Artifact", "Creature", …) — not
   *  printed: an animated land is a creature here. Absent in older replays. */
  types?: string[];
}

/** A named pile the engine shows outside the zones: revealed (public) or
 *  looked-at (this seat's), on board.state as `revealed` / `looked_at`. */
export interface RevealedPile {
  name: string;
  cards: BoardCard[];
}

/** A command-zone object other than a commander: a planeswalker's emblem, a
 *  dungeon (venture), a plane — a rule of the game with no card on the board
 *  to read it from (engine ≥ pin/2026-09-18m). */
export interface CommandObject {
  kind: "emblem" | "dungeon" | "plane" | string;
  id?: string;
  name: string;
  rules?: string[];
  hints?: { text: string; kind?: string }[];
}

export interface BoardPlayer {
  /** The label people read — never an identity (two records can share one). */
  name: string;
  /** The stream seat id ("You", "P2", "AI-1"; server: `seat_loop.emit_board`),
   *  what the client keys a seat by (`seats.ts`). Absent from older records,
   *  where `seatedBoard` supplies it. */
  seat?: string;
  life: number;
  is_you?: boolean;
  is_active?: boolean;
  library_size?: number;
  hand_size?: number;
  hand?: BoardCard[];
  battlefield?: BoardCard[];
  graveyard?: BoardCard[];
  exile?: BoardCard[];
  /** The command zone: each commander as a card (engine ≥ pin/2026-09-17b), or a bare name in older records. */
  commanders?: (string | CommanderCard)[];
  /** The command zone's emblems, dungeons and planes. */
  command_zone?: CommandObject[];
  /** Player-level counters: experience, poison, energy (engine: player.getCounters). */
  counters?: Record<string, number>;
  /** Floating mana by symbol (W U B R G C), present only while non-empty. */
  mana_pool?: Record<string, number>;
  /** Table state on the seat tile (engine ≥ pin/2026-09-18i): the monarch and the
   *  initiative change hands on combat damage; designations (the city's blessing)
   *  are permanent; land drops this turn against the allowance (Azusa: 1 of 3);
   *  `out` for a seat that has lost or left. */
  /** Turn order from this seat (engine ≥ pin/2026-09-18p): 0 is the seat the
   *  board is for, 1 plays next, the highest plays right before it. The
   *  engine's cycle runs opposite to seating order, so nothing else says it. */
  turn_order?: number;
  monarch?: boolean;
  initiative?: boolean;
  designations?: string[];
  land_drops?: { used: number; per_turn: number };
  out?: boolean;
  /** The top of this library while it is public (Courser of Kruphix): a card
   *  with its id, so playing it from there is a real board choice. */
  top_card?: BoardCard;
}

/** What a `board.state` stores instead of a board since #76 (server:
 *  `board_delta.py`; docs/replay-notation.md "Boards are changesets"): the
 *  changes from the same seat's previous board, folded in order by
 *  `boardFold.ts`. Players are keyed by `seat`, else `name`. */
export interface BoardDelta {
  /** Player order, when it changed (a seat's first board: always). */
  seats?: string[];
  /** Players new on this board, whole. */
  add?: Record<string, BoardPlayer>;
  players?: Record<string, PlayerDelta>;
  /** sha256 (16 hex) of the board's canonical JSON; absent on a spectator's copy. */
  digest?: string;
}

export interface FieldDelta {
  set?: Record<string, unknown>;
  unset?: string[];
}

export interface PlayerDelta extends FieldDelta {
  /** Card lists with distinct ids on both boards: hand, battlefield, graveyard, exile, commanders. */
  zones?: Record<string, ZoneDelta>;
}

export interface ZoneDelta {
  add?: BoardCard[];
  /** Where each added card lands, when not at the end. */
  at?: number[];
  change?: Record<string, FieldDelta>;
  remove?: string[];
  /** The zone's ids in order, when the cards that stayed moved among themselves. */
  order?: string[];
}
